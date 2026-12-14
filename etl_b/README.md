# B 组数据采集与 ETL 本地候选实现

成员 7 · 2026-12-13 · 对应 SPEC-M7-CLEAN / RESOLVE / INGEST 与构件设计 01～03。

依赖 Python 标准库与 SQLite，本机验证环境为 Python 3.14.3 / SQLite 3.50.4。**这是本地候选实现，不是已批准的技术栈**；SQLite 与 Python 的选择不构成公共契约，最终主线由成员 1/6 决定。

## 运行

在仓库根目录执行：

```bash
python -B -m unittest discover -s etl_b/tests -t . -v        # 111 项测试
python -B -m etl_b.tests.benchmark --rows 10000              # 1 万条合成数据

python -B -m etl_b --db etl.sqlite3 create <manifest.json> --key <幂等键> --batch-size 100
python -B -m etl_b --db etl.sqlite3 run <task_id> [--stop-after-batches N]
python -B -m etl_b --db etl.sqlite3 status|stop|retry <task_id>
python -B -m etl_b --db etl.sqlite3 report
python -B -m etl_b --db etl.sqlite3 approve-title <work_id> <标题> <操作人> <原因>
```

清单格式见 `etl_b/sources.py` 的 `load_manifest`，测试里的 `etl_b/tests/helpers.py` 有可直接参考的生成方法。

## 模块

| 模块 | 职责 | 对应设计 |
| --- | --- | --- |
| `clean.py` | 文本比较键、DOI/专利号/ORCID/ROR 规范化、日期精度、年份、引用数、金额、必填项、四类成果清洗 | SPEC-M7-CLEAN §2 |
| `gate.py` | 记录/字段级许可，字段白名单，无存储依据的强标识只留摘要 | CLEAN §2.9、设计 02 §3 |
| `resolve.py` | 成对比较、簇冲突检测（无约束并查集的替代）、作者关联、机构归一化 | SPEC-M7-RESOLVE |
| `sources.py` | 清单校验（HTTPS、路径越界、许可、白名单）、冻结文件哈希校验、JSONL/CSV 读取 | INGEST §2 |
| `pipeline.py` | 逐行处置、强键去重、稳定 ID 注册、人工标题、弱匹配提议、账目 | CLEAN/RESOLVE/INGEST §5–6 |
| `tasks.py` | 幂等创建、同范围互斥、租约+执行代次令牌、批次事务与回执、退避、停止/重试、候选版本发布 | INGEST §1、§3–5，设计 01 §3 |
| `online.py` | 响应分类（429/5xx 可重试、挑战页判契约不匹配）、Retry-After 秒/日期、游标翻页与循环检测；不联网，取数函数注入 | INGEST §2.4，设计 01 |
| `fetch_openalex.py` | OpenAlex 抓取（需 API key 才能翻页）、断点续抓、生成冻结 JSONL 和清单；清单默认 `approved=false` | INGEST §2 |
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
| B-C10 强键与冲突 | `test_strong_conflict_goes_to_review_not_overwrite`、`cluster_records` 单测 | 通过（簇冲突为纯函数，**管线中只做成果级冲突检测**，未对整簇回溯 review） |
| B-C11 作者与机构 | `test_same_name_authors_*`、`test_author_and_institution_resolution`、institution 单测 | 通过 |
| B-C12 稳定 ID | `test_stable_ids_across_order_and_rerun` | 通过（输入顺序反转、重跑）。**合并后撤销、拆分未实现** |
| B-C13 增量分类 | `test_incremental_classification_and_idempotent_replay`、`test_missing_rows_are_not_deletions` | 通过 |
| B-C14 水位 | `test_stop_wins_over_publish`、`test_publish_swaps_versions_and_reconciles` | 部分：已测"停止与发布只有一个生效"、版本切换。**水位字段本身未实现**；入库/索引/核验各点注入失败只测了批次提交前后 |
| B-C15 撤回即时生效 | `test_withdrawal_takes_effect_in_authoritative_view_immediately` | 部分：权威视图立即生效；**epoch 阻断旧索引/缓存/PIT 未实现**（无索引） |
| B-C16 同版本对账 | `test_publish_swaps_versions_and_reconciles` | 部分：只对账快照与权威表的 ID 集合；**没有对接外部索引**（C-4 待成员 8） |
| B-C17 计数口径 | `test_batch_ledger_example_from_design`、`test_end_to_end_counts_and_ledger` | 通过；真实/模拟单列 |

## 真实数据抓取（OpenAlex）

```bash
export OPENALEX_API_KEY=<免费 key，https://openalex.org/settings/api>
python -B -m etl_b.fetch_openalex --out <目录> --count 10000 --approve
python -B -m etl_b --db etl.sqlite3 create <目录>/manifest.json --key real1 --batch-size 200
python -B -m etl_b --db etl.sqlite3 run <task_id>
```

- 无 key 只能取第一页（实测第二页起 401），所以 `--count` 超过 200 且无 key 时脚本直接拒绝，不发请求。
- 中途失败后重跑同一条命令即可续抓；换过滤条件会被拒绝。`--approve` 表示已人工确认许可（OpenAlex 数据为 CC0，最终确认由成员 7 或组长负责）。
- 已用 200 条真实样本在临时目录验证过完整流水线；**1 万条尚未抓取**，所以真实成果计数仍不满足要求。

## 容量

`python -B -m etl_b.tests.benchmark --rows 10000`：1 万条合成论文（含 10% 重复、1% 非法 DOI）约 1.2～1.6 秒入库，账目平衡，规范成果 9000，其中**真实公开成果计数为 0**（全部为模拟标记数据）。

10 万条在本机约 93 秒，但吞吐在约 2 万行后下降。排查结论：本机持续单核负载约 3 秒后固定 CPU 工作量耗时升至 5～6 倍（疑似降频），**不能据此得出代码性能结论**，也没有在其他机器上复测。百万级未测。

## 未完成与已知限制

- **真实数据未达标。** 抓取脚本已写好并验证过 200 条，但满 1 万条需要 API key，尚未执行。`online.py` 只含与来源无关的协议处理；OpenAlex、DBLP、NSF、CORDIS 的具体适配器（字段映射、认证、限速）未实现，设计里"待核实"的接入路径仍待核实。因此**「不少于 10,000 条真实学术成果入库」这条核心要求目前没有满足**，现有 1 万条是合成数据。
- **没有对接外部索引或成员 8 的数据库。** 存储是本地 SQLite；`outbox` 只落库，没有消费者。发布对账只比对本地快照。
- **STOPPED 为终态**是 B 组语义，与 A 组可恢复不同，需成员 1/6 确认（C-2）。
- 账目新增 `review`、`withdrawn` 两类，扩展了 SPEC-M7-INGEST §6 的提案账目，需确认。
- 退避参数（1/2/4/8 秒、最多 4 次）、租约 30 秒是候选配置，不是已批准值。
- 簇级冲突检测（`cluster_records`）有单测但没有接入管线；管线只在写入时逐条检查成果级冲突。
- 行覆盖率（标准库 `trace`，2026-12-14，111 项测试）：`etl_b` 非测试代码合计 87%（clean 81%、fetch_openalex 82%、tasks 86%、sources 87%、resolve 90%、pipeline 95%、online 96%、gate/store 100%）。这只是行覆盖，不代表分支或边界覆盖；`fetch_openalex.py` 未覆盖的是真实联网部分，`resolve.py` 的机构别名表构建和 `tasks.py` 部分错误分支未被执行。单行超过 1 MiB 的行按坏行隔离，非法 UTF-8 判契约不匹配且不重试（均有测试）；没有 XXE 测试（未实现 XML 适配器）。
- 作者消歧的 Precision/Recall/F1（SPEC-M7-RESOLVE §6）没有独立标注样本，**没有测量**。
- **人工审查尚未进行**，见 `docs/ai/model-b/usage-log.md` B-M7-001。
