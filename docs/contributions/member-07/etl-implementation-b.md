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
| 部署适配（SPEC-M7-DEPLOY-ADAPT） | 配置加载与启动拒绝、清单摘要/数据集版本核对、`previous_task_id` 校验与继承、版本递增、`processed_count`、不透明 `data_version`、`observation.acquired_at`、`soff-smoke-v1` 夹具转换已实现并测试；**PostgreSQL/OBS 未实现** |
| 不少于 1,000,000 条（百万级）**真实**成果入库 | **本机与 ECS 均已验证**：① 本机 Crossref 真实数据 1,000,961 行 → `SUCCEEDED`，`canonical_real=1,000,096`（valid 1,000,096 / quarantine 865 / new 1,000,096 / 弱匹配复核建议 7,537），`data_version=b-96293dcd-0001-2527f221d100`（年份 97.7% 为 2015）；② ECS 按年分桶 1,006,819 行 → `SUCCEEDED`，`canonical_real=1,006,537`（valid 1,006,537 / quarantine 282 / new 1,006,537 / 弱匹配复核建议 2,989），`data_version=b-96293dcd-0001-524f92dea128`，2015–2023 各年约 11%。数据在临时目录与服务器目录，未进入交付目录 |
| 对接成员 8 的数据库与索引 | **未做**，`outbox` 只落库，没有消费者 |
| 人工审查 | **未进行** |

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
- 作者关联与机构归一化有测试；`cluster_records`（整簇冲突检测）只有单元测试，**没有接入管线**。
- **作者消歧的 Precision / Recall / F1 没有测量**，没有独立标注样本。

## 6 增量更新与发布

增量分类为 new / updated / unchanged / duplicate；撤回只在来源明确给出 `deleted` 标记时发生，**行缺失不等于删除**。发布时先构建候选快照，与权威表对账后才把 `data_version` 切为 active 并写 outbox；"停止"与"发布"只有一个生效，由发布事务内重读状态决定。

## 7 数据质量与账目

账目口径：`read = valid + quarantine + filtered + review + withdrawn`，`valid = new + updated + unchanged + duplicate`。其中 `review`、`withdrawn` 是在 SPEC-M7-INGEST §6 基础上的扩展，**需成员 1/6 确认**。

| 指标 | 数值 | 说明 |
| --- | --- | --- |
| 测试 | 171 项通过 | 规则 30、管线/任务/故障注入/增量/来源契约 43、在线协议 12、OpenAlex 抓取 29、Crossref 抓取 41、部署适配 16 |
| 行覆盖率 | 87.9%（1614/1836 行，2026-12-26 测得、当时 161 项测试；2026-12-27 新增 10 项测试与流式发布改动后待重测） | 标准库 `trace`：列 cover 文件的 11 个模块 89.9%（`fetch_crossref` 91.2%、`fetch_openalex` 82.1%），`tasks` 329/374（88.0%）、`__main__` 35/71（49.3%）另用 `trace.Trace` 统计；只是行覆盖，不代表分支覆盖 |
| 1 万条合成数据入库 | 本次 3.75 秒（此前 1.2～1.6 秒，机器波动大） | 账目平衡；规范成果 9000；**真实成果 0** |
| 10 万条 | 约 93 秒 | 吞吐在约 2 万行后下降，疑似本机降频，不能据此得出性能结论 |
| 100 万条合成（`benchmark --rows 1000000`） | 878.89 秒（约 14.6 分钟），约 1,138 行/秒 | read 1,000,000 = valid 990,000 + quarantine 10,000；valid = new 900,000 + duplicate 90,000；账目错误 0；canonical_simulated 900,000、canonical_real 0；库 2.50 GB（2026-12-25，本机） |
| **1,000,961 条真实 Crossref 入库** | 约 45.4 分钟（03:58:02 → 04:43:29，2026-12-26，本机） | read 1,000,961 = valid 1,000,096 + quarantine 865（`EMPTY_TITLE`）；valid = new 1,000,096；review 0；弱匹配复核建议 7,537（不改处置）；`canonical_real=1,000,096`；`data_version=b-96293dcd-0001-2527f221d100`；库 6.18 GB。年份 97.7% 为 2015，代表性不足；数据在临时目录 |
| 1,000 条真实 Crossref 冒烟（`--count 1000`） | 本地，4 页 | 1,000 valid / 0 quarantine；`approved=false` 时 1,000 条全部 filtered（权限闸门生效） |
| **1,006,819 条真实 Crossref 入库（ECS，按年分桶）** | 2026-12-27 续跑后发布成功（`SUCCEEDED`，504 批，checkpoint 1,006,819） | read 1,006,819 = valid 1,006,537 + quarantine 282（`EMPTY_TITLE`）；valid = new 1,006,537；review 0；弱匹配复核建议 2,989（不改处置）；`canonical_real=1,006,537`；`data_version=b-96293dcd-0001-524f92dea128`；snapshot/outbox 各 1,006,537 行；库 6.89 GB；2015–2023 各年约 11%。首次启动在发布阶段 OOM（约 7.2 GB），`_publish` 改流式后成功 |

## 8 状态语义差异（待确认）

B 组：STOPPED 为终态，要再运行需新建任务并带 `previous_task_id`；FAILED 可 `retry`（attempt+1）。A 组的 STOPPED 为可恢复。公共状态语义需成员 1/6 确认（待确认项 C-2）。

## 9 未完成事项

1. 真实百万级数据：2026-12-26 已用 Crossref（免 key）在本机完成 1,000,961 条真实数据入库；2026-12-27 在 ECS `/opt/soff-m7-20261226` 用 `--balanced` 按年分桶完成 1,006,819 条入库（`SUCCEEDED`，`canonical_real=1,006,537`，2015–2023 各年约 11%，见 §7）。数据已归档（不进 git 仓库）：本机 `C:\Users\Helium\Desktop\soff-data-archive\local-single-cursor-20261226\`（含 `ARCHIVE.md` 与各文件 SHA-256），服务器 `/opt/soff-m7-20261226/var/crossref-1m/`；详见 `docs/contributions/member-07/data-archive.md`。
2. 人工审查 `etl_b/` 全部代码并补充 `docs/ai/model-b/usage-log.md`。
3. 与成员 8 对接入库与索引（outbox 消费、同版本对账、撤回 epoch）。
4. 作者消歧指标、机构 ROR 对照表（清单里 `organization_aliases` 目前为空，真实样本的机构全部未解析）。
5. 簇级冲突接入管线，需先确认语义。
6. 标准库之外的依赖、API、数据库语义均未改动。
