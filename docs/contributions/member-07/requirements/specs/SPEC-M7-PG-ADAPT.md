# SPEC-M7-PG-ADAPT：ETL 存储 PostgreSQL 适配（B 组候选实现）

日期：2026-12-22。适用分支：B 组实现分支。依据：`main` 上 `etl-release-contract.md` §1（`DATABASE_URL` 连接、按组隔离库和账号、连接串仅运行时注入）、`deployment-testing-optimization-team-plan.md` 阶段二“将 ETL 从本地 SQLite 快照适配到 PostgreSQL”、`docs/deliverables/04-component-design/models/schema-design.sql`（候选 DDL，未批准）。

本文是成员 7 的适配设计规范，不修改公共 DDL、公共 API 或数据库语义；表名与公共候选的映射以成员 8 数据字典和成员 1/6 确认为准。

## 1 目标与不在范围

目标：在不改变 `etl_b/` 可观察行为、账目口径和七态语义的前提下，让 ETL 业务库可以通过 `DATABASE_URL` 连接 PostgreSQL，并在 B 组隔离库和账号中运行。

不在范围：
- 不实现 PostgreSQL 服务端、RDS 实例、账号或网络配置（成员 5/10、成员 8）。
- 不改公共 DDL；公共 `achievement`/`source_record`/`outbox_event` 等表由成员 8 负责，ETL 侧私有表到公共表的映射需共同确认。
- 不切换技术栈主线；本适配是 B 组候选实现的存储适配。

## 2 输入与约束

- 连接串：`DATABASE_URL`，仅运行时注入，不写入仓库、日志或任务表。按 `APP_GROUP=b` 连接 B 组库；连接串中的库名、账号不得与 A 组相同（启动校验）。
- 依赖：建议 `psycopg`（v3）或团队批准的驱动；当前环境未安装，**引入依赖需成员 1/6 批准**，代码不得在未批准前落入依赖清单。
- 并发控制：任务领取使用 `SELECT ... FOR UPDATE SKIP LOCKED`；旧实现 `BEGIN IMMEDIATE` 与条件 UPDATE 一起保留在 SQLite 模式。
- 事务：批次提交仍为单事务；失败整批回滚；执行代次令牌与停止标记仍为提交条件。
- 字符与时间：文本统一 `text`/`varchar`，JSON 使用 `jsonb`，时间使用 `timestamptz`（对应公共候选 DDL）；ETL 现有的 `REAL` 时间需在 PG 侧换算为 `timestamptz` 或保留兼容视图，选取方案待确认。

## 3 模块改造范围

| 文件 | 现状 | 适配内容 |
|---|---|---|
| `etl_b/store.py` | `sqlite3.connect`、`PRAGMA`、`executescript`、`AUTOINCREMENT`、`?` 占位符 | 连接抽象：按 `DATABASE_URL` 选择驱动的连接工厂；PG 模式不执行 SQLite PRAGMA；`AUTOINCREMENT` 改 `GENERATED ... AS IDENTITY`；`?` 占位符按驱动切换（`psycopg` 用 `%s`）或统一查询层 |
| `etl_b/tasks.py` | 10 处 `BEGIN IMMEDIATE`、`lastrowid`、`ON CONFLICT` | PG 模式用 `BEGIN` + `SELECT ... FOR UPDATE SKIP LOCKED`；`INSERT ... RETURNING id` 替代 `lastrowid`；`ON CONFLICT` 语法保留并测试 |
| `etl_b/pipeline.py` | 同 `store.py` 的执行接口 | 无 SQLite 专属语法；通过统一连接层复用 |
| `etl_b/config.py` | 无 `DATABASE_URL` 解析 | 增加 `DATABASE_URL` 校验：非空时必须是 PostgreSQL URL，库名/账号不得与 A 组共享（按组隔离） |
| `etl_b/__main__.py` | `--db` 使用 SQLite 路径 | `--db` 未给时按 `DATABASE_URL` 连接；保留 SQLite 本地模式回退用于测试 |
| `etl_b/tests/` | 全部用临时 SQLite 文件 | 保留 SQLite 单测；增加 PG 测试（需要测试库）和 SQL 方言单测（不依赖网络） |

## 4 PostgreSQL 表映射（候选，待成员 8/1/6 确认）

| ETL 私有表 | 候选公共表（`schema-design.sql`） | 说明 |
|---|---|---|
| `task` | `collection_task` + `processing_run` | 公共表按成员 8 候选 DDL；ETL 任务字段（`status/stage/version/checkpoint/counts/lease_*`）需映射到 `processing_run` 或由成员 1/6 确认保持私有表 |
| `observation` | `source_observation` | 同样需映射 `source_record_id` 与 `work_id` |
| `outbox` | `outbox_event` | 公共 outbox 候选字段与 ETL `outbox` 需统一 |
| `data_version` / `snapshot` | `publication_generation` / `public_gate` | 发布代次与公开栅栏由成员 8 负责，ETL 只写候选快照 |
| `work` / `id_registry` / `quarantine` / `review` / `manual_title` | 无直接候选表 | 成员 8 需确认是否作为 ETL 私有表保留 |

**在表映射获批前，本 SPEC 不冻结 PostgreSQL DDL**；实现阶段先完成连接层抽象和 SQLite 兼容测试，DDL 待确认后落地为唯一编号迁移文件（`AGENT.md` §5）。

## 5 迁移与回退

1. 成员 1/6 确认驱动依赖与表映射。
2. 成员 5/10 或成员 8 提供 B 组 RDS 库、账号、连接串（运行时注入）。
3. 先写向后兼容连接层（SQLite 模式保持现有测试通过），再执行 PostgreSQL 模式集成测试。
4. 数据库变更走迁移文件，附向前/回滚影响说明；回退先切回 SQLite 本地模式或上一迁移版本，保留任务与批次回执。
5. 验收：现有 127 项 SQLite 测试保持通过；PostgreSQL 测试覆盖领取、批次事务、停止、重试、恢复、outbox 与发布对账。

## 6 待确认

- 驱动选择（`psycopg` 或其他）和是否允许新增依赖。
- `DATABASE_URL` 是否由 ETL 直接连接 RDS，或经连接池/代理。
- 私有表是否保留、还是全部映射到成员 8 候选 DDL。
- 时间字段表示（`REAL` 还是 `timestamptz`）。
- 测试用 PostgreSQL 环境（本地 Docker 或测试库）。
