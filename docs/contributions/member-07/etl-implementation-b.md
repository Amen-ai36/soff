# B 组数据采集与 ETL：实现说明与数据质量（成员 7 供稿）

日期：2026-12-14。适用：B 组候选实现 `etl_b/`。本章是供成员 6 汇编的章节草稿，不是已批准的公共契约。对应 SPEC-M7-CLEAN / RESOLVE / INGEST 与构件设计 01～03。

## 1 范围与状态

依赖 Python 标准库和 SQLite（本机 Python 3.14.3 / SQLite 3.50.4）。**这是本地候选实现，技术栈尚未由成员 1/6 批准**，选择 SQLite 不构成公共契约。

| 项 | 现状 |
| --- | --- |
| 清洗、权限闸门、去重/消歧、增量、任务控制、版本发布 | 已实现并测试 |
| 冻结文件（JSONL/CSV）导入 | 已实现并测试 |
| 在线协议处理（限流退避、挑战页识别、重复游标检测） | 已实现并测试，仅用模拟响应 |
| OpenAlex 抓取脚本 | 已实现并用模拟响应测试；真实小样本（200 条）已走通完整流水线；百万级 OpenAlex 采集需 API key，未用该路径执行 |
| Crossref 抓取脚本（`fetch_crossref.py`，SPEC-M7-CROSSREF） | 已实现并用模拟响应测试（离线 41 项）；**免 key** 游标翻页；2026-12-26 本机抓取 1,000,961 条并全量入库；2026-12-26～27 在 ECS 用 `--balanced` 按年分桶抓取 1,006,819 条并全量入库 |
| 部署适配（SPEC-M7-DEPLOY-ADAPT） | 配置加载与启动拒绝、清单摘要/数据集版本核对、`previous_task_id` 校验与继承、版本递增、`processed_count`、不透明 `data_version`、`observation.acquired_at`、`soff-smoke-v1` 夹具转换已实现并测试；**PostgreSQL/OBS 未在 `etl_b` 内实现**（2026-12-28/29：经成员 8 `backend_b` 完成 RDS/CSS 发布，OBS 全量快照由 `soff-obs@b` 定时任务归档，见 §9 第 3、8 项） |
| 不少于 1,000,000 条（百万级）**真实**成果入库 | **本机与 ECS 均已验证**：① 本机 Crossref 真实数据 1,000,961 行 → `SUCCEEDED`，`canonical_real=1,000,096`（valid 1,000,096 / quarantine 865 / new 1,000,096 / 弱匹配复核建议 7,537），`data_version=b-96293dcd-0001-2527f221d100`（年份 97.7% 为 2015）；② ECS 按年分桶 1,006,819 行 → `SUCCEEDED`，`canonical_real=1,006,537`（valid 1,006,537 / quarantine 282 / new 1,006,537 / 弱匹配复核建议 2,989），`data_version=b-96293dcd-0001-524f92dea128`，2015–2023 各年约 11%。数据在临时目录与服务器目录，未进入交付目录 |
| 对接成员 8 的数据库与索引 | 2026-12-28 经成员 8 `backend_b` 完成样本 1,000 / 10,000 / 100,000 条与全量 1,006,537 条发布到 RDS 样本库与 CSS 索引并对账（`ids_match=true`，见 `cloud-sample-validation-20261228.md` §5.2）；`etl_b` 自身 `outbox` 仍只落库，没有消费者 |
| 人工审查 | 成员 7 已于 2026-12-29 审阅并确认通过（见 `docs/ai/model-b/usage-log.md` B-M7-001、003、005～024） |

## 2 数据流

```
来源清单(manifest) ──校验──▶ 冻结文件/在线抓取 ──SHA-256 校验──▶ 逐行读取
   │                                                              │
   │                         坏行/超长行 ──▶ 隔离(quarantine)       ▼
   │                                                    清洗 clean（规范化、必填、年份、DOI…）
   │                                                              │ 非法 ──▶ 隔离
   ▼                                                              ▼
 许可策略 ───────────────────────────────▶ 权限闸门 gate（记录/字段级白名单）
 (access/collect/store 必须为真)                                   │ 未批准 ──▶ filtered
                                                                  ▼
                                      去重/消歧 resolve（强键、弱匹配、作者、机构）
                                          │ 强键冲突/弱匹配 ──▶ review（人工）
                                          ▼
                                   观察记录 → 规范成果 → 候选快照 → 对账 → 发布(data_version active) → outbox
```

任务由 `Scheduler` 驱动：幂等创建（`request_key` + 参数哈希）、同范围互斥、30 秒租约、执行令牌（接管后旧写入者被拒绝）、批次事务与回执、最多 4 次自动退避（1/2/4/8 秒）。以上数值为候选配置，不是已批准值。

## 3 数据源

| 来源 | 类型 | 许可 | 状态 |
| --- | --- | --- | --- |
| OpenAlex Works API | 论文 | 数据 CC0（见其公开声明，**最终许可确认由成员 7 或组长负责**） | 抓取脚本已写；无 key 仅能取第一页（实测，第二页起 401） |
| Crossref Works API | 论文 | 元数据 CC0 1.0（Crossref 公开声明，**最终确认由成员 7 或组长负责**） | **免 key 游标翻页已实测**：本机 1,000,961 条、ECS 按年分桶 1,006,819 条入库（见 §7） |
| DBLP / NSF / CORDIS 等 | 论文 / 项目 | 见调研稿 | **未实现适配器** |
| 国内专利、项目 | 专利 / 项目 | 未取得 | **未覆盖**，见 `research/20261011-source-validation.md` |

数据必须遵守版权、隐私和爬虫伦理：请求只带通用客户端名，不带个人信息；API key 不写入任何文件（进度文件有测试断言不含 key）。

## 4 清洗规则（SPEC-M7-CLEAN）

DOI 规范化为 `10.<4–9 位数字>/…`，非法进隔离区；专利号、ORCID、ROR 规范化；日期保留精度；年份范围检查；引用数非负；金额与币种；四类成果的必填项。规则样例复用 `docs/contributions/member-07/requirements/fixtures/rule-cases.json`，30 项规则测试全部通过。

## 5 去重与消歧（SPEC-M7-RESOLVE）

- 强键：同一 DOI/专利号等规范化后相同才合并。强键相同但标题冲突，进入 review，不覆盖。
- 弱匹配（同类型、标题键、年份相同且有同名作者）**只产生人工审核建议，不自动合并**。
- `src:<来源>` 命名空间只用于同来源重跑的幂等，不参与跨记录匹配或冲突判断（曾因此误判 900 行，见 B-M7-C02）。
- 作者关联与机构归一化有测试；`cluster_records`（整簇冲突检测）已接入管线（2026-12-27，SPEC-M7-RESOLVE §2.1）：`pipeline._resolve` 先取入站记录 + 沿共享强标识可达的同类型成果组成候选簇，把入站记录与簇内既有成果的已登记强标识一起交给 `cluster_records`；有互斥值（单成果沿用 `STRONG_ID_CONFLICT`，多成果 `CLUSTER_CONFLICT`）或簇内多于一个成果时整簇进入 review，复核记录 `work_ids` 列出整簇、`detail` 含 `strong`/`cluster`/`conflicts`；既有成果保持上次已批准值，不自动传递合并、不自动裁决。当前清洗规则下论文每条记录只有一个跨记录强标识（DOI），真实 Crossref 数据未触发多成果簇分支（review=0），多命名空间分支由 `ClusterConflictTests` 用多强标识登记数据覆盖。
- **作者消歧的 Precision / Recall / F1 不适用**：没有独立人工标注样本（SPEC-M7-RESOLVE §6 零分母报告不适用，不填 100%）。`etl_b/metrics.py` 给出真实数据描述性统计（见 §7），并支持 `--labels` 传入独立标注样本后按提及对计算 P/R/F1（`pairwise_prf`，合成样本测试覆盖）。
- 机构归一化：`etl_b/aliases.py` 从 ROR 数据转储生成清单 `organization_aliases` 候选表（只取 active、显示名/别名、比较键全等；同键多 ROR 丢弃；已由成员 7 于 2026-12-29 人工批准并写入新版本清单 `manifest-v2.json`）。OpenAlex 抓取透传机构 `ror`（`clean.normalize_ror` 校验后直接作为机构 ID）；Crossref 适配器 `institutions` 恒为空数组（SPEC-M7-CROSSREF §4），真实 Crossref 样本机构条目数为 0，机构解析率不适用。2026-12-28 已下载真实 ROR v2.17 转储生成正式对照表，2026-12-29 人工批准写入新版本清单（见 §9 第 4 项）。

## 6 增量更新与发布

增量分类为 new / updated / unchanged / duplicate；撤回只在来源明确给出 `deleted` 标记时发生，**行缺失不等于删除**。发布时先构建候选快照，与权威表对账后才把 `data_version` 切为 active 并写 outbox；"停止"与"发布"只有一个生效，由发布事务内重读状态决定。

## 7 数据质量与账目

账目口径：`read = valid + quarantine + filtered + review + withdrawn`，`valid = new + updated + unchanged + duplicate`。其中 `review`、`withdrawn` 是在 SPEC-M7-INGEST §6 基础上的扩展，**需成员 1/6 确认**。

| 指标 | 数值 | 说明 |
| --- | --- | --- |
| 测试 | 247 项通过（2026-12-29，`origin/b` @ `e5f8a02`） | 188 项为 2026-12-27 快照；此后新增水位、管理员合并/拆分、OBS、增量抓取共 59 项，合计 247 项。分类：规则 30、管线/任务/故障注入/增量/来源契约 48、在线协议 12、OpenAlex 抓取 30、Crossref 抓取 41、部署适配 16、指标与别名表 11（`test_metrics_aliases.py`）；复跑记录见 `b-group-unified-test-20261229.md` |
| 行覆盖率 | 86.5%（1912/2211 行，188 项测试，2026-12-27） | 标准库 `trace.Trace(count=1)` 统一统计 15 个模块（新增 `aliases` 84.0%、`metrics` 91.3%；`pipeline` 95.5%、`tasks` 359/406 88.4%、`__main__` 34/72 47.2%、`fetch_crossref` 84.2%、`fetch_openalex` 81.8%）；只是行覆盖，不代表分支覆盖 |
| 1 万条合成数据入库 | 本次 3.75 秒（此前 1.2～1.6 秒，机器波动大） | 账目平衡；规范成果 9000；**真实成果 0** |
| 10 万条 | 约 93 秒 | 吞吐在约 2 万行后下降，疑似本机降频，不能据此得出性能结论 |
| 100 万条合成（`benchmark --rows 1000000`） | 878.89 秒（约 14.6 分钟），约 1,138 行/秒 | read 1,000,000 = valid 990,000 + quarantine 10,000；valid = new 900,000 + duplicate 90,000；账目错误 0；canonical_simulated 900,000、canonical_real 0；库 2.50 GB（2026-12-25，本机） |
| **1,000,961 条真实 Crossref 入库** | 约 45.4 分钟（03:58:02 → 04:43:29，2026-12-26，本机） | read 1,000,961 = valid 1,000,096 + quarantine 865（`EMPTY_TITLE`）；valid = new 1,000,096；review 0；弱匹配复核建议 7,537（不改处置）；`canonical_real=1,000,096`；`data_version=b-96293dcd-0001-2527f221d100`；库 6.18 GB。年份 97.7% 为 2015，代表性不足；数据在临时目录 |
| 1,000 条真实 Crossref 冒烟（`--count 1000`） | 本地，4 页 | 1,000 valid / 0 quarantine；`approved=false` 时 1,000 条全部 filtered（权限闸门生效） |
| **1,006,819 条真实 Crossref 入库（ECS，按年分桶）** | 2026-12-27 续跑后发布成功（`SUCCEEDED`，504 批，checkpoint 1,006,819） | read 1,006,819 = valid 1,006,537 + quarantine 282（`EMPTY_TITLE`）；valid = new 1,006,537；review 0；弱匹配复核建议 2,989（不改处置）；`canonical_real=1,006,537`；`data_version=b-96293dcd-0001-524f92dea128`；snapshot/outbox 各 1,006,537 行；库 6.89 GB；2015–2023 各年约 11%。首次启动在发布阶段 OOM（约 7.2 GB），`_publish` 改流式后成功 |
| **作者消歧描述性指标**（本机 1,000,961 条 Crossref 库，`python -m etl_b.metrics --immutable`，只读，2026-12-27） | 4 次全表扫描，约 20 分钟 | 作者提及 4,405,541 条：ORCID 74,064、来源作者 ID 0、无强证据 4,331,477（98.3%）；学者 ID 4,395,153 个（强证据 63,676、匿名 4,331,477）；强证据学者提及次数：1 次 56,227、2 次 5,686、3 次 1,170、4–18 次 593；姓名比较键 2,466,534 个，其中 709,497 个（28.8%）对应多个学者 ID（同名或无强证据作者保持独立 ID）；机构条目 0（已解析 0，Crossref 不含机构）。**Precision/Recall/F1 不适用**（无独立人工标注样本，不填 100%）。证据 `docs/contributions/member-07/author-metrics-local-1m.json` |
| **B 组云端小样本联调（ECS → RDS → CSS，2026-12-28）** | 真实 Crossref 样本 1,000 → 10,000 → 100,000 条分批 ETL（任务 `Tef6452616dec` / `Tefd4b4d937ca` / `T41cf4087d626`；1,000 档含 `stop-after-batches 2` 中断后续跑成功） | 经成员 8 `backend_b`（origin/b `608fefc`）写入 RDS 样本库 `soff_b_sample`：`migrate` 15 表；三档 release 的 work 数 1,000 / 10,000 / 100,000、scholar 3,921 / 41,612 / 459,670，ID 与 ETL 快照逐个相等；模拟夹具 5 条另发布为 real 0 / simulated 5；重复发布幂等。CSS 三个 `soff-dev-b-m7-sample-real-*` 索引 1,000 / 10,000 / 100,000 文档、ID 相等、`simulated=true` 0；候选映射 `wildcard` 在 7.10.2 不支持，样本改用 `keyword`。发布内存 100,000 档 1.24 GB，当时按线性外推全量约 12 GB 未执行；同日晚成员 8 流式版本（origin/b `95c5138`）下全量 1,006,537 条发布与索引成功（`dv_6e9ff0ae1595463fa58f91fe878767e4`，real 1,006,537 / simulated 0，RDS 4,776 MB、work 1,006,537 / scholar 4,711,258；CSS 索引 `soff-dev-b-m8-idx_dee6b095b2cf414484cb1d362b7d0ad0` 1,006,537 文档，别名 `soff-dev-b-m8-current`，`ids_match=true`，集群 green；仍用管理员账号）。OBS 已用 ECS 实例委托上传样本并经 `soff-obs@b` 归档全量 1,006,537 条快照（见 §9 第 8 项与 `cloud-sample-validation-20261228.md` §5.3）。详见 `cloud-sample-validation-20261228.md` |

## 8 状态语义差异（待确认）

B 组：STOPPED 为终态，要再运行需新建任务并带 `previous_task_id`；FAILED 可 `retry`（attempt+1）。A 组的 STOPPED 为可恢复。公共状态语义需成员 1/6 确认（待确认项 C-2）。

## 9 未完成事项

1. 真实百万级数据：2026-12-26 已用 Crossref（免 key）在本机完成 1,000,961 条真实数据入库；2026-12-27 在 ECS `/opt/soff-m7-20261226` 用 `--balanced` 按年分桶完成 1,006,819 条入库（`SUCCEEDED`，`canonical_real=1,006,537`，2015–2023 各年约 11%，见 §7）。数据已归档（不进 git 仓库）：本机 `C:\Users\Helium\Desktop\soff-data-archive\local-single-cursor-20261226\`（含 `ARCHIVE.md` 与各文件 SHA-256），服务器 `/opt/soff-m7-20261226/var/crossref-1m/`；详见 `docs/contributions/member-07/data-archive.md`。
2. 人工审查 `etl_b/` 全部代码并补充 `docs/ai/model-b/usage-log.md`：成员 7 已于 2026-12-29 审阅并确认通过（B-M7-001、003、005～024；B-M7-002 于 2026-12-14 确认）。
3. 与成员 8 对接入库与索引：2026-12-28 已完成真实 Crossref 样本 1,000 → 10,000 → 100,000 条经 `backend_b`（origin/b `608fefc`）写入 RDS 样本库 `soff_b_sample` 与 3 个 CSS 样本索引 `soff-dev-b-m7-sample-real-*` 的三处计数/ID 对账（真实 1,000 / 10,000 / 100,000，模拟 0；模拟夹具 5 条另测）；同日晚用成员 8 流式版本（origin/b `95c5138`）完成**全量 1,006,537 条**发布与索引：`dv_6e9ff0ae1595463fa58f91fe878767e4`（real 1,006,537 / simulated 0），RDS `soff_b_sample` 4,776 MB（work 1,006,537、scholar 4,711,258），CSS 索引 `soff-dev-b-m8-idx_dee6b095b2cf414484cb1d362b7d0ad0`（1,006,537 文档，别名 `soff-dev-b-m8-current`），`ids_match=true`，集群 green；详见 `cloud-sample-validation-20261228.md` §5.2。未做：outbox 消费、撤回 epoch、`migrate --down` 回退验证、成员 8 查询接口端到端验证；仍用管理员账号（B 组受限业务账号未创建）；OBS 已用 ECS 实例委托临时凭据完成样本上传，并经 `soff-obs@b` 归档全量快照；仍缺 B 组受限 AK/SK 与回读/清理权限。
4. 作者消歧指标、机构 ROR 对照表：2026-12-27 已补 `etl_b/metrics.py`（真实 100 万条库描述性统计，P/R/F1 因无独立标注样本报告不适用）与 `etl_b/aliases.py`（ROR 转储 → `organization_aliases` 候选表）；OpenAlex 透传机构 `ror`。2026-12-28 从官方 `ror-community/ror-data` 仓库取得 v2.17（2026-12-14）转储并生成候选表（153,858 条 → 227,251 键，丢弃歧义 1,703、非活跃 3,955；归档在仓库外 `soff-data-archive\ror-data-v2.17-20261214\`，见 `data-archive.md`），2026-12-29 经成员 7 **人工批准**并写入新版本清单 `manifest-v2.json`（`version: 2`，227,251 个别名；ECS 归档指纹 `2ee0a929…` / 本地归档指纹 `4c29a74d…`；原 `manifest.json` 未改动，按 SPEC 需用新清单新建任务后生效；Crossref 无机构条目，不影响已发布版本；见 `data-archive.md` §3.1）。真实 Crossref 样本机构条目数为 0（适配器不取机构）；独立标注样本仍待人工标注。
5. 簇级冲突接入管线：2026-12-27 已按 SPEC-M7-RESOLVE §2.1 语义接入（`cluster_records` 整簇检查），有测试；当前数据模型下论文只有一个跨记录强标识，多成果簇分支未被真实数据触发。
6. 成功水位（watermark）与增量抓取：2026-12-28 已按 SPEC-M7-INGEST §5.1 实现水位（`watermark` 表；只在发布事务内与 active 版本切换一起推进，失败/停止/检查点不推进，单调不回退，按来源独立；`etl_b report` 输出 `watermarks`），`WatermarkTests` 5 项。同日按 §5.2 实现水位驱动的增量抓取（`etl_b/incremental.py`；Crossref `--incremental`/`--since`/`--db`/`--until`/`--overlap-days`，过滤字段 `from-deposit-date`/`until-deposit-date`；窗口 `[W-overlap, U]`，`U` 写入清单 `acquired_at` 与 `sources[0].incremental`；续抓复用 `fetch_state.json` 的 `window`），新增 27 项测试（Crossref `IncrementalTests` 8 项、`IncrementalLoopTests` 1 项、`test_incremental.py` 18 项）。2026-12-28 真实探测后修正：Crossref 不支持 `from-deposited-date`，改用 `from-deposit-date`（8 天窗口约 61 万条），真实冒烟 `--since 2026-12-20T00:00:00Z --until 2026-12-28T00:00:00Z --count 1000` 返回 1000 行；OpenAlex 免费层对 `from_updated_date`/`from_created_date` 返回 403（需 Member+/Partner 计划），已撤回 OpenAlex 增量模式，仍为全量快照导入。抓取器不做删除检测，增量不替代定期全量对账。
7. 人工合并/撤销合并/拆分：2026-12-28 已按 SPEC-M7-RESOLVE §3.1 实现（`etl_b/governance.py`，CLI `merge`/`undo-merge`/`split`/`redirect`，写 `work_merge_log`/`work_split_log`/`work_redirect`，审计必填，同命名空间不同强标识的合并在当前数据模型下拒绝 `STRONG_ID_CONFLICT`），`GovernanceTests` 9 项。
8. OBS 上传：2026-12-28 已按 `SPEC-M7-OBS` 实现（`etl_b/obs.py`，标准库 SigV4 路径风格，上传来源原始文件、批次回执、SQLite 在线备份；CLI `obs-upload`/`obs-get`；本地模拟服务 18 项测试）；**真实 OBS 上传 2026-12-29 部分验证**：ECS 实例委托（agency）临时凭据（元数据服务取得，不落盘）以 `OBS_PREFIX=dev/b/datasets/` 对 1,000 条样本任务 `Tef6452616dec` 上传成功（原始文件 1 个 + 批次回执 5 个，PUT 2xx、退出码 0；见 `cloud-sample-validation-20261228.md` §5.3）。委托仅允许 `dev/b/datasets/*` 的 PutObject（`dev/b/imports/*`、List、Get、Delete 均 403），与设计的 `dev/b/raw/`、`dev/b/batches/` 前缀不一致；回读校验、清理与 B 组受限 AK/SK 仍未验证（候选变量名 `OBS_ACCESS_KEY_ID`/`OBS_SECRET_ACCESS_KEY`，可选 `OBS_SECURITY_TOKEN`）。2026-12-29 对照 A 组补齐 `/etc/soff-obs/b.env` 并启用 `soff-obs@b.timer`，用同一实例委托把全量 1,006,537 条快照导出为 159 个分片并提交 `dev/b/datasets/bda5abda5f3648fabba611be6ab6b22a/manifest.json`（重复运行幂等）；回读/列表/删除仍 403。另用 `etl_b obs-upload Tef6452616dec --backup` 上传样本任务 SQLite 在线备份成功（`dev/b/datasets/backups/b/20261229T091125Z.sqlite3`，5,894,144 字节，SHA-256 `4e0a39f7…`）；全量任务 `T42a373b277b9` 的原始 `papers.jsonl`（652,014,434 字节，SHA-256 `83c0ae8d…`）与 504 个批次回执已上传 `dev/b/datasets/raw/…`、`dev/b/datasets/batches/T42a373b277b9/…`；全量 `etl.sqlite3` 未上传备份。
9. 标准库之外的依赖、API、数据库语义均未改动。
