# 模型 B 使用日志（B 组）

按 `AGENT.md` 第 8 节，只记录核心代码相关的 AI 活动。本文件由成员 10 维护（方案第 6 节）；以下条目由成员 9 的任务产生，交成员 10 收录。

## B-M9-001 B 组前端原型首个版本

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-11-11 |
| 成员 | 成员 9（使用者）；AI 为代码智能体 |
| 模型 | Claude Opus 5.5（`claude-opus-5-5`），通过 Claude Code 使用 |
| 任务 | 按 SPEC-M9-SEARCH-UI、SPEC-M9-PORTAL-CLAIM-UI、SPEC-M9-ADMIN-UI、SPEC-M9-STATS-COLLAB-UI 实现 B 组前端全部核心页面与创新候选页面 |
| 对应 SPEC | 上述 4 份（`docs/contributions/member-09/component-design/specs/`）；依赖 SPEC-M8-SEARCH、SPEC-M8-CLAIM、SPEC-M8-STATS、SPEC-M8-AUTH v0.1 |
| 提示词 | [prompts/B-M9-001.md](prompts/B-M9-001.md) |
| 生成范围 | `frontend/` 全部文件：domain 14 个、api 9 个、composables 4 个、components 6 个、views 14 个（含 404 页）、features 1 个、router 与入口文件，及 22 个测试文件 |
| 测试命令 | `npm run typecheck`、`npm test`、`npm run coverage`、`npm run build`（工作目录 `frontend/`） |
| 测试结果 | 类型检查 0 错误；22 个文件 239 个测试全部通过；domain/api/composables/features 行覆盖率 99.36%；构建成功 |
| AI 自查修正 | 见 [correction-cases.md](correction-cases.md) B-M9-C01～C06，均为 AI 在执行测试、截图后自行发现并修正 |
| 人工审查 | **审查人**：成员 9（本次审查由用户委托，记录执行：Codex）；**日期**：2026-11-17。<br>**结论**：有条件通过，作为 B 组候选稿进入阶段交付；尚不是团队已选定的主版本。对照 4 份 UI SPEC、分层约束和本条列出的重点，检查了路由与鉴权引导、成果/学者检索、筛选分页、门户与认领、门户维护、审核与采集任务、统计与合作路径、错误/重试状态、开放重定向防护和分层依赖，未发现需立即修复的阻断性缺陷。<br>**实际验证**：`npm run typecheck`（0 错误）；`npm test`（22 个文件、239 个测试通过）；`npm run coverage`（语句 98.32%、分支 95.58%、函数 98.76%、行 99.36%）；`npm run build`（成功，Vite 转换 98 个模块）。覆盖率配置只统计 `domain/api/composables/features`，不代表全量视图与组件覆盖率。<br>**本次修改**：未修改核心代码；已有 AI 自查修正见 [correction-cases.md](correction-cases.md)。<br>**保留问题**：尚未与真实后端联调，`api/http.ts` 的 18 项契约假设仍待成员 3、8 确认；模拟数据规模和真实用户可用性仍待验证；`MockApiClient` 的主页 URL 校验与 `domain` 校验强度不完全一致、认领列表加载失败时的入口提示需在联调中复核。 |
| 遗留问题 | 未与真实后端联调；18 项契约假设待成员 3、8 确认；见实现说明第 6 节 |

### 建议人工重点审查

1. `src/api/mock/search.ts` 第 1～6 行写明的对 SPEC-M8-SEARCH 的解释（拉丁词按子串匹配、学者至少命中一个词），需成员 8 确认是否符合本意。
2. `src/api/http.ts` 中 18 项契约假设，尤其是 A-17（`url:`、`email:` 前缀的证明材料引用）和 A-18（`statement` 字段），这两项是成员 9 对契约的新增建议。
3. `src/api/mock/MockApiClient.ts` 中认领审核的并发规则（门户已有所有者时第二份申请保持 PENDING），需与 SPEC-M8-CLAIM 第 5 条对照。
4. `src/domain/redirect.ts` 的开放重定向防护。
5. 测试中没有断言被放宽或删除；可抽查 `views/*.test.ts` 的断言是否确实对应 SPEC 验收条件。

## B-M7-001 B 组数据采集与 ETL 本地候选实现

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-12-13 |
| 成员 | 成员 7（使用者）；AI 为代码智能体 |
| 模型 | Claude Sonnet 5.5（`claude-sonnet-5-5`），通过 Claude Code 使用 |
| 任务 | 实现清洗、权限闸门、去重/消歧/机构归一化、来源适配（冻结文件）、任务控制与调度、批次事务、增量与撤回、候选版本发布及命令行 |
| 对应 SPEC | SPEC-M7-CLEAN v0.1、SPEC-M7-RESOLVE v0.1、SPEC-M7-INGEST v0.1；设计稿 `docs/contributions/member-07/component-design/` 01、02、03 |
| 提示词 | [prompts/B-M7-001.md](prompts/B-M7-001.md) 为意图摘要，非逐字记录；完整对话在使用者本机会话记录中 |
| 生成范围 | `etl_b/`：clean、gate、resolve、sources、pipeline、tasks、store、`__main__` 共 9 个模块（含 online：响应分类、Retry-After 日期、游标循环检测，仅模拟响应）；`etl_b/tests/`：test_rules、test_pipeline、test_online、helpers、benchmark；`etl_b/README.md` |
| 测试命令 | `python -B -m unittest discover -s etl_b/tests -t . -v`；`python -B -m etl_b.tests.benchmark --rows 10000` |
| 测试结果 | 79 项全部通过（规则级 30 项，管线/任务/故障注入/增量/CSV 37 项，在线协议 12 项）；行覆盖率约 88%（标准库 trace）；1 万条合成数据约 1.2～1.6 秒入库，账目平衡，规范成果 9000（全部为模拟，真实公开成果为 0） |
| AI 自查修正 | 见 [correction-cases.md](correction-cases.md) B-M7-C01～C05 |
| 人工审查 | **尚未进行。** 成员 7 需审阅 `etl_b/` 全部代码并在此处补充审查人、日期、结论和修改。AGENT.md §11 要求人工审查，本条在补充前不算完成。 |
| 遗留问题 | 见 `etl_b/README.md`「未完成与已知限制」 |

## B-M7-002 OpenAlex 抓取脚本、断点续抓与 ETL 补测

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-12-14 |
| 成员 | 成员 7（使用者）；AI 为代码智能体 |
| 模型 | Claude Sonnet 5.5（`claude-sonnet-5-5`），通过 Claude Code 使用 |
| 任务 | 实现 OpenAlex 抓取脚本（字段映射、key 检查、断点续抓、重试与退避）；为来源读取补坏编码、超大行、BOM 测试；补成员 7 实现说明与成员 2 交叉核对清单 |
| 对应 SPEC | SPEC-M7-INGEST v0.1 §2；构件设计 01 |
| 提示词 | [prompts/B-M7-002.md](prompts/B-M7-002.md) 为意图摘要，非逐字记录；完整对话在使用者本机会话记录中 |
| 生成范围 | `etl_b/fetch_openalex.py`、`etl_b/tests/test_fetch_openalex.py`；改 `etl_b/sources.py`（新增 `MAX_LINE_CHARS`）、`etl_b/tasks.py`（`Scheduler.close`）、`etl_b/tests/`；`docs/contributions/member-07/etl-implementation-b.md`、`cross-check-member-02.md` |
| 测试命令 | `python -B -m unittest discover -s etl_b/tests -t . -v`（无 `OPENALEX_API_KEY` 环境变量时） |
| 测试结果 | 111 项通过（新增抓取 29、来源契约 3）；行覆盖率 87%。真实联网只做过一次 200 条样本抓取并入库验证（临时目录），**没有抓取 1 万条** |
| AI 自查修正 | 见 [correction-cases.md](correction-cases.md) B-M7-C06～C08 |
| 人工审查 | 成员 7 已于 2026-12-14 审阅并确认通过（范围：`etl_b/fetch_openalex.py`、`etl_b/sources.py` 的改动及本次文档）。OpenAlex 许可依据（CC0）的最终确认由成员 7 或组长负责。 |
| 遗留问题 | 缺 OpenAlex API key，真实 1 万条未抓；见 `etl_b/README.md` |

## B-M7-003 ETL 部署适配（配置、恢复语义、版本与记录）

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-12-22 |
| 成员 | 成员 7（使用者）；AI 为代码智能体 |
| 模型 | Claude Sonnet 5.5（`claude-sonnet-5-5`），通过 Claude Code 使用 |
| 任务 | 按一期部署契约适配 `etl_b/`：环境配置加载与启动拒绝、清单摘要/数据集版本核对、`previous_task_id` 恢复校验与继承、任务版本递增、`processed_count`、不透明 `data_version`、`observation.acquired_at` |
| 对应 SPEC | SPEC-M7-DEPLOY-ADAPT v0.1；依据 `main` 上 `etl-release-contract.md`（SPEC-DEPLOY-ETL-001）§1–§3 |
| 提示词 | [prompts/B-M7-003.md](prompts/B-M7-003.md) 为意图摘要，非逐字记录；完整对话在使用者本机会话记录中 |
| 生成范围 | 新增 `etl_b/config.py`、`etl_b/fixtures.py`、`etl_b/fixtures/soff-smoke-v1/`（A 组原字节夹具）、`etl_b/tests/test_deploy_adapt.py`、`docs/contributions/member-07/requirements/specs/SPEC-M7-DEPLOY-ADAPT.md`；修改 `etl_b/tasks.py`、`etl_b/sources.py`、`etl_b/store.py`、`etl_b/pipeline.py`、`etl_b/__main__.py`、`etl_b/README.md`、`docs/contributions/member-07/etl-implementation-b.md` |
| 测试命令 | `python -B -m unittest discover -s etl_b/tests -t .`；`python -B -m etl_b.tests.benchmark --rows 10000` |
| 测试结果 | 127 项测试全部通过；1 万条合成数据约 3.8 秒入库，账目平衡，规范成果 9000（全部模拟，真实公开成果 0）；转换后的 soff-smoke-v1 本地联调读 8 条（valid 5、quarantine 2、review 1） |
| AI 自查修正 | 新增测试中“STOPPED 任务不可作为前序恢复”的断言有误（契约允许 STOPPED 后新建任务恢复，仅不可 retry），已按契约修正测试 |
| 人工审查 | **尚未进行。** 成员 7 需审阅本次改动并在补充审查人、日期和结论前，本条不算完成。 |
| 遗留问题 | RDS PostgreSQL、OBS 客户端未实现，需环境授权；`soff-smoke-v1` 契约记 7 条实为 8 条、专利样例行不符合 B 组专利格式、`acquired_at` 取值待确认；见 `etl_b/README.md`「部署适配状态」 |

## B-M7-004 PostgreSQL 适配设计 SPEC

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-12-22 |
| 成员 | 成员 7（使用者）；AI 为代码智能体 |
| 模型 | Claude Sonnet 5.5（`claude-sonnet-5-5`），通过 Claude Code 使用 |
| 任务 | 编写 `SPEC-M7-PG-ADAPT`：对齐 `etl-release-contract.md`、成员 8 候选 DDL 与 `etl_b/` 现状，列出连接层、SQL 方言、表映射、迁移与待确认项 |
| 对应 SPEC | SPEC-M7-PG-ADAPT v0.1；未修改代码 |
| 提示词 | 本次无代码改动，按根目录规则不属于核心代码活动；本条记录供追溯 |
| 测试 | 未运行代码变更测试 |
| 人工审查 | 待成员 7 及成员 1/6 确认表映射与依赖选择 |


## B-M7-005 规模口径百万级、Python 3.10 兼容修复与服务器部署验证

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-12-24 |
| 成员 | 成员 7（使用者）；AI 为代码智能体 |
| 模型 | Claude Sonnet 5.5（`claude-sonnet-5-5`），通过 Claude Code 使用 |
| 任务 | 按用户要求把成员 7 文档中的规模门槛从 10,000 条改为百万级（1,000,000 条）；在 ECS 独立目录 `/opt/soff-m7-20261224` 部署 `etl_b`、跑测试与 `soff-smoke-v1` 联调；修复 Python 3.10 兼容问题；补写本记录 |
| 对应 SPEC | SPEC-M7-DEPLOY-ADAPT、SPEC-M7-INGEST（规模口径仍待成员 1/6 最终确认）；未修改公共契约 |
| 提示词 | [prompts/B-M7-005.md](prompts/B-M7-005.md) 为意图摘要，非逐字记录 |
| 生成范围 | 改 `docs/contributions/member-07/etl-implementation-b.md`、`etl_b/README.md`、`docs/contributions/member-07/README.md`、`requirements/01-srs-contribution.md`、`requirements/03-acceptance-and-traceability.md`、`requirements/specs/SPEC-M7-INGEST.md`（10,000/一万 → 1,000,000/百万，均注明以成员 1/6 最终确认为准）；改 `etl_b/fetch_openalex.py`（默认 `--count` 1000000 与文档）；改 `etl_b/sources.py`（`_SpooledTemp` 兼容子类）；改 `etl_b/tests/test_pipeline.py`（新增 `test_source_rows_works_on_python_310`）；本次另含 2026-12-22/24 已提交的部署适配、`etl_b/fixtures.py`、`etl_b/config.py`、`etl_b/tests/test_deploy_adapt.py`、`SPEC-M7-DEPLOY-ADAPT.md`、`SPEC-M7-PG-ADAPT.md`、`prompts/B-M7-003.md` |
| 测试命令 | 本地 `python -B -m unittest discover -s etl_b/tests -t .`；`python -m trace --count --missing --summary ...`；服务器同命令（Python 3.10.12） |
| 测试结果 | 本地 128 项通过（6.1 秒）；服务器首次运行报 33 个 `AttributeError: 'SpooledTemporaryFile' object has no attribute 'readable'`，修复后服务器 128 项通过（3.0 秒）；服务器 `soff-smoke-v1` 转换→创建→运行→查询→报告成功（SUCCEEDED，processed_count=8，valid 5 / quarantine 2 / review 1，data_version=b-4b93b0cb-0001-4df92410a6d5）；行覆盖率（trace --missing）列出 cover 文件的模块 89.6%，`tasks.py`/`__main__.py` 用 `trace.Trace` 另计：tasks 289/374（77.3%）、`__main__` 23/72（31.9%），全部模块合计 1355/1611 约 84.1% |
| AI 自查修正 | 本记录编写时一次 `Edit` 误删了 `etl_b/README.md`「未完成与已知限制」头部 6 行，已用 `git checkout` 还原后重做编辑，确认 diff 仅含预期增改 |
| 人工审查 | **尚未进行。** 成员 7 需审阅本次改动并在补充审查人、日期和结论前，本条不算完成。 |
| 遗留问题 | 真实百万级数据未采集（无 `OPENALEX_API_KEY`；OpenAlex 返回可经 `POST https://api.openalex.org/api-keys` 用邮箱申请）；RDS PostgreSQL、OBS `dev/b/` 未实现；公共文件 `AGENT.md`/`README.md`/`phase-1-joint-baseline.md` 仍写 10,000 条，需成员 1/6 确认后统一 |
