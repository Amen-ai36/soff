# B 组数据采集与 ETL 本地候选实现

成员 7 · 2026-12-13 · 对应 SPEC-M7-CLEAN / RESOLVE / INGEST、SPEC-M7-DEPLOY-ADAPT 与构件设计 01～03。

依赖 Python 标准库与 SQLite，本机验证环境为 Python 3.14.3 / SQLite 3.50.4。**这是本地候选实现，不是已批准的技术栈**；SQLite 与 Python 的选择不构成公共契约，最终主线由成员 1/6 决定。

## 运行

部署配置由环境变量注入（不自动加载模板，见 SPEC-M7-DEPLOY-ADAPT 与 `etl-release-contract.md`）。必填：`APP_ENV`、`APP_GROUP`、`ETL_DB_PATH`、`ETL_DATASET_VERSION`、`ETL_MANIFEST_SHA256`；可选 `LOG_LEVEL`（默认 INFO）、`OPENALEX_API_KEY`，启用 OBS 时需 `OBS_ENDPOINT`/`OBS_BUCKET`/`OBS_PREFIX` 三项。缺项或跨组配置会被拒绝启动。

```bash
export APP_ENV=development APP_GROUP=b ETL_DB_PATH=./var/b/etl.sqlite3 \
       ETL_DATASET_VERSION=soff-smoke-v1 ETL_MANIFEST_SHA256=<清单原始字节 SHA-256>

# 测试与本地基准直接使用 Scheduler，不要求环境变量
python -B -m unittest discover -s etl_b/tests -t . -v        # 247 项测试
python -B -m etl_b.tests.benchmark --rows 10000              # 1 万条合成数据

# 只读诊断工具（不需要环境变量）
python -B -m etl_b.metrics --db ./var/b/etl.sqlite3 [--labels labeled.jsonl] [--immutable]   # 作者消歧指标
python -B -m etl_b.aliases --ror ror-data-dump.json --out organization_aliases.json          # 机构 ROR 对照表候选

# soff-smoke-v1 夹具转换（原字节保存在 etl_b/fixtures/soff-smoke-v1/）
python -B -m etl_b.fixtures convert --out <转换目录>

python -B -m etl_b create <manifest.json> --key <幂等键> --batch-size 100 [--previous <前序任务>]
python -B -m etl_b run <task_id> [--stop-after-batches N]
python -B -m etl_b status|stop|retry <task_id>
python -B -m etl_b report
python -B -m etl_b approve-title <work_id> <标题> <操作人> <原因>
python -B -m etl_b merge <存续 work_id> <被合并 work_id> <操作人> <原因>
python -B -m etl_b undo-merge <合并日志 id> <操作人> <原因>
python -B -m etl_b split <work_id> <操作人> <原因> --record <来源> <来源记录 ID> [--record ...]
python -B -m etl_b redirect <work_id>
python -B -m etl_b obs-upload <task_id> [--raw] [--batches] [--backup]   # 需 OBS 运行身份凭据
python -B -m etl_b obs-get <key> <输出文件>
```

`--db` 默认取 `ETL_DB_PATH`。清单格式见 `etl_b/sources.py` 的 `load_manifest`，测试里的 `etl_b/tests/helpers.py` 有可直接参考的生成方法。

## 模块

| 模块 | 职责 | 对应设计 |
| --- | --- | --- |
| `clean.py` | 文本比较键、DOI/专利号/ORCID/ROR 规范化、日期精度、年份、引用数、金额、必填项、四类成果清洗 | SPEC-M7-CLEAN §2 |
| `gate.py` | 记录/字段级许可，字段白名单，无存储依据的强标识只留摘要 | CLEAN §2.9、设计 02 §3 |
| `resolve.py` | 成对比较、簇冲突检测（无约束并查集的替代）、作者关联、机构归一化 | SPEC-M7-RESOLVE §2–5 |
| `aliases.py` | 从 ROR 数据转储构建机构别名/ROR 对照表候选（清单 `organization_aliases` 格式），歧义键丢弃 | SPEC-M7-RESOLVE §5.1 |
| `metrics.py` | 作者消歧指标（只读）：描述性统计；有标注样本时算提及对 P/R/F1，无样本报告不适用 | SPEC-M7-RESOLVE §6.1 |
| `sources.py` | 清单校验（HTTPS、路径越界、许可、白名单）、冻结文件哈希校验、JSONL/CSV 读取 | INGEST §2 |
| `pipeline.py` | 逐行处置、强键去重、稳定 ID 注册、人工标题、弱匹配提议、账目 | CLEAN/RESOLVE/INGEST §5–6 |
| `tasks.py` | 幂等创建、同范围互斥、租约+执行代次令牌、批次事务与回执、退避、停止/重试、候选版本发布 | INGEST §1、§3–5，设计 01 §3 |
| `online.py` | 响应分类（429/5xx 可重试、挑战页判契约不匹配）、Retry-After 秒/日期、游标翻页与循环检测；不联网，取数函数注入 | INGEST §2.4，设计 01 |
| `fetch_openalex.py` | OpenAlex 抓取（需 API key 才能翻页）、断点续抓、生成冻结 JSONL 和清单；清单默认 `approved=false` | INGEST §2 |
| `fetch_crossref.py` | Crossref 抓取（无需 key，游标翻页，`--mailto` 进 polite pool）、断点续抓、生成冻结 JSONL 和清单；清单默认 `approved=false` | SPEC-M7-CROSSREF、INGEST §2 |
| `incremental.py` | 水位驱动增量抓取：UTC 时间解析、只读 ETL 水位、`[W-overlap, U]` 窗口计算、续抓窗口复用 | INGEST §5.2 |
| `config.py` | 部署环境变量加载与启动校验（缺项/跨组拒绝）、清单摘要与数据集版本核对 | SPEC-M7-DEPLOY-ADAPT §2–3 |
| `fixtures.py` | soff-smoke-v1 夹具转换（逐字节复制原文件、专利字段映射为 `patent`、记录原摘要与数据集版本） | SPEC-M7-DEPLOY-ADAPT §8 |
| `governance.py` | 管理员合并、撤销合并（旧 ID 重定向）、拆分；强标识不变量校验与审计日志 | SPEC-M7-RESOLVE §3、§3.1 |
| `obs.py` | OBS S3 兼容 SigV4 客户端（PUT/GET/DELETE），原始文件、批次回执、数据库备份上传 | SPEC-M7-OBS |
| `store.py` | SQLite 表结构 | 设计 02 |

## 验收场景对照（设计稿 03 的 B-C01～B-C17）

| 场景 | 测试 | 状态 |
| --- | --- | --- |
| B-C01 来源映射 | `PipelineTests`、`SourceContractTests`、`test_csv_source_*`（JSONL 与 CSV，含坏行隔离、表头无效） | 部分：无真实来源映射 |
| B-C02 接入异常 | `test_hash_mismatch_fails_not_retried`、`test_manifest_rejects_http_and_path_escape` | 部分：哈希、清单契约、`test_online.py` 的 200 挑战页/非 JSON/重复游标/页数上限（模拟响应）；**未接任何真实来源** |
| B-C03 限流与退避 | `BackoffTests` | 通过：Retry-After 秒值、指数退避、第 5 次转 FAILED。Retry-After HTTP 日期格式由 `online.parse_retry_after` 解析并测试 |
| B-C04 互斥与幂等 | `test_idempotent_create_and_conflicts`、`test_scope_released_after_terminal_state` | 通过 |
| B-C05 租约接管 | `test_lease_takeover_and_stale_writer_rejected`、`test_crash_before/after_commit_*` | 通过 |
| B-C06 停止 | `test_stop_semantics`、`test_stop_running_settles_at_batch_boundary`、`test_stop_after_success_keeps_success`、`test_stop_wins_over_publish` | 通过 |
| B-C07 重试语义 | `test_stopped_cannot_retry_but_failed_can`、`test_retry_requires_matching_expected_version` | 通过 |
| B-C08 清洗规则 | `test_rules.py`（复用成员 7 的 `rule-cases.json`）及补充边界 | 通过 |
| B-C09 权限闸门 | `test_unapproved_source_is_filtered_not_public`、`test_public_fields_follow_display_whitelist`、gate 单测 | 通过 |
| B-C10 强键与冲突 | `test_strong_conflict_goes_to_review_not_overwrite`、`ClusterConflictTests`、`cluster_records` 单测 | 通过（管线经 `cluster_records` 做整簇检查，SPEC-M7-RESOLVE §2.1；多命名空间分支用多强标识登记数据测试） |
| B-C11 作者与机构 | `test_same_name_authors_*`、`test_author_and_institution_resolution`、institution 单测、`AuthorMetricsTests`、`AliasTableTests` | 通过（OpenAlex 机构带 `ror` 透传；Crossref 机构为空数组） |
| B-C12 稳定 ID | `test_stable_ids_across_order_and_rerun`、`GovernanceTests` | 通过（输入顺序反转、重跑；管理员合并、撤销合并、拆分，旧 ID 重定向与审计日志，强标识不变量校验，失败整体回滚） |
| B-C13 增量分类 | `test_incremental_classification_and_idempotent_replay`、`test_missing_rows_are_not_deletions` | 通过 |
| B-C14 水位 | `WatermarkTests`、`test_stop_wins_over_publish`、`test_publish_swaps_versions_and_reconciles` | 部分：成功水位（`watermark` 表）在发布事务内与 active 版本、outbox 共同推进；检查点、停止、发布对账失败不推进，重试成功后推进，旧上界不回退，按来源独立（AC07-22）。入库/索引/核验各点注入失败只测了批次提交前后与发布对账失败 |
| B-C15 撤回即时生效 | `test_withdrawal_takes_effect_in_authoritative_view_immediately` | 部分：权威视图立即生效；**epoch 阻断旧索引/缓存/PIT 未实现**（无索引） |
| B-C16 同版本对账 | `test_publish_swaps_versions_and_reconciles` | 部分：只对账快照与权威表的 ID 集合；**没有对接外部索引**（C-4 待成员 8） |
| B-C17 计数口径 | `test_batch_ledger_example_from_design`、`test_end_to_end_counts_and_ledger` | 通过；真实/模拟单列 |

## 真实数据抓取（Crossref，无需 API key）

```bash
export CROSSREF_MAILTO=<真实联系邮箱>
# 推荐：按年份分桶（2015–2023 各取一段游标，年份均衡）
python -B -m etl_b.fetch_crossref --out <目录> --count 1000000 --balanced --approve
# 增量：按 ETL 水位 W 与重叠天数（默认 7）取 [W-overlap, U]，过滤字段 deposit-date，U 写入清单 acquired_at
python -B -m etl_b.fetch_crossref --out <新目录> --count 1000000 --db etl.sqlite3 --until <UTC> --approve
python -B -m etl_b.fetch_crossref --out <新目录> --count 1000000 --since <UTC> --until <UTC> --approve
python -B -m etl_b --db etl.sqlite3 create <目录>/manifest.json --key real1 --batch-size 200
python -B -m etl_b --db etl.sqlite3 run <task_id>
```

- 设计见 `docs/contributions/member-07/requirements/specs/SPEC-M7-CROSSREF.md`。Crossref 游标翻页无需 key（实测 1000 行/页，`next-cursor` 可续页），`mailto` 必填并进入 polite pool；默认请求间隔 1 秒，每页 1000 条、gzip 传输（本机约 6~15 秒/页、服务器约 16 秒/页），约 1,000 页 ≈ 2~5 小时抓满 100 万条。
- `--balanced`：默认单游标模式返回的记录集中在最早年份（实测 2015 占 97.7%；`sort` 不能与游标同用），加 `--balanced` 后按年份分桶，每年独立游标与配额（count 均分到各年、各自向上取整到整页），年份均衡；进度文件按桶记录，可断点续抓。
- 只取期刊论文元数据（`type:journal-article`）：DOI、标题、作者、年份/日期、引用数、期刊名；不取摘要或全文。清单 `approved` 默认 `false`，`--approve` 表示人工已确认 Crossref 元数据许可（CC0 1.0）。
- `mailto` 不写入进度文件、清单或日志；未提供时脚本直接拒绝，不发请求。中途失败后重跑同一条命令即可续抓；换过滤条件会被拒绝。

### 真实数据采集结果（2026-12-26，本机 Windows，Python 3.14.3 / SQLite 3.50.4）

| 项 | 值 |
| --- | --- |
| 抓取 | 1,001 页 × 1000 条，写入 1,000,961 行（整页写入，比 `--count 1000000` 多 961），583,676,915 字节；01:13:46 → 03:57:27，约 2 小时 44 分 |
| 数据文件 SHA-256 | `7e82c4e21cbb74bbd70348899334617733f975bdc57a7a2009d47647ad9db43c` |
| 字段完整度 | 无作者 57,051（5.7%）、无标题 865、无年份 0、无期刊名 0、无 DOI 0、重复 DOI 0；作者条目 4,406,209（平均 4.4/条） |
| 年份分布 | 2015 年 978,140（97.7%）、2016 年 15,295、2017 年 2,767、其余各年 168~1,140。Crossref 游标翻页顺序导致，非过滤条件（`sort` 不能与游标同用，实测 400） |
| 入库任务 | `T2ad9b291f62d`，`SUCCEEDED`，03:58:02 → 04:43:29（约 45.4 分钟），501 批 × 2000 条，`processed_count=1,000,961` |
| 账目 | read 1,000,961 = valid 1,000,096 + quarantine 865（全部 `EMPTY_TITLE`）；valid = new 1,000,096（duplicate/updated/unchanged 0）；review 0；另有弱匹配复核建议 7,537 条写入 `review` 表（`weak_match`，不改变处置、不自动合并） |
| 发布版本 | `data_version=b-96293dcd-0001-2527f221d100`，`canonical_real=1,000,096`、`canonical_simulated=0`；SQLite 库 6.18 GB |
| 限制 | 抓取与入库在本机完成，未在 ECS 上执行；数据已归档到本机 `C:\Users\Helium\Desktop\soff-data-archive\local-single-cursor-20261226\`（含 `ARCHIVE.md` 与 SHA-256，见 `docs/contributions/member-07/data-archive.md`），不进入 git 仓库或交付目录；年份代表性不足，对外表述须如实说明 |

### 服务器按年分桶百万级采集与入库（2026-12-26 至 2026-12-27，ECS，Python 3.10.12 / SQLite 3.37.2）

| 项 | 值 |
| --- | --- |
| 抓取 | `--count 1000000 --balanced --approve`：1,006,819 行（去重后 1,006,819，重复 id 0）；`papers.jsonl` 652,014,434 字节，SHA-256 `83c0ae8dbe510a16e4164e0c9e84ebacf5186dcc36020e298a5a72f9d17f20c2`；`manifest.json` SHA-256 `a95a1592050632ef8ef471443f4958bf8feb55b2353fe7b15ae4464645cadfe6`，`approved=true`，`acquired_at=2026-12-26T18:24:47Z` |
| 年份分布（抓取） | 2015 112,892 / 2016 111,947 / 2017 111,830 / 2018 111,970 / 2019 111,890 / 2020 111,000 / 2021 111,826 / 2022 111,674 / 2023 111,790（各年约 11.0%～11.2%） |
| 抓取中断与续抓 | 抓取在 959,842 行（2023 桶 64,813）时遇 HTTP 404 中断，同命令断点续抓后完成；随后把 HTTP 404 加入可重试状态码并补测试 |
| 入库任务 | `T42a373b277b9`：2026-12-27 02:25 首次启动，在发布阶段被 OOM 杀死（python3 anon-rss 约 7.2 GB，服务器 7.5 GB 内存、无 swap）；把 `_publish` 改为分块流式后 15:44 左右续跑，`SUCCEEDED`，stage `published`，504 批，checkpoint 1,006,819 |
| 账目 | read 1,006,819 = valid 1,006,537 + quarantine 282（全部 `EMPTY_TITLE`）；valid = new 1,006,537（duplicate/updated/unchanged/filtered/review/withdrawn 0）；弱匹配复核建议 2,989 条写入 `review` 表（`weak_match`，不改变处置、不自动合并） |
| 年份分布（入库后） | 2015 112,892 / 2016 111,945 / 2017 111,777 / 2018 111,870 / 2019 111,798 / 2020 110,969 / 2021 111,825 / 2022 111,674 / 2023 111,787 |
| 发布版本 | `data_version=b-96293dcd-0001-524f92dea128`，`canonical_real=1,006,537`、`canonical_simulated=0`，`snapshot_hash=524f92dea12817b90a33b2b216dff6e6e9203eda1b41ac851546c01567c7a951`；snapshot 1,006,537 行、outbox 1,006,537 行；SQLite 库 6,886,150,144 字节（约 6.89 GB） |
| 限制 | 部署在独立目录 `/opt/soff-m7-20261226`（root 运行，仅验证用），未改动 A 组服务；数据在服务器该目录下，归档说明见 `docs/contributions/member-07/data-archive.md`，不进入 git 仓库或交付目录 |

## 真实数据抓取（OpenAlex）

```bash
export OPENALEX_API_KEY=<免费 key，https://openalex.org/settings/api>
python -B -m etl_b.fetch_openalex --out <目录> --count 1000000 --approve
# 注意：OpenAlex 免费层不支持 from_updated_date/from_created_date（403 Plan upgrade required），故不做增量，仍为全量快照导入
python -B -m etl_b --db etl.sqlite3 create <目录>/manifest.json --key real1 --batch-size 200
python -B -m etl_b --db etl.sqlite3 run <task_id>
```

- 无 key 只能取第一页（实测第二页起 401），所以 `--count` 超过 200 且无 key 时脚本直接拒绝，不发请求。
- 中途失败后重跑同一条命令即可续抓；换过滤条件会被拒绝。`--approve` 表示已人工确认许可（OpenAlex 数据为 CC0，最终确认由成员 7 或组长负责）。
- 已用 200 条真实样本在临时目录验证过完整流水线；**OpenAlex 路径的百万级真实数据尚未抓取**（Crossref 路径已完成 1,006,537 条，见上节），所以 OpenAlex 路径的真实成果计数仍不满足要求（规模口径已按用户要求改为百万级，以成员 1/6 最终确认为准）。

## 容量

`python -B -m etl_b.tests.benchmark --rows 10000`：1 万条合成论文（含 10% 重复、1% 非法 DOI）约 1.2～1.6 秒入库，账目平衡，规范成果 9000，其中**真实公开成果计数为 0**（全部为模拟标记数据）。

10 万条在本机约 93 秒，但吞吐在约 2 万行后下降。排查结论：本机持续单核负载约 3 秒后固定 CPU 工作量耗时升至 5～6 倍（疑似降频），**不能据此得出代码性能结论**，也没有在其他机器上复测。

**100 万条合成基准（2026-12-25，本机 Windows，Python 3.14.3 / SQLite 3.50.4）**：`python -B -m etl_b.tests.benchmark --rows 1000000` 用时 878.89 秒（约 14.6 分钟），约 1,138 行/秒；read 1,000,000 = valid 990,000 + quarantine 10,000（非法 DOI），valid = new 900,000 + duplicate 90,000，账目错误 0；canonical_simulated 900,000、**canonical_real 0**（合成数据，不代表真实公开成果计数）；SQLite 库文件约 2.50 GB，基准结束后临时目录删除。这是合成数据容量基准，**不等于真实数据入库验证**。

## 部署适配状态（2026-12-24）

对应 `SPEC-M7-DEPLOY-ADAPT`（`docs/contributions/member-07/requirements/specs/`）：

- 已做：环境变量配置加载与启动拒绝；`ETL_MANIFEST_SHA256`/数据集版本核对；`previous_task_id` 的 STOPPED、账号、来源、类型、输入摘要、规则版本校验与检查点/回执/计数继承；`task.version` 状态更新递增；`processed_count`；不透明 `data_version` 编码（绑定组别、范围、发布序号、输入摘要、规则版本、快照摘要）；`observation.acquired_at`；`soff-smoke-v1` 原字节提取（`etl_b/fixtures/soff-smoke-v1/`）与转换（`etl_b/fixtures.py`）。
- 服务器验证（2026-12-24，ECS `ecs-a0a1`，Ubuntu 22.04，Python 3.10.12，SQLite 3.37.2；部署在独立目录 `/opt/soff-m7-20261224`，未改动 A 组服务）：上传包 SHA-256 校验一致；先发现 Python 3.10 的 `SpooledTemporaryFile` 没有 `readable()`（3.11 才实现），在 `sources.py` 加 `_SpooledTemp` 兼容子类并补回归测试后，128 项测试全部通过；`soff-smoke-v1` 转换 → `create` → `run` → `status` → `report` 联调成功，任务 `SUCCEEDED`，`processed_count=8`，valid 5 / quarantine 2 / review 1，5 条成果写入快照与 outbox（全部 simulated=1），`data_version=b-4b93b0cb-0001-4df92410a6d5`。该目录目前以 root 运行、仅为联调验证，不是正式部署。
- 未做：RDS PostgreSQL 适配（需驱动与实例）、OBS 上传/读取（需运行身份授权到 `dev/b/`）。（2026-12-28/29 更新：经成员 8 `backend_b` 完成 RDS 发布与 CSS 索引；OBS 用 ECS 实例委托临时凭据完成样本上传并按 A 组方式启用 `soff-obs@b` 定时归档全量快照，见下文「未完成与已知限制」及 `docs/contributions/member-07/cloud-sample-validation-20261228.md` §5.2、§5.3。）
- `soff-smoke-v1` 转换后运行结果（本地合成夹具，非公共验收）：读 8 条（`awards.csv` 两条，契约文字记 7 条，以实物为准待组长确认）；valid 5（new 5）、quarantine 2（空标题、专利号 `SIM-001-A1` 不符合 B 组专利格式）、review 1（同 DOI 标题冲突）。转换的 `acquired_at` 取 `2026-12-13T00:00:00Z`，待确认。

## 未完成与已知限制

- **真实数据规模。** 新增 Crossref 免 key 采集器 `fetch_crossref.py`（`SPEC-M7-CROSSREF`）。2026-12-26 在本机完成 1,000,961 条真实 Crossref 期刊论文入库：任务 `SUCCEEDED`，`canonical_real=1,000,096`（README 文末「真实数据采集结果」）。2026-12-26 至 27 在 ECS 上用 `--balanced` 按年分桶抓取 1,006,819 条并全量入库：任务 `T42a373b277b9` `SUCCEEDED`，`canonical_real=1,006,537`，2015–2023 各年约 11%（见「服务器按年分桶百万级采集与入库」）。数据暂存在本机临时目录与服务器 `/opt/soff-m7-20261226`，未进入仓库或交付目录。`online.py` 只含与来源无关的协议处理；OpenAlex、DBLP、NSF、CORDIS 的具体适配器（字段映射、认证、限速）中除 OpenAlex/Crossref 外的仍未实现，设计里"待核实"的接入路径仍待核实。
- **没有对接外部索引或成员 8 的数据库。** 存储是本地 SQLite；`outbox` 只落库，没有消费者。发布对账只比对本地快照。2026-12-28 已用 1,000 → 10,000 → 100,000 条真实样本经成员 8 的 `backend_b` 写入 RDS 样本库与 3 个 CSS 样本索引完成三处计数/ID 对账，同日晚用成员 8 流式版本（origin/b `95c5138`）完成全量 1,006,537 条发布与索引（RDS `soff_b_sample` 与 CSS 索引 `soff-dev-b-m8-idx_dee6b095b2cf414484cb1d362b7d0ad0`，别名 `soff-dev-b-m8-current`，`ids_match=true`；见 `docs/contributions/member-07/cloud-sample-validation-20261228.md` §5.2），`etl_b` 本身仍不直接写 RDS/CSS/OBS。
- **STOPPED 为终态**是 B 组语义，与 A 组可恢复不同，需成员 1/6 确认（C-2）。
- 账目新增 `review`、`withdrawn` 两类，扩展了 SPEC-M7-INGEST §6 的提案账目，需确认。
- 退避参数（1/2/4/8 秒、最多 4 次）、租约 30 秒是候选配置，不是已批准值。
- 簇级冲突检测（`cluster_records`）已接入管线（`pipeline._resolve` → `_cluster_works` / `_cluster_conflicts`，SPEC-M7-RESOLVE §2.1）：入站记录与簇内既有成果的已登记强标识一起检查，有互斥值或簇内多于一个成果时整簇进入 review，不自动传递合并；既有成果保持上次已批准值，复核结论不回写管线。当前清洗规则下论文每条记录只有一个跨记录强标识（DOI），真实 Crossref 数据未触发多成果簇分支（review=0）；多命名空间分支由 `ClusterConflictTests` 用多强标识登记数据覆盖。
- 机构 ROR 对照表：`aliases.py` 从 ROR 数据转储生成清单 `organization_aliases` 候选表（歧义键丢弃，需人工批准后写入清单）；OpenAlex 抓取透传机构 `ror`，合法 ROR 直接作为机构 ID。Crossref 适配器的 `institutions` 恒为空数组，真实 Crossref 样本机构条目数为 0，机构解析率不适用。**2026-12-28 已用官方 ROR v2.17（2026-12-14）数据转储生成候选表**：153,858 条记录 → 227,251 个名称比较键，丢弃歧义键 1,703 个、非活跃记录 3,955 条；产物在仓库外归档（`C:\Users\Helium\Desktop\soff-data-archive\ror-data-v2.17-20261214\organization_aliases_v2.17.json`，SHA-256 `2c0efefa…`），2026-12-29 经成员 7 人工批准写入新版本清单 `manifest-v2.json`（`version: 2`，227,251 个别名；原 `manifest.json` 未改动，需用新清单新建任务后生效；见 `docs/contributions/member-07/data-archive.md` §3.1）。2026-12-28 已用真实候选表作为清单 `organization_aliases` 在管线中验证：Harvard University→`03vek6s52`、Tsinghua University→`03cve4549`、University of Oxford→`052gg0110`，未知机构保持未解析。
- **OBS 上传代码已实现，真实上传已部分验证（2026-12-29）。** `obs.py`（SPEC-M7-OBS）用标准库 SigV4 上传原始文件、批次回执和数据库备份，`test_obs.py` 用本机回环服务验证签名/键/重试/凭据隐藏。2026-12-29 在 ECS 上用实例委托（agency）的临时凭据（元数据服务取得，不落盘）以 `OBS_PREFIX=dev/b/datasets/` 对 1,000 条样本任务 `Tef6452616dec` 真实上传成功：原始文件 1 个 + 批次回执 5 个，PUT 2xx、退出码 0。委托只有 `dev/b/datasets/*` 的 PutObject 权限（`dev/b/imports/*`、List、Get、Delete 均 403），且与 `dev/b/raw/`、`dev/b/batches/` 的设计前缀不一致；回读校验、清理、跨组隔离与 B 组受限 AK/SK 仍未验证。2026-12-29 对照 A 组新增 `/etc/soff-obs/b.env`（仅 `ETL_DB_PATH`，0600）并启用 `soff-obs@b.timer`：`/opt/soff-obs/archive.py b` 用同一实例委托把 B 组 ETL 库全量 1,006,537 条快照导出为 159 个分片并提交 `dev/b/datasets/bda5abda5f3648fabba611be6ab6b22a/manifest.json`（退出码 0，约 1 分钟；回执 `/var/lib/soff-obs-b/96100b25…`；重复运行 0 秒跳过）。仍不能回读、列表或删除。另用 `etl_b obs-upload Tef6452616dec --backup` 上传样本任务 SQLite 在线备份成功（`dev/b/datasets/backups/b/20261229T091125Z.sqlite3`，5,894,144 字节）；原始文件/批次回执/备份三类均在允许前缀内验证上传。全量任务 `T42a373b277b9` 的原始 `papers.jsonl`（652,014,434 字节）与 504 个批次回执也已上传（`dev/b/datasets/raw/crossref-articles/v1/crossref/83c0ae8d…jsonl`、`dev/b/datasets/batches/T42a373b277b9/batch-000001..000504.json`）；全量 `etl.sqlite3` 未上传备份。
- **水位字段与增量抓取已实现（2026-12-28）。** `watermark` 表按来源记录成功水位（文件来源取清单 `acquired_at` 作为已成功发布的来源上界），只在 `_publish` 事务内推进；批次检查点不是水位。Crossref 抓取器支持 `--incremental`（或 `--since`/`--db`）：按上一水位 W 与重叠天数（默认 7，`--overlap-days`）取 `[W-overlap, U]`，过滤字段 `type:journal-article,from-deposit-date:<since>,until-deposit-date:<until>`（UTC 日期；实测 `from-deposited-date` 无效，`deposit-date` 覆盖新增与更新）；`U` 写入清单 `acquired_at` 与 `sources[0].incremental`，发布成功后成为新水位；窗口写入 `fetch_state.json`，续抓复用。2026-12-28 真实冒烟：`--incremental --since 2026-12-20T00:00:00Z --until 2026-12-28T00:00:00Z --count 1000` 返回 1000 行（8 天窗口约 61 万条，7 天重叠约 53 万条）。OpenAlex 免费层对 `from_updated_date`/`from_created_date` 返回 403（需 Member+/Partner 计划），故 OpenAlex 不做增量，仍为全量快照导入。抓取器不做删除检测。
- **管理员合并/撤销合并/拆分已实现（2026-12-28）。** `governance.py` 与 CLI `merge`/`undo-merge`/`split`/`redirect`：合并保留存续 ID 并登记旧 ID 重定向，撤销按合并日志迁回，拆分分配新成果 ID；强标识不变量（非 `src:` 命名空间同一成果至多一个值）被破坏的操作整体回滚（`STRONG_ID_CONFLICT`/`SHARED_STRONG_ID`/`STATE_CHANGED`）。不同 DOI 的两个成果仍需人工先处理强标识冲突，不能直接合并。
- 行覆盖率（标准库 `trace.Trace(count=1)`，2026-12-27，188 项测试（此后新增水位、管理员合并/拆分、OBS、增量抓取共 59 项，合计 247 项，未重测覆盖率），测试发现放在 `runfunc` 内）：全部 15 个模块 1912/2211 = 86.5%（aliases 84.0%、metrics 91.3%、clean 88.3%、config 97.7%、fetch_crossref 84.2%、fetch_openalex 81.8%、fixtures 74.4%、gate 91.3%、online 93.0%、pipeline 95.5%、resolve 86.7%、sources 85.7%、store 94.7%、tasks 88.4%、`__main__` 47.2%）。这只是行覆盖，不代表分支或边界覆盖；`fetch_openalex.py` 未覆盖的是真实联网部分，`aliases.py` 未覆盖的是命令行错误分支，`tasks.py` 部分错误分支未被执行。单行超过 1 MiB 的行按坏行隔离，非法 UTF-8 判契约不匹配且不重试（均有测试）；没有 XXE 测试（未实现 XML 适配器）。
- 服务器上没有 OpenAlex API key：无 key 时 `--count 1000000` 直接拒绝（不发请求），单页可访问（实测返回 2 条）；OpenAlex 百万级采集仍待申请 key（Crossref 路径不依赖 key）。
- 作者消歧的 Precision/Recall/F1（SPEC-M7-RESOLVE §6）没有独立标注样本，**不适用**（不填 100%）。`metrics.py` 在真实 100 万条 Crossref 库上给出描述性统计（作者提及 4,405,541 条：ORCID 74,064、无强证据 4,331,477；学者 ID 4,395,153 个；姓名比较键 2,466,534 个中 709,497 个对应多个学者 ID；机构条目 0），并支持 `--labels` 传入独立标注样本后按提及对计算 P/R/F1；详见 `docs/contributions/member-07/etl-implementation-b.md` §7 与 `docs/contributions/member-07/author-metrics-local-1m.json`。
- **人工审查已完成（2026-12-29）**：成员 7 已审阅并确认通过 `docs/ai/model-b/usage-log.md` B-M7-001、003、005～024（B-M7-002 于 2026-12-14 确认；B-M7-004 的成员 7 部分已确认，表映射与依赖选择待成员 1/6 确认）。
