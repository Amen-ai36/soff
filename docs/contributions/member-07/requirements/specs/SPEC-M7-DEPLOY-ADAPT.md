# SPEC-M7-DEPLOY-ADAPT：ETL 部署适配（B 组候选实现）

日期：2026-12-22。适用分支：B 组实现分支。依据：`main` 上 `docs/deliverables/05-implementation/etl-release-contract.md`（SPEC-DEPLOY-ETL-001）、`phase-1.env.example`、`phase-1-joint-baseline.md`。本文是成员 7 对 `etl_b/` 的部署适配规范，不修改公共契约；公共字段、状态和错误语义以契约和 OpenAPI 为准。

## 1 目标与不在范围

目标：让 `etl_b/` 本地候选实现按部署契约加载环境配置、校验固定输入清单、支持 STOPPED 后新建任务恢复、补齐任务版本与处理计数、发布版本身份及采集时间记录。

不在范围：
- 不修改公共 API、数据库公共 DDL、流程状态集合和账目口径。
- 不把 SQLite 或 Python 选型写成已批准技术栈。
- RDS PostgreSQL 与 OBS 客户端需要外部驱动/授权，本版只定义接口边界，实际适配待环境与成员 1/6 确认。

## 2 配置加载（对应契约 §1）

- 入口 `etl_b/config.py` 的 `Config.from_env(env)`。
- 必填非空：`APP_ENV`（development/test/production）、`APP_GROUP`（a/b）、`ETL_DB_PATH`、`ETL_DATASET_VERSION`、`ETL_MANIFEST_SHA256`（64 位小写十六进制）。
- 可选：`LOG_LEVEL` 默认 `INFO`；`OPENALEX_API_KEY` 仅在线采集使用，不进入 repr、日志或文件。
- 不允许回退到另一组：`APP_GROUP=b` 时 `ETL_DB_PATH` 不得指向 `var/a/`；`APP_GROUP=a` 时不得指向 `var/b/`。
- OBS：`OBS_ENDPOINT`/`OBS_BUCKET`/`OBS_PREFIX` 任一提供则三项必填；endpoint 必须为 HTTPS 且不含用户信息；prefix 以 `/` 结尾且不得指向另一组的 `dev/{other}/`。三项都未提供表示本机不使用 OBS。
- OBS 运行身份凭据（候选变量名 `OBS_ACCESS_KEY_ID`/`OBS_SECRET_ACCESS_KEY`，可选 `OBS_SECURITY_TOKEN`）只提供其一时拒绝启动；三项路径未提供时配置仍合法，仅在实际执行 `obs-upload`/`obs-get` 时要求凭据齐全。凭据不进入 repr、日志或错误消息。上传语义见 `SPEC-M7-OBS`。
- 缺失或非法时拒绝启动（`ConfigError`），不启动服务、不创建任务。
- 配置模板不自动加载；部署时由运行环境注入。

## 3 固定输入清单（对应契约 §3）

- `Manifest` 记录可选的 `dataset_version` 字段；清单原始字节 SHA-256 必须等于 `ETL_MANIFEST_SHA256`，否则 `SOURCE_CONTRACT_MISMATCH`。
- 清单声明了 `dataset_version` 时必须等于 `ETL_DATASET_VERSION`，否则拒绝导入。
- 各来源文件摘要仍在读取时按清单 `sha256` 校验（沿用 `sources.source_rows`）。

## 4 恢复语义（对应契约 §2）

`create(..., previous_task_id=...)` 为恢复入口：
- 前序任务必须存在（否则 404）、状态为 `STOPPED`（否则 409）、操作账号一致（否则 409）、来源集合相同、各来源类型相同、输入清单摘要相同、规则版本相同（任一不同 409）。
- 省略 `previous_task_id` 为全新采集；`FAILED` 任务走同一任务 `retry`，不能用 `previous_task_id` 换输入。
- 新任务继承前序已提交批次的检查点、账目计数和批次回执，不重复计数；前序任务记录保持不变。
- STOPPED 任务 `retry` 继续返回 409。

## 5 版本与计数（对应契约 §2、§3）

- `task.version` 为正整数并发控制号；状态变化（创建后的 claim、停止、重试、失败/退避、发布）递增。
- 对外展示 `processed_count` 为已提交批次中读取的输入记录数（`counts.read`），不是唯一成果数。
- `data_version` 对外为非空不透明快照标识，绑定组别、范围、发布序号、输入摘要、规则版本和快照摘要；未发布为 null。原内部数字版本保留为 `data_version_id`。

## 6 记录与质量（阶段二第 4 条）

- `observation` 增加 `acquired_at`（来源采集时间），与来源、任务、规则版本、处置、原因、内容哈希共同保留。
- 账目口径不变：`read = valid + quarantine + filtered + review + withdrawn`，`valid = new + updated + unchanged + duplicate`。

## 7 验收

单元测试（`etl_b/tests/test_deploy_adapt.py`）覆盖：缺失必填配置拒绝、组别/路径/前缀隔离、OBS 部分配置拒绝、清单摘要与数据集版本不一致拒绝、恢复继承检查点与回执且不重复计数、前序状态/输入/账号/类型/规则不匹配 409、STOPPED 不可 retry、`processed_count` 与不透明版本身份。全部现有测试须保持通过。

## 8 `soff-smoke-v1` 转换（对应契约 §3）

`soff-smoke-v1` 原始清单按 Git 字节保存到 `etl_b/fixtures/soff-smoke-v1/manifest.json`（SHA-256 `5988ee3e…`），不改写原始字节。原清单为 A 组格式，不能直接通过 B 组 `load_manifest`：缺少 `acquired_at`，专利字段 `patent_office`/`publication_number` 不在 B 组白名单。

转换规则（`etl_b/fixtures.py`）：
- 逐字节复制原 JSONL/CSV 文件，不改变文件内容或摘要；不清洗、不改写任何成果字段。
- 保留原始 `id`、`type`、`url`、`license_ref`、`is_simulated`、`approved` 和 `policy` 的许可值；`acquired_at` 使用文件登记的转换采集时间，来源标注为 `course-synthetic-fixture-v1`，待人工确认是否作为采集事实。
- 专利原字段 `patent_office`/`publication_number` 不在 B 组白名单：转换清单把该来源的 `store_fields`/`display_fields` 映射为 B 组字段 `patent`（B 组清洗从原 `publication_number` 生成规范化专利键），原文件不变。
- 转换清单增加 `dataset_version: soff-smoke-v1`、`converted_from_manifest_sha256` 和 `converted_files`（逐文件原 SHA-256 与转换清单登记值）；`load_manifest` 记录 `dataset_version`、`converted_from_manifest_sha256` 和 `converted_files`。
- 转换输出目录与原目录分离，写 `converted-manifest.json`；原 `manifest.json` 保持原字节不改写。
- 启动核对：转换清单的 `dataset_version` 等于 `ETL_DATASET_VERSION`，且 `converted_from_manifest_sha256`（原始清单哈希）或清单原始字节等于 `ETL_MANIFEST_SHA256`；逐文件摘要仍由读取时校验。

## 9 待环境/待确认

- RDS PostgreSQL 适配（需驱动与实例、连接串运行身份）。
- OBS 上传/读取（需受限运行身份授权到 `dev/b/`）。
- `soff-smoke-v1` 中 `acquired_at` 值及专利字段补入方式需成员 1/6 或组长确认；确认前仅作为本地联调夹具，不作为公共发布输入。
