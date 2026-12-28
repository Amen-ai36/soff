# SPEC-M7-CROSSREF：Crossref 免密钥采集适配器（B 组候选实现）

日期：2026-12-25。适用分支：B 组实现分支。依据：`SPEC-M7-INGEST` §2（来源闸门、响应分类、游标翻页）、`SPEC-M7-CLEAN`（字段规范）、`SPEC-M7-DEPLOY-ADAPT`（冻结清单）。本文只描述成员 7 的采集脚本 `etl_b/fetch_crossref.py`，不修改公共 API、数据库语义和验收标准。

## 1 目标与不在范围

目标：在**不申请 API key**的前提下，从 Crossref 公开 REST API（`https://api.crossref.org/works`）按游标翻页抓取最多 100 万条期刊论文，写成冻结 JSONL 和 B 组清单，供现有 `etl_b` 入库管线直接消费。

不在范围：
- 不修改 `etl_b` 的入库、清洗、去重和发布逻辑（复用现有 `clean.py`/`pipeline.py`/`tasks.py`）。
- 不把 Crossref 写成已批准的公共来源；清单 `approved` 默认 `false`，许可确认由成员 7 或组长人工完成（与 `fetch_openalex.py` 一致）。
- 不处理非期刊论文类型（会议论文、预印本、书籍章节、数据集等）；只取 `type:journal-article`。
- 不抓取摘要全文（Crossref 摘要为 JATS XML 片段，许可状态参差，不在本期字段范围）。
- 增量水位：2026-12-28 起支持 `--incremental` 按 ETL 水位做增量抓取（`from-deposit-date`/`until-deposit-date`，默认重叠 7 天，见 `SPEC-M7-INGEST` §5.2 与本文 §5.1）；默认仍为全量抓取，`--balanced` 仍为推荐的全量模式。

## 2 为什么选 Crossref

实测（2026-12-24，本机与 ECS 服务器）：
- OpenAlex 无 key 时 `next_cursor` 为空，只能取第一页 200 条；翻页必须有免费 key。服务器上没有 key，百万级采集被阻塞。
- Crossref REST API 无需 key 即可游标翻页，`cursor=*` 起始，响应 `message.next-cursor` 续页，`message.items` 为记录数组。`total-results` 约 1.9 亿（含所有类型），`type:journal-article` 子集约 4,100 万条，足够覆盖 100 万条。
- 每页最多 1000 条。实测 2026-12-25：`rows=200` 每页约 13~15 秒（100 万条约 18 小时），`rows=1000` 每页约 6~15 秒（约 2~4 小时），且 `rows=1000` 游标翻页正常、页间无重复；故本期固定 `rows=1000`，并带 `Accept-Encoding: gzip`（实测 1000 条页从约 787 KB 降到约 155 KB）。
- `mailto=` 参数进入 Crossref 的 polite pool（礼貌池），建议请求间隔约 1 秒；不加 `mailto` 时实测易返回 429。

## 3 接口与请求

- 基础地址：`https://api.crossref.org/works`。
- 固定查询参数：
  - `filter=type:journal-article,from-pub-date:<from-year>-01-01,until-pub-date:<to-year>-12-31`（2026-12-25 实测 `to-pub-date` 不是合法过滤器，Crossref 返回 `filter-not-available`；合法名为 `from-pub-date` / `until-pub-date`）
  - `rows=1000`
  - `select=DOI,title,author,issued,is-referenced-by-count,container-title,type`
  - `cursor=<游标>`，首屏 `*`
  - `mailto=<联系邮箱>`，由 `--mailto` 或环境变量 `CROSSREF_MAILTO` 注入；未提供时拒绝运行（`SPEC-M7-INGEST` §2：User-Agent 须标明真实联系信息，未确定邮箱前不虚构）。**邮箱不写入进度文件、清单或日志**，只出现在请求 URL 参数中。
- User-Agent：`academic-etl-course-client/0.1 (mailto:<邮箱>)`。
- 超时 60 秒。请求间隔由 `--interval` 指定，默认 1.0 秒（Crossref polite pool 建议约 1 req/s）；请求前 `sleep(interval)`。
- 响应分类复用 `online.classify_response`：429/5xx 按 `Retry-After` 或指数退避重试，401/403 立即失败，200 但非 JSON / HTML 挑战页判 `SOURCE_CONTRACT_MISMATCH` 不重试。重试参数与 `fetch_openalex.py` 一致：`MAX_RETRIES=5`、`MAX_WAIT=300` 秒。

## 4 字段映射

Crossref `message.items[]` → B 组来源行（`pipeline._raw_record` 会补 `type/source/source_record_id/acquired_at/basis`）：

| B 组字段 | Crossref 字段 | 规则 |
| --- | --- | --- |
| `id` | `DOI` | 去首尾空白；缺失则空串，该行不写入（与 OpenAlex 适配器一致） |
| `title` | `title[0]` | 取数组首元素；非字符串或空则省略 |
| `year` | `issued.date-parts[0][0]` | 整数年份；缺失则省略，由清洗按 `publication_date` 推断 |
| `publication_date` | `issued.date-parts[0]` | 年/月/日按位拼成 `YYYY`、`YYYY-MM`、`YYYY-MM-DD`；只有年份时也写（精度 `year`） |
| `citation_count` | `is-referenced-by-count` | 非负整数；缺失或类型不符则省略 |
| `venue` | `container-title[0]` | 字符串；缺失则省略 |
| `authors` | `author[]` | 每项 `{name, orcid, institutions}`：`name` 为 `given + " " + family`（有 given 时），否则 `family`，否则 `name`；`orcid` 取 Crossref 的 `ORCID` 字段（若存在，交给 `clean.normalize_orcid` 校验），否则 `null`；`institutions` 恒为 `[]`（Crossref 该 `select` 不含机构）；没有可拼出姓名的作者项被丢弃 |
| `doi` | `DOI` | 仅当 `DOI` 非空时写入；清洗阶段 `normalize_doi` 会再校验 |

- `type` 固定为 `journal-article` 的行映射为 B 组 `paper`（由清单来源 `type` 决定，不逐行判断）。
- 作者字段：Crossref 的 `author` 项可能有 `given`、`family`、`name`、`ORCID`、`affiliation`（`select` 不含 `affiliation`）。`name` 取 `given + family`；无 `given` 时只取 `family`；两者皆无时取 `name`。`ORCID` 原样保留到 `orcid` 字段，由 `clean.normalize_orcid` 校验（非法值记 issue，不隔离）。
- `DOI` 在 Crossref 中通常为小写；清洗阶段 `normalize_doi` 统一小写。
- 单行 JSON 超过 `MAX_LINE_CHARS`（1 MiB）会被 `sources.py` 隔离；本期 `select` 不含摘要，正常行远小于该值。

## 5 分页、断点续抓与输出

与 `fetch_openalex.py` 相同结构，便于测试复用：

- 输出目录：`papers.jsonl`（逐页追加，每页 `flush` + `fsync`）、`fetch_state.json`（原子写：`.tmp` + `os.replace`）。
- 进度文件字段：`version`、`fingerprint`、`cursor`、`written`、`bytes`、`exhausted`。**不包含邮箱**。
- `fingerprint`：固定查询参数的 SHA-256（`filter`、`rows`、`select`，不含 `cursor` 和 `mailto`）。换过滤条件续抓同一目录会被拒绝（`FETCH_STATE_MISMATCH`）。
- 续抓：重跑同一条命令从 `state.cursor` 继续；若 `papers.jsonl` 比 `state.bytes` 短 → `FETCH_STATE_CORRUPT`；比它长（崩溃残留）→ 截断到 `state.bytes`。
- 每页：`message.items` 必须是列表，否则 `SOURCE_CONTRACT_MISMATCH`；`message.next-cursor` 为空/缺失表示结束（`exhausted=true`）；`next-cursor` 重复出现 → `SOURCE_CURSOR_LOOP`。
- 停止条件：`state.written >= count` 或 `exhausted`；页数上限 `MAX_PAGES` 兜底（`fetch_openalex.py` 同款 10,000 页，1,000,000 / 1000 = 1,000 页，足够）。
- 整页写入：实际条数为 `count` 向上取整到 1000 的倍数（`--count 1000000` 正好 1,000,000）。
- 网络错误：`URLError`、`TimeoutError`、`OSError`（含 `ConnectionResetError`，2026-12-25 实测抓取 48,534 条时出现）与 `http.client.HTTPException` 都归为可重试的 `SOURCE_NETWORK`。
- 响应带 `Content-Encoding: gzip` 时按 gzip 解压；解压失败按 `SOURCE_CONTRACT_MISMATCH` 处理。
- 空 `items` 页但 `next-cursor` 非空：按页处理（不写数据），不提前结束。
- 完成后写 `manifest.json`：`scope="crossref-articles"`、`version=1`、`sources[0]` 含 `id="crossref"`、`type="paper"`、`path="papers.jsonl"`、`format="jsonl"`、`sha256`、`url="https://api.crossref.org/works"`、`license_ref`、`is_simulated=false`、`approved`（默认 `false`，`--approve` 置 `true`）、`acquired_at`（UTC `YYYY-MM-DDTHH:MM:SSZ`，可由 `--acquired-at` 固定以便复现）、`policy` 的 `access/collect/store` 均为 `true`，`store_fields`/`display_fields` 为 B 组白名单内的字段（`title, year, publication_date, citation_count, venue, authors, doi`）。
- `--approve` 语义：表示人工已确认 Crossref 元数据许可（Crossref 元数据事实标准为 CC0 1.0 公共领域贡献，见 https://www.crossref.org/operations-and-sustainability/#metadata ；最终确认由成员 7 或组长负责）。**默认不批准**。

### 5.1 增量抓取（2026-12-28 补充）

- 触发：`--incremental`，或提供 `--since <UTC>`，或提供 `--db <ETL sqlite>`（只读读取 `watermark` 表中 `--source`，默认 `crossref` 的水位）。与 `--balanced` 互斥。
- 窗口：`[W − overlap, U]`；`--overlap-days` 默认 7；`U` 取 `--until`，其次 `--acquired-at`，否则启动时刻。过滤条件 `type:journal-article,from-deposit-date:<since>,until-deposit-date:<until>`（UTC 日期）。
- 2026-12-28 实测：`from-deposited-date` 返回 400 `filter-not-available`；`from-deposit-date`/`until-deposit-date` 有效（2026-12-20～28 共 609,536 条）；`from-created-date`（194,566 条）只含新 DOI，不含更新，故不用；`from-index-date` 8 天约 349 万条，量过大。
- 实测冒烟：`--incremental --since 2026-12-20T00:00:00Z --until 2026-12-28T00:00:00Z --count 1000` 返回 1000 行，清单与进度文件窗口字段正确，文件中无邮箱。
- 清单：`acquired_at = U`（`YYYY-MM-DDTHH:MM:SSZ`），`sources[0].incremental = {mode, watermark, since, until, until_at, overlap_days}`。
- 续抓：窗口写入 `fetch_state.json` 的 `window` 字段并在续抓时复用；`--since`/`--until` 与已存窗口不一致报 `FETCH_STATE_MISMATCH`。
- 错误：`INCREMENTAL_WINDOW_INVALID`、`INCREMENTAL_WATERMARK_MISSING`（无水位）、`FETCH_STATE_MISMATCH`。
- 测试：`IncrementalTests`（窗口参数、清单字段、水位库读取、续抓复用窗口、与 `--balanced` 互斥）。

## 6 许可与合规

- Crossref REST API 公开、无需注册；元数据以 CC0 1.0 发布（Crossref 官方声明）。抓取只取元数据（DOI、标题、作者、年份、引用数、期刊名），不取全文、摘要、PDF。
- 遵守 polite pool：带 `mailto`、约 1 req/s、失败按 `Retry-After` 退避，不轮换 IP/账号、不绕过 429。
- 不在仓库、日志或任务表中保存邮箱、密码、token；邮箱仅经环境变量或命令行参数注入。

## 7 测试与验收

离线测试 `etl_b/tests/test_fetch_crossref.py`（全部合成响应，不联网）：
- 字段映射：完整记录、缺失字段省略、作者姓名拼装（given+family / 仅 family / name）、ORCID 保留、`date-parts` 年/月/日/缺失、`citation_count` 类型、`title`/`container-title` 空数组。
- 请求构造：`mailto` 必填拒绝（`SOURCE_AUTH_OR_POLICY` 或 `--mailto` 参数错误）、`cursor=*` 起始、`next-cursor` 续页。
- 断点续抓：中途 401 失败后从游标继续、崩溃残留截断、不同过滤条件拒绝、已完成不重复请求。
- 限流与重试：429 + `Retry-After`、503 指数退避、挑战页不重试、重复游标、无 `items` 列表。
- 清单：`load_manifest` 可加载、`approved` 默认 `false`、`is_simulated=false`、字段白名单合法。
- 进度文件与清单不含邮箱。
- 验收：`python -B -m unittest discover -s etl_b/tests -t .` 全部通过；`--count 1000` 冒烟在服务器上真实运行成功并产出可加载清单；随后 `--count 1000000` 抓取。

## 8 风险与待确认

- Crossref 官方限流政策可能调整；若 429 频繁，需降低 `--interval` 或申请 polite pool 更高配额（需邮箱）。
- 1,000 页 × 1000 条 ≈ 2 小时 44 分（2026-12-26 实测）；中断可续抓。
- 过滤条件 `from-pub-date`/`until-pub-date` 只影响 `published` 日期在范围内的记录，跨年记录按 Crossref 的日期语义。具体年份范围由运行参数 `--from-year/--to-year` 决定（默认 2015–2023，与 OpenAlex 适配器一致）。实测该过滤条件下 `total-results` 约 4,056 万条。
- **年份分布偏斜与 `--balanced` 模式（2026-12-26 实测）**：默认单游标模式下返回顺序不按日期排序，前 100 万条中 2015 年占 97.7%（978,140 条）、2016 年 15,295、2017 年 2,767，其余各年 168~1,140。`sort` 与 `cursor` 不能同用（实测 400）。**解决办法**：`--balanced` 按年份分桶（`bucket_plan`），每年一个独立的游标与配额（count 均分到各年，各向上取整到整页），写入同一个 `papers.jsonl`；`fetch_state.json` 记录 `mode: "balanced"` 与每桶的 `cursor/written/exhausted`，可断点续抓。实测服务器 `--count 9000 --balanced` 得到 9 年各 1000 条。
- 真实数据许可的最终确认、以及"百万级"规模口径写入公共文件，仍需成员 1/6 确认（`SPEC-M7-INGEST` §7）。

## 9 实测结果（2026-12-26，本机 Windows，Python 3.14.3 / SQLite 3.50.4）

- 首次抓取为默认单游标模式（1,000,961 条，2015 年占 97.7%）；其后新增 `--balanced` 按年份分桶模式，2015–2023 每年各取一段游标，用来修正年份偏斜。服务器（ECS `ecs-a0a1`，Python 3.10.12）`--count 9000 --balanced` 冒烟：9 年各 1000 条（2026-12-26）。

- 抓取：1,001 页 × 1000 条，1,000,961 行（整页写入，比 `--count 1000000` 多 961），583,676,915 字节，01:13:46 → 03:57:27（约 2 小时 44 分）；SHA-256 `7e82c4e21cbb74bbd70348899334617733f975bdc57a7a2009d47647ad9db43c`。
- 字段完整度：无作者 57,051（5.7%）、无标题 865、无年份 0、无期刊名 0、无 DOI 0、重复 DOI 0；作者条目 4,406,209（平均 4.4/条）。
- 入库：任务 `T2ad9b291f62d`，`SUCCEEDED`，03:58:02 → 04:43:29（约 45.4 分钟），501 批 × 2000 条；read 1,000,961 = valid 1,000,096 + quarantine 865（全部 `EMPTY_TITLE`）；valid = new 1,000,096；review 0；弱匹配复核建议 7,537 条写入 `review` 表（不改变处置、不自动合并）；`data_version=b-96293dcd-0001-2527f221d100`，`canonical_real=1,000,096`、`canonical_simulated=0`；SQLite 库 6.18 GB。
- 100 万条合成基准（`benchmark --rows 1000000`）：878.89 秒，约 1,138 行/秒，账目错误 0，`canonical_simulated=900,000`、`canonical_real=0`，库 2.50 GB。
- 以上单游标结果在本机完成。

### 9.1 服务器按年分桶（2026-12-26 至 2026-12-27，ECS，Python 3.10.12 / SQLite 3.37.2）

- 抓取：`--count 1000000 --balanced --approve`，1,006,819 行（去重后 1,006,819，重复 id 0），`papers.jsonl` 652,014,434 字节，SHA-256 `83c0ae8dbe510a16e4164e0c9e84ebacf5186dcc36020e298a5a72f9d17f20c2`；`manifest.json` SHA-256 `a95a1592050632ef8ef471443f4958bf8feb55b2353fe7b15ae4464645cadfe6`，`approved=true`，`acquired_at=2026-12-26T18:24:47Z`。
- 年份分布（抓取）：2015 112,892 / 2016 111,947 / 2017 111,830 / 2018 111,970 / 2019 111,890 / 2020 111,000 / 2021 111,826 / 2022 111,674 / 2023 111,790（各年约 11.0%～11.2%）。
- 抓取在 959,842 行（2023 桶 64,813）时遇 HTTP 404 中断，同命令断点续抓后完成；随后把 HTTP 404 加入可重试状态码并补测试。
- 入库：任务 `T42a373b277b9`，首次启动（2026-12-27 02:25）在发布阶段被 OOM 杀死（python3 anon-rss 约 7.2 GB，服务器 7.5 GB 内存、无 swap）；把 `_publish` 改为分块流式后 15:44 左右续跑，`SUCCEEDED`，stage `published`，504 批，checkpoint 1,006,819。
- 账目：read 1,006,819 = valid 1,006,537 + quarantine 282（全部 `EMPTY_TITLE`）；valid = new 1,006,537（duplicate/updated/unchanged/filtered/review/withdrawn 0）；弱匹配复核建议 2,989 条写入 `review` 表（`weak_match`，不改变处置、不自动合并）。
- 发布版本：`data_version=b-96293dcd-0001-524f92dea128`，`canonical_real=1,006,537`、`canonical_simulated=0`，`snapshot_hash=524f92dea12817b90a33b2b216dff6e6e9203eda1b41ac851546c01567c7a951`；snapshot 1,006,537 行、outbox 1,006,537 行；SQLite 库 6,886,150,144 字节（约 6.89 GB）。
- 年份分布（入库后）：2015 112,892 / 2016 111,945 / 2017 111,777 / 2018 111,870 / 2019 111,798 / 2020 110,969 / 2021 111,825 / 2022 111,674 / 2023 111,787。
