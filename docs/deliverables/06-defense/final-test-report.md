# 最终测试报告

首次复测对象为 `a@68fa0b5`、`b@95c5138`。本次补录 A 组 `28373e4` 的共同输入证据，并复测 B 组 `f635e0c`。最新公共验收口径为 `main@0ea94a0` 的 1.3 基线，联合 OpenAPI 仍为 `0.3.0-joint-baseline`。最终合并提交待冻结，实测均对应记录中的提交和环境。

## 1. 成员 10 本机复测

| 最新 B 组复测 `f635e0c` | 实测结果 |
| --- | --- |
| ETL | 247 项通过。12,000 条合成输入得到 10,800 条模拟规范成果，隔离 120、重复 1,080，账目错误 0 |
| 后端 | 隔离 PostgreSQL 17.8 与 Elasticsearch OSS 7.10.2，30 项通过、0 跳过，76.918 秒。开启独立回环测试的角色验证，覆盖共同发布、失败恢复、受限角色和私有材料流程 |
| 前端与制品 | 22 个文件、243 项通过。HTTP 模式构建通过，ZIP SHA-256 为 `8c0d006226471a2e5f8dad99af5a6e250cfd31d0093f33b125c345a9f93b5fc1` |
| 后端行覆盖 | 整体 1,503/1,922（78%），`catalog` 93%、`db` 90%、`app` 89%、`css` 87%、`joint` 84% |

### 12 月 28 日基线复测

| 验证 | 环境与命令 | 结果 |
| --- | --- | --- |
| A 构建验收 | Windows，Python 3.11.9，SQLite 3.45.1，Node 24.14.1。`python -B scripts/verify_a.py --output ../a-release-evidence` | 30 项 ETL、22 项前端、3 项验证器测试通过。静态 HTTP 资源、停止并续跑、重放和打包检查通过。10,000 条模拟入库，基准结果 1.651 秒 |
| A 后端 | `python -B -m unittest discover -s service/tests -q` | 21 项通过。首次 3 项因 Windows 沙箱禁止临时硬链接报错，经授权在同一候选快照重跑通过 |
| B ETL | `python -B -m unittest discover -s etl_b/tests -t . -q` | 247 项通过。首次 2 项清单摘要校验失败。恢复 Git 原始字节后通过，预期值与测试保持原样 |
| B 模拟容量 | `python -B -m etl_b.tests.benchmark --rows 12000` | 12,000 读入 = 11,880 有效 + 120 隔离。有效中 10,800 新增 + 1,080 重复。规范模拟成果 10,800，真实 0，账目错误 0。首次完整运行 3.02 秒，吞吐 3,971 条输入/秒，SQLite 29,884,416 字节 |
| B 前端 | Node 24.14.1，npm 11.11.0。`npm ci`、`npm test`、HTTP 模式 `npm run build` | 22 个文件、240 项通过。类型检查和生产构建通过。安装出现 `abbrev`/`nopt` 的间接依赖引擎版本提示 |
| B 后端、搜索与公共读取抽测 | 隔离本机 PostgreSQL 17.8、Elasticsearch OSS 7.10.2，执行成员 10 验证入口 `--integration`。`SOFF_OPENAPI` 指向 `main@542711f` 的规范 | 16 项通过，0 跳过。覆盖 9 个公共读取接口响应结构、会话权限、认领并发、回退、重复发布、真实索引检索及漏写拒切 |
| B 本机演示烟测 | 隔离 PostgreSQL 17.8，执行 `migrate`、`seed-demo` 和 `serve --demo`，HTTP 模式 Vue 构建通过本机同源代理访问 | 页面返回 200，`Graph` 命中 3 条，详情 `W01` 和学者 `A01` 门户可读，统计分母为 4，`/ready` 报告真实 0、模拟 4 |

同源 `soff-smoke-v1` 复测使用 `a@7875bc7` 的原始清单及五个输入文件，清单 SHA-256 `5988ee3ec791a4d7f06ac8a65b4c08d57f58e3364efe465210ee9161a1b9a2e6`。原始文件实际读入 8 条，公共说明登记 7 条。A 按原清单运行，发布 6 条规范模拟成果。B 用其转换工具读取同一输入，发布 5 条，隔离 2 条，开放复核 1 条。专利样例格式与同 DOI 标题冲突造成处置差异。两组任务均完成，结论只用于定位夹具和规则差异，待成员 1、6 确认共同预期。该组输出见[成员 10 证据](../../contributions/member-10/implementation/verification-evidence.json)。

### 覆盖率

A 组验证器按 Python 可执行行计数。`sources.py` 107/129（82.95%），`normalize.py` 123/132（93.18%），`pipeline.py` 347/373（93.03%）。适用范围为这三个 ETL 模块。

B 组以 `coverage.py` 复测 ETL 候选源码，`clean.py` 210/236（89%），`resolve.py` 52/58（90%），`pipeline.py` 224/234（96%），ETL 总计 2,334/2,604（90%，四舍五入）。本轮 PostgreSQL 和真实 Elasticsearch 后端回归总计 1,290/1,654（78%），`catalog` 92%、`db` 90%、`app` 88%、`css` 86%、`cloud` 81%。覆盖率范围为各自候选组件。

## 2. 云端与本机容量证据

| 范围 | 版本、数据和结果 | 状态 |
| --- | --- | --- |
| A 线上正式读路径，成员 3 | `55b77e3`。DBLP `dblp-real-8eb60dc02b60a315`，真实 1,000,000，模拟 0。列表、详情、统计和学者关系有同版本证据。每页 5 条的第 200,000 页复测通过 | 历史实测。已验证的范围为公开读取 |
| A 恢复，成员 3、5 | 同批次在隔离实例完成云读 → 本地 DBLP → 云读复核。成员 5 另有 SQLite 备份恢复与校验记录 | 历史实测。跨实例 RDS/CSS 接管和正式生产 RTO/RPO 尚未验收 |
| B 真实 ETL，成员 7 | `b-96293dcd-0001-524f92dea128`。Crossref 读 1,006,819，隔离 282，真实 1,006,537，模拟 0。ECS 独立 SQLite 活动快照，OOM 后采用流式发布续跑成功 | 历史实测。该计数适用于 ETL 快照 |
| B 真实云样本，成员 7 | `dv_ef544a8831db4c0e9b514b0c2bd79dc8`。10 万真实，ETL、RDS 样本库与 CSS 样本索引数量和 ID 集合相符；此前 1,000 和 10,000 档也有留证 | 历史实测。样本环境 |
| B 合成百万，成员 8 | 本机合成 1,000,000，真实 0。PostgreSQL 发布 189.866 秒，CSS 同步 145.478 秒，含对账和别名切换。发布进程峰值工作集 87.4 MiB | 历史实测。本机服务端容量。无生产网络及并发数据 |
| B 旧批次全量云端对账，成员 7 | `dv_6e9ff0ae1595463fa58f91fe878767e4`。Crossref 真实 1,006,537，模拟 0，RDS 和 CSS 逐 ID 一致 | 历史实测。该轮使用管理员级身份，当前共同批次和受限角色另行验收 |
| A/B 同源百万 ETL，成员 2 | 两份清单引用相同四个输入文件。两组本地公开快照各 1,000,069 条。A 与源输入逐 ID 和类型核对相符，B 附测确认总数 | 同源 ETL 有证据。两套隔离环境共同批次的 RDS/CSS 和性能仍待联合实测 |
| B ECS 浏览器只读，成员 9 | 回环 HTTP 经 SSH 隧道。Crossref 隔离样本 10,000 条，检索、翻页、统计、门户、合作路径通过 | 云主机样本演练。成员 10 重新请求首页与目录状态均为 200 |
| B 独立只读 HTTP，成员 10 | `f635e0c` 前端、回环 18591、现有样本 API。前端、检索和统计返回 200，写操作被拒绝。原站返回 200，SSH 转发复测返回 200 | 样本 `dv_5e07c3a465de4ab989727e8541078749`，真实 10,000、模拟 0 |
| B ECS 共同批次输入预检，成员 10 | 两份清单 SHA-256 与冻结记录相符。SQLite 活动快照 `b-f2c3de79-0001-6ffc715bd826` 真 1,000,069、模拟 0 | 未执行共同批次 RDS/CSS 发布与对账，正式发布门禁触发器待按窗口安装 |
| B 独立 RDS 验收库，成员 10 | 在现有 PostgreSQL 实例创建 `soff_b_m10_joint`，控制台显示正常，编码 UTF-8。从 ECS 核对连接配置对应同一实例，现有连接校验模式为 `verify-full` | 新库初始所有者为 RDS 管理员。专用角色、迁移及共同批次导入待执行 |
| B OBS 回读权限，成员 10 | B 归档定时器处于 active，最近服务状态 success。实际读取该任务回执中的 B 归档清单返回 HTTP 403 | 现有身份可留下归档回执，归档恢复验收等待独立读取权限。证明材料策略草案与归档恢复策略分开准备 |

按已确认的团队基线 1.3，正式验收需要相同冻结数据版本至少 1,000,000 条公开规范成果，RDS 与 CSS 的公开 ID 集合零差异。固定同一 100 条查询集，并发 10，预热后测量 5 分钟。检索和公开详情 P95 ≤ 2 秒，简单统计 P95 ≤ 3 秒，服务端错误率 < 1%。公网 30 并发突发作为获得目标授权后的单独验证。团队截图标记的 A 公网 HTTPS 与自动续期需补可查记录，当前仓库的已记录测试区分云内 HTTPS、公网 HTTP 单轮和云内 30 并发。

## 3. 契约、回归与验收缺口

| 验收项 | 已有证据 | 仍需复核 |
| --- | --- | --- |
| 公共 OpenAPI | A 正式读取抽校 5 类响应。B 成员 8 对 9 个公共读取接口验证响应形状 | 固定同一规范、同一输入比较所有公开读写接口、错误体、分页及幂等。尤其核对 A 的 Bearer 候选与 Cookie/CSRF 基线差异 |
| 权限与状态 | A 本地角色和门户测试。B 最新候选支持正式私有 OBS 证明和受限角色，已通过本机隔离验证 | 在正式 HTTPS 与真实云资源复测登录、认领、审批、撤权、证明材料和过期清理 |
| 质量与规模 | A 正式读批次过万。B 云样本过万，B ETL 有真实百万 | 最终系统同一版本跨层核点与清洗账目联签。真实来源样本不涵盖所有类型，机构解析、消歧标注指标按实际可用性登记 |
| 运行运维 | A 有 ECS 公开读验证及百万 OBS 备份回读。B 真实 OBS 仅验证样本上传，原委托回读被拒绝。本轮已建立独立 CodeArts 项目 | B 受限角色、HTTPS 和续期、OBS 百万归档回读恢复、实际流水线运行及同批次性能仍待核验 |
| 四阶段容量 | 已有万级模拟和百万场景，B 另有 10 万真数据样本 | 50 万同口径及双方同源固定样本性能仍缺。通过结论以正式候选测试输出为准 |

## 4. 复核记录

成员 10 汇编并复测上述候选版本。成员 5 复核待确认。成员 1、6 对主版本、公开契约差异处置和最终材料签字待确认。正式验收补录时须附基线 Git 提交、数据版本和哈希、运行 ID、环境、断言结果、失败项、回退动作及执行人。

### 证据入口

- [共同验收基线 1.3](https://github.com/Amen-ai36/soff/blob/0ea94a0/docs/deliverables/05-implementation/phase-1-joint-baseline.md)、[A 组正式读验证](https://github.com/Amen-ai36/soff/blob/68fa0b5/docs/contributions/member-03/implementation/20261228-cloud-verification.md)、[A 组云内与公网记录](https://github.com/Amen-ai36/soff/blob/c00a17b/docs/contributions/member-04/implementation/integration/https-load-1228.md)
- [共同输入两组 ETL 附测](https://github.com/Amen-ai36/soff/blob/28373e4/docs/contributions/member-02/deployment/joint-1229/README.md)、[B 组云端旧批次](https://github.com/Amen-ai36/soff/blob/0ba9401/docs/contributions/member-07/b-group-unified-test-20261229.md)、[B 组最新联合验收准备](https://github.com/Amen-ai36/soff/blob/f635e0c/docs/contributions/member-08/implementation/joint-validation.md)、[B 组只读演练](https://github.com/Amen-ai36/soff/blob/f635e0c/docs/contributions/member-09/final-defense/README.md)
- [B 组 ETL 记录](https://github.com/Amen-ai36/soff/blob/95c5138/etl_b/README.md)、[B 组云样本对账](https://github.com/Amen-ai36/soff/blob/95c5138/docs/contributions/member-07/cloud-sample-validation-20261228.md)、[B 后端验证记录](https://github.com/Amen-ai36/soff/blob/95c5138/docs/contributions/member-08/implementation/cloud-validation.md)
