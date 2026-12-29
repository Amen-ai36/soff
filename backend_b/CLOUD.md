# B 组后端部署与验收

适用范围为成员 8 的候选后端。部署前由成员 6 确定数据版本和窗口，成员 7 交付已验收的活动快照，成员 10 准备独立业务库、备份、服务用户和内网权限。成员 9 准备同源 HTTPS 入口。第一次切换使用独立业务库，保留现有样本库与旧服务，回退由成员 10 切回上一套已验证的配置。

## 1. 在授权环境准备配置

整合候选的 `soff-scale-1m-v1` 正式导入和验收还需随包保留 `docs/deliverables/05-implementation/freeze-v1/freeze.json` 原始字节。程序在同一只读事务中核对来源三元组摘要和活动快照；文件缺失、版本漂移、来源错配均中止。该核验不替代数据库与 CSS 的逐 ID 对账。

运行目录须包含 `backend_b/`、`etl_b/` 和 `docs/contributions/member-08/component-design/data/elasticsearch-mapping.json`。使用 Python 3.11+ 隔离环境及仓库固定依赖。已移除 `datetime.UTC` 的依赖，尚未在 ECS 的 Python 3.10 上验证全部依赖。配置通过服务管理器或私密环境文件注入，命令行不带密码。所有命令在仓库根目录运行。

| 项目 | 由谁配置 | 设置与检查 |
|---|---|---|
| B 组服务参数 | 成员 10 | 加载私下分发的 `soff-b.env`，保持 `APP_GROUP=b`，两份 CA 路径与 `PGSSLROOTCERT`、`SSL_CERT_FILE` 对应。程序读取进程环境，不自动执行文件。 |
| RDS | 成员 10 | 提供 `PGDATABASE`、`PGUSER` 及独立凭据文件。业务库名使用 `soff_b` 或 `soff_b_` 开头，勿使用成员 7 的样本库。允许使用等价的 `SOFF_DATABASE_URL`，冲突项会被拒绝。校验域名和证书，不能降低 `verify-full`。 |
| CSS | 成员 10 | 注入 `ELASTICSEARCH_USERNAME` 和 `ELASTICSEARCH_PASSWORD`。前缀限 `soff-dev-b`，索引角色仅管理 `soff-dev-b-m8-*`，查询角色只读该范围及别名元数据。不要使用管理员账号。 |
| 数据源 | 成员 7 | 设置 `SOFF_ETL_DB` 指向一致的 SQLite 快照并保留来源清单。不要在写入过程中只复制主文件。任务控制需要可写的采集环境，另见 [运行说明](README.md)。 |
| 网站 | 成员 9、10 | `SOFF_WEB_ORIGIN` 为完整 HTTPS 源，不加路径或末尾斜杠。配置 `SOFF_EVIDENCE_SCANNER` 为可执行扫描程序的绝对路径，验证签名库，未就绪时正式上传会拒绝。 |
| 隔离索引 | 成员 10 | 给本轮独立业务库配专用 `SOFF_CSS_SLOT`，例如 `joint1`。两个 CSS 身份分别限于 `soff-dev-b-m8-joint1-*` 的建索引、批写、查询、设置写保护及切换别名，或只读查询与别名元数据。禁止复用旧部署的别名。 |
| 联合输入 | 成员 2、7，成员 1、6 确认 | `SOFF_SHARED_MANIFEST` 指向冻结的共同 manifest.json。`SOFF_SHARED_SHA256`、`SOFF_B_SHA256` 分别取已确认的原清单和 manifest-b.json 的文件 SHA-256 小写值。保留原文件字节、清单相对位置及 B 采集任务记录的路径。 |
| 证明材料 | 成员 10 | 独立私有 OBS 权限，设置 `OBS_ENDPOINT`、`OBS_BUCKET`、`OBS_PREFIX=dev/b/`、`OBS_ACCESS_KEY_ID`、`OBS_SECRET_ACCESS_KEY`，临时凭据另设 `OBS_SECURITY_TOKEN`。只允许服务对 `dev/b/evidence/` 内对象写入、读取和删除，禁止匿名读取和采集身份访问。 |

## 2. 迁移与权限

先在 B 专用环境备份并演练恢复。不要在成员 7 的样本库或旧部署上试跑。采集程序、发布程序和网站须使用同一份能够及时反映撤回的 B 业务 SQLite 数据库。单独拷贝一次后继续读取旧副本会漏掉撤回。正式批次使用干净的采集库，禁止混入另一批清单的数据。

1. 由成员 7 和 10 确认 `SOFF_ETL_DB` 后，持有该库写权限的维护员在停写窗口执行 `python -m backend_b init-etl-gate`。此命令会修改该 SQLite 库，安装 [B 组触发器](migrations/etl_gate.sql)。删除、撤回及公开字段等变化会推进版本号。完整替换源库前须停服、重新初始化、重发并复核。
2. RDS 专用架构所有者执行 `python -m backend_b migrate`。001 创建业务表，002 增加索引任务与规范化姓名，003 增加候选发布、来源回执、类型汇总及证明保全字段。日常网站不能持有所有者身份。
3. 预建互不继承的三个业务角色，设置 CONNECT、目标 schema 的 USAGE 和相同的 search_path。所有者用 psql 执行 [permissions.sql](permissions.sql)，传入 `-v ON_ERROR_STOP=1 -v web=实际网站角色 -v publisher=实际发布角色 -v indexer=实际索引角色 -f backend_b/permissions.sql`。脚本在关键列上收紧了直接授权，还须检查 PUBLIC、角色继承及以往的其他授权。
4. 网站身份执行 `python -m backend_b preflight`。全部为 true 后继续。该命令只读，检查 TLS、部分权限、来源、扫描器路径、索引别名及配置。首建前允许没有别名。还须实测独立身份登录、拒绝越权、私有桶策略及扫描签名库。

| 身份 | 正向验证 | 应被拒绝 |
|---|---|---|
| 网站 | 查询、登录、上传、审核、门户和清理 | 切换公开版本、改索引任务、解除保全 |
| 发布 | 读取来源并写入候选、任务和汇总 | 激活版本、读证明 |
| 索引 | 从 RDS 导出、对账后切换版本 | 读账号或篡改成果 |

## 3. B 组正式发布

以下每一步只使用对应身份。正式验收按[联合基线](https://github.com/Amen-ai36/soff/blob/0ea94a0/docs/deliverables/05-implementation/phase-1-joint-baseline.md)记录公开可检索的四类成果，B 组正式路径要求至少 100 万条真实成果、模拟为零。万条校准可以去掉下列 `--formal`，务必使用另一个库和索引范围。

1. 发布角色运行 `python -m backend_b publish-etl --real-only --formal --batch-size 1000`。校验两份清单、输入文件摘要和采集任务，核对活动快照和 outbox 的代次、操作与每个 ID。流式生成候选并在同一数据库事务写回执。保存输出版本和条数。命令每次处理最新完整快照，重复运行可复用同源版本。由运维在采集完成后或按计划调用。
2. 索引角色运行 `python -m backend_b sync-css`。核对输出版本与上一步一致。每次新建独立索引，写保护后逐 ID、类型、版本和模拟标记校验，切换别名，再提交数据库活动版本。旧物理索引保留。投产前冻结写入，禁止同时运行其他发布任务。
3. 网站角色运行 `python -m backend_b check-cloud --formal`。将成功的标准输出按 UTF-8 存为仓库外的 release.json。核对 `formal=true`、`ids_match=true`、`simulated=0`、两份清单摘要、四类计数和上述版本。保存导入、同步、对账耗时及资源曲线。任何失败均不接入流量。
4. 网站角色启动 `python -m backend_b serve --formal`。启动时重新检查来源并锁定数据版本。新版本上线前重新对账并重启。默认监听回环 8088，`/health` 仅看进程，`/ready` 应返回同一版本、真实条数、模拟零和 demo_mode=false。给启动全量检查预留时间。
5. 成员 9、10 用正式 HTTPS 入口检查证书、健康探测、检索翻页、详情、统计、登录、证明上传下载、认领、审核和门户修改。用普通测试身份复查跨用户拒绝。仅用非敏感样例验证扫描拒绝、保全、过期与恢复。配置定时 `python -m backend_b cleanup`。未引用满 30 天或所有关联认领结束满 30 天且未保全的材料可清理，失败上传的孤立回执满 24 小时可重试清理。启动时发现旧库材料正文会拒绝上线，先安排受控迁移。

## 4. 压测、故障与恢复

- 成员 5、10 先统一两边的数据、100 条查询、限流及测试拓扑。隔离实例可用 `python -m backend_b.tests.read_load --queries ../queries.json --release-report ../release.json --output ../run-b-01`。额外安装测试依赖 psutil，queries.json 为 UTF-8 字符串数组，输出目录须尚不存在。脚本仅请求本机回环服务，保存逐请求、资源和汇总文件。不能覆盖 ELB、浏览器或跨机网络。共同测试以双方确认的脚本为准。
- 默认每分钟匿名 60、已登录读取 120、写入 30。回环压测共享单个来源地址。经双方确认后仅对隔离压测进程设置 `SOFF_RATE_ANONYMOUS`，记录实际值，结束后移除并重启。线上反向代理须另测限流，不直接信任来访者提供的转发地址。
- 若新增批次失败，仍获授权的旧版按已验证的物理索引读取。来源撤回或校验失效时请求可能返回 503，待重新发布后恢复。CSS 别名与数据库分开提交，若中途失败，先隔离实例，检查当前来源，重试同步和对账。确认索引损坏时才用 `sync-css --rebuild`。运维确认无引用后再清理历史索引。
- 回退首选恢复已验证且仍获授权的旧部署。在备份并停服的专用库中，`python -m backend_b migrate --down --cloud-only` 经交互确认后依次撤销 003 和 002，保留业务表但丢弃索引任务与新增元数据。有未完成发布、对象回执、对象摘要或保全时会拒绝。重新迁移后须重新授权、发布、建索引和验收。云模式禁止完整降级。
- 对外仅交付脱敏的提交号、版本、条数、对账、测试报告与阻塞项。连接文件、证书、凭据、原始成果、证明及地址均留在受控环境。[本机实测和未验证项](../docs/contributions/member-08/implementation/joint-validation.md)单独记录。
