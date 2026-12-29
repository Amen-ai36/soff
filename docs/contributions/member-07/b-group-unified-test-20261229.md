# 成员 7 · B 组统一测试记录（origin/b 三模块 + 云端只读对账）

2026-12-29｜成员 7｜依据：组长安排运行 B 组统一测试。本记录只写脱敏结果：不含口令、令牌、连接串、地址、证书、环境文件或资源 ID。

## 0. 基线与环境

| 项 | 内容 |
| --- | --- |
| 测试对象 | `origin/b` @ `e5f8a02`（2026-12-28 21:27 +0800，`feat(member-09): verify B backend integration and defense demo`），b 分支最新提交 |
| 代码获取 | `git -c core.autocrlf=false archive origin/b` 导出到本机临时目录与 ECS `/opt/soff-m7-20261226/b-unified/code`；未改任何仓库代码 |
| 本机 | Windows 11，Python 3.14.3，Node v24.15.0 / npm 11.12.1 |
| ECS | Ubuntu，Python 3.10.12；`backend_b` 依赖经 pip 安装到仓库外目录 `/opt/soff-m7-20261226/b-unified/py-lib`：Flask 3.1.2、waitress 3.0.2、psycopg 3.3.2、Pillow 12.2.0、pypdf 6.12.2、jsonschema 4.26.0 |
| 数据库 | RDS PostgreSQL 18.7，库 `soff_b_sample`，实例管理员账号；`backend_b` 测试每个测试类在库内创建独立 `b_test_<hex>` schema 并在结束时删除（跑完检查库内只剩 `public`） |
| OpenAPI 基线 | `origin/main` 的 `docs/deliverables/04-component-design/models/openapi.json`（SHA-256 `ef30981b05bd6b9e58bcb372fab269d65b7b8ed438afabb7d5cf45f7c2477a48`，`info.version=0.3.0-joint-baseline`） |

## 1. 结果总览

| 模块 | 命令 | 结果 |
| --- | --- | --- |
| `etl_b`（本机 Python 3.14.3） | `python -B -m unittest discover -s etl_b/tests -t . -q` | 247 项通过（10.7 s） |
| `etl_b`（ECS Python 3.10.12） | 同上 | 247 项通过（12.8 s） |
| `backend_b`（ECS + RDS） | `python3 -B /opt/soff-m7-20261226/b-unified/run_backend_tests.py`：设置 `SOFF_TEST_DATABASE_URL`、`SOFF_OPENAPI` 后执行 `python -m unittest discover -s backend_b/tests -v` | 16 项：15 通过、1 跳过（7.1 s） |
| 前端测试（本机） | `npm ci` → `npm test`（vitest 5.1.0） | 22 个测试文件、243 项通过（4.1 s） |
| 前端构建（本机） | `npm run build`（`vue-tsc --noEmit && vite build`） | 通过 |
| 前端 HTTP 模式构建（本机） | `VITE_API_MODE=http npm run build` | 通过 |
| 已部署 B 组云端状态（只读对账） | 成员 8 `backend_b` 的 `css.check` + `css.reconcile`（经仓库外驱动 `full_publish.py check`） | `dv_6e9ff0ae1595463fa58f91fe878767e4`，real 1,006,537 / simulated 0，`ids_match=true`，索引 `soff-dev-b-m8-idx_dee6…` |

## 2. 明细

### 2.1 etl_b

- 本机与 ECS 两个 Python 版本结果一致：`Ran 247 tests`，`OK`。
- 覆盖规则清洗、管线/任务/故障注入、来源契约、在线协议、OpenAlex/Crossref 抓取、部署适配、指标与别名表、水位与增量、管理员合并/拆分、OBS 上传等（模块分布见 `etl_b/README.md` §测试）。

### 2.2 backend_b

- 16 项：`test_backend.BackendTests` 7 项、`test_cloud.CloudTests` 5 项（4 通过 + 1 跳过）、`test_cloud.MappingTests` 3 项、`test_contract.ContractTests` 1 项，全部通过（跳过 1）。
- 跳过的 1 项：`test_cloud.CloudTests.test_elasticsearch_710`，需要 `SOFF_TEST_ES_PORT` 指向本机 Elasticsearch（`127.0.0.1`），本次未配置。
- `test_contract.test_public_reads` 使用 main 的 OpenAPI `0.3.0-joint-baseline` 校验公开读接口响应，通过。
- 跑完后 `soff_b_sample` 中 schema 列表只有 `public`，临时测试 schema 已清理。

### 2.3 frontend

- `npm ci`（按 `package-lock.json`，145 个包）后 `npm test`：22 个测试文件、243 项全部通过。
- `npm run build` 与 `VITE_API_MODE=http npm run build` 均成功（含 `vue-tsc --noEmit` 类型检查）。

### 2.4 云端只读对账

- 对 2026-12-28 发布的全量 B 组数据版本做只读核对：数据版本 `dv_6e9ff0ae1595463fa58f91fe878767e4`，real 1,006,537 / simulated 0，RDS 与 CSS 索引 ID 一致（`ids_match=true`），索引 `soff-dev-b-m8-idx_dee6b095b2cf414484cb1d362b7d0ad0`。

## 3. 发现与说明

- **Windows 检出换行**：`core.autocrlf=true` 时 `git archive origin/b` 会把 `etl_b/fixtures/soff-smoke-v1/manifest.json` 转成 CRLF（3,922 字节，LF 为 3,771 字节），导致 `FixtureConversionTests` 2 项报 `SOURCE_CONTRACT_MISMATCH`（清单登记的是 LF 字节 SHA-256 `5988ee3e…`）。改用 `git -c core.autocrlf=false archive origin/b` 导出（或 LF 检出）后 247 项全部通过。这是 Windows 检出配置问题，不是 b 分支代码缺陷；建议后续在 `.gitattributes` 中把夹具目录设为 `-text`（本次未改）。
- **测试发现方式**：`backend_b/tests` 目录没有 `__init__.py`，在 Python 3.10 下 `discover -s backend_b/tests -t .` 报 "Start directory is not importable"；按 `backend_b/README.md` 的 `discover -s backend_b/tests`（不带 `-t .`）可正常发现并运行。
- `backend_b` 测试沿用 12-27/12-28 的口径：使用实例管理员账号在 `soff_b_sample` 的临时 schema 中运行（B 组受限业务账号仍未创建），未写入仓库。
- 本次未修改代码、公共 API、依赖清单；测试依赖只装在仓库外目录。

## 4. 未覆盖 / 限制

- 本地 Elasticsearch 7.10.2 集成测试（`test_elasticsearch_710`）跳过；云端 CSS 的索引对账由 §2.4 只读检查覆盖。
- 本记录是单元/接口/构建测试与只读云端对账，不是容量压测；并发 P95/P99、恢复耗时等由成员 5/10 的测试总协调口径另行执行。
- 前端未做浏览器端到端页面联调（见成员 8 `final-backend-validation.md` 与成员 9 的前端验证记录）。
- `etl_b` 的 OpenAlex 真实联网路径仍需 API key，未执行；OpenAlex 增量模式已因免费层 403 撤回。
## 5. 合并最新 `origin/b` 后的复跑（2026-12-29）

- 背景：§1 首次测试之后 `origin/b` 前进到 `f635e0c`（成员 8，2026-12-29 13:43，`feat(member-08): verify B release recovery and private evidence for joint acceptance`）。本分支合并 `origin/b`（合并提交 `79b19f1`），唯一冲突在 `docs/ai/model-b/usage-log.md`，双方条目均保留。
- 复跑结果（合并后代码）：
  - `etl_b`：247 项通过（本机 Python 3.14.3）。
  - `backend_b`（ECS + RDS 临时 schema）：30 项，27 通过、3 跳过（9.7 s）。新增 `test_joint.JointFlow` / `JointRules`、`test_roles.RoleTests` 等联合验收与角色测试；跳过 3 项：`test_cloud.CloudTests.test_elasticsearch_710`（无本机 ES）、`test_joint.JointFlow.test_consumption_replay_failure_recovery_and_withdrawal`（需本机 ES 端口）、`test_roles.RoleTests.test_migration_and_separated_roles`（需本机 ES 与显式创建角色）。
  - 前端：22 个测试文件、243 项通过；`npm run build` 与 `VITE_API_MODE=http npm run build` 通过。
  - RDS 测试临时 schema 已清理（`soff_b_sample` 只剩 `public`）。
- 云端只读对账未重跑（`f635e0c` 新增迁移 003，云端库仍为迁移 [1, 2]，数据版本仍为 `dv_6e9ff0ae…`；对账结果见 §2.4）。
