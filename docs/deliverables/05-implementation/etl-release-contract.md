# SPEC-DEPLOY-ETL-001｜A/B 部署与采集公共约定

适用：成员1、6一期基线 1.3。依据 `main@a806778`、`a@7875bc7`、`b@f609431`。本约定解决两组停止后行为不同、环境命名不一致和版本号不可直接比较的问题。对外以 [OpenAPI](../04-component-design/models/openapi.json) 为准；保留内部命令、历史任务与原数据库，不要求两组采用相同代码。

## 1. 环境配置

[配置模板](phase-1.env.example) 是部署输入约定，不代表现有程序会自动加载。每组单独注入，非空必填项缺失时拒绝启动，禁止回退到另一组或模拟服务。

| 变量 | 使用规则 |
|---|---|
| `APP_ENV`、`APP_GROUP`、`LOG_LEVEL` | development / test / production；组别 a / b；日志默认 INFO，脱敏输出。 |
| `APP_HOST`、`APP_PORT`、`PUBLIC_BASE_URL` | 同机后端绑定回环地址，A 8080、B 8081；公开地址为各自独立 HTTPS 域名的源，不含 API 路径。不得只靠不同端口隔离同名 Cookie。 |
| `VITE_API_MODE`、`VITE_API_BASE` | 联调和发布固定 `http`（真实接口模式，传输仍用 HTTPS）和 `/api/v1`。A 静态前端按同值生成公开配置；B 在构建时显式覆盖 `/api` 默认值。只向浏览器传公开配置。 |
| `DATABASE_URL`、`ETL_DB_PATH` | 前者为后端连接，后者仅本地 SQLite 任务库。B 将模板路径中的 `/a/` 改为 `/b/`。接入 PostgreSQL 时按组隔离库和账号，连接串仅运行时注入。 |
| `ELASTICSEARCH_URL`、`ELASTICSEARCH_INDEX_PREFIX` | 启用搜索时必填内网地址与独立前缀；B 使用 `soff-dev-b`。切换环境同时更换前缀。 |
| `OBS_ENDPOINT`、`OBS_BUCKET`、`OBS_PREFIX` | 启用对象存储时必填；私有桶按环境和组授权，B 示例 `dev/b/`。凭据走运行身份。 |
| `SESSION_SECRET`、`OPENALEX_API_KEY` | 启用会话时必须注入独立密钥；后者仅在线采集按需注入。模板留空，不进入前端、日志或版本库。 |
| `ETL_DATASET_VERSION`、`ETL_MANIFEST_SHA256` | 两组同值。启动导入前核对登记版本、清单原始字节和各来源摘要，任一不符拒绝导入。不得由环境变量指定发布结果。 |

## 2. 任务状态与操作

| 公共状态 | 允许的下一状态 | 操作 |
|---|---|---|
| `PENDING` | RUNNING、STOPPED | 已受理，尚未执行，可停止 |
| `RUNNING` | STOPPING、RETRY_WAIT、FAILED、SUCCEEDED | 执行中，可停止 |
| `RETRY_WAIT` | RUNNING、STOPPED、FAILED | 自动退避，允许停止，超过重试预算转失败 |
| `STOPPING` | STOPPED、FAILED | 不再领取新批次；在事务边界提交或回滚并保存检查点 |
| `STOPPED` | 无 | 保留历史；恢复需创建新任务 |
| `FAILED` | PENDING | 修复后 RETRY，同一任务增加尝试次数，保留旧日志 |
| `SUCCEEDED` | 无 | 仅对账及发布成功后进入，不可覆盖 |

创建仍使用 `POST /api/v1/admin/collection-tasks`。恢复时传可选 `previous_task_id` 和新 `request_key`，校验原任务已停止、权限、来源、类型、输入摘要和规则版本一致；不一致返回 409。新任务继承已提交批次回执与检查点，不重复计数。省略前序 ID 表示全新采集。失败后如需更换输入或规则，也必须全新采集。

STOP / RETRY 使用已有 `stop-requests` / `retry-requests`，携带 `expected_version`、`request_key`。先鉴权，再按公共幂等策略识别重放；新命令遇到版本过期或非法转换返回 409。202 只代表受理，按 Location 查询命令并重新读取任务。停止与发布争用同一版本条件，只有一方生效，停止获胜不得切换公开版本。

**兼容映射**：A 的未提交 DRAFT 不公开，已入队 QUEUED → PENDING，CANCELLED → STOPPED，PARTIAL_SUCCESS → FAILED 并记录待补范围；A 的 resume 仅作为新任务内部续跑能力，FAILED 重试可由新内部执行关联原公共任务。B 沿用七态。两组均不得改写旧终态或把部分结果标为成功。

## 3. 输入、任务与发布版本

- **输入**：`soff-smoke-v1` 固定为 `a@7875bc7:etl/fixtures/manifest.json`（按 Git blob 原始字节，SHA-256 见模板）。同目录 paper-a.jsonl、paper-b.jsonl、patent.jsonl、project.jsonl、awards.csv 共 7 条模拟输入、0 条真实输入；CSV 带引号换行按一条解析。B 可转换清单字段，但保留原始摘要、来源授权和模拟标记，转换文件另记摘要。此集只测联调，不是百万级数据。
- **任务**：`Task.version` 是正整数并发控制号，状态更新时递增；`processed_count` 统计已提交的输入记录，不是唯一成果数。账目按互斥处置 `read = valid + quarantine + filtered + review + withdrawn`，`valid = new + updated + unchanged + duplicate`；同 DOI 标题冲突进 review，仅明确撤回进 withdrawn。重放不重复累计。
- **发布**：`data_version` 是非空、不透明的公开快照标识；按组、范围唯一，绑定输入摘要、规则版本、快照摘要和发布序号。未发布任务返回 null。内部数字版本保留映射，不用时间或任务号代替。数据库快照与索引核对后切换公开指针；失败保留上一可用版，撤回仍受实时公开策略限制。检索、分页与统计使用同一版本，失效上下文返回 409，不能跨版拼页。
- **容量**：`soff-scale-{10k,100k,500k,1m}-v1` 为预留档位，`1m` 是正式验收档，其余是调试/校准档。成员2/7须提交同一合规输入 manifest、各文件 SHA-256、来源/许可、真实/模拟计数及规则版本；成员1/6确认冻结后才可进行 A/B 容量排名。成员5/10登记并执行统一命令、负载和指标。输入变化升版，跨组按相同输入摘要比较，不要求输出版本号相同。百万目标按去重后可公开检索数验收。

## 4. 迁移与验收顺序

1. 成员5/10分别注入配置并验证组间隔离；缺密钥、错误摘要必须拒绝相关服务或任务。
2. 成员2/7适配状态和输入清单，验证停止后旧任务重试返回 409、新任务续跑不重入、失败重试保持公共 ID。
3. 成员3/8先支持可选前序字段与七态映射，再由成员4/9启用恢复按钮；旧客户端省略该字段仍能新建。未适配的旧服务不得接收恢复请求。
4. 成员1/6核对两组同输入、重复导入、发布失败、撤回和分页跨版结果。回退时先关恢复入口，再回退适配层；保留回执和版本映射。以上为验收条件，不是实测结论。
