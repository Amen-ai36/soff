# A 组数据采集与 ETL 本地实现

[最终答辩数据链路实测及恢复步骤](../docs/contributions/member-02/deployment/cloud-defense.md)

[百万真实论文验收、复现与本地演示](../docs/contributions/member-02/deployment/real-million.md)

[A 组云部署与联调记录](../docs/contributions/member-02/deployment/README.md) · [开发环境变量示例](development-a.env.example)

成员 2 · §5.6 功能实现 · 2026-11-26

从冻结 JSONL 和人工 CSV 导入论文、专利、项目和获奖记录。SQLite 保存批次检查点、来源证据、治理问题及规范成果快照。命令行可创建、执行、停止、恢复采集任务，查询质量报告及预览当前快照。

## 运行

在仓库根目录用 PowerShell 执行。依赖 Python 标准库，本机验证版本为 Python 3.14.5 / SQLite 3.50.4。

```powershell
$db = Join-Path $env:TEMP ("soff-etl-" + [guid]::NewGuid().ToString("N") + ".sqlite3")
$base = python -B -m etl --db $db create etl/fixtures/manifest.json --batch-size 3 | ConvertFrom-Json
python -B -m etl --db $db run $base.id --stop-after-batches 1
python -B -m etl --db $db resume $base.id
python -B -m etl --db $db report $base.id
python -B -m etl --db $db preview demo --simulated

$update = python -B -m etl --db $db create etl/fixtures/manifest-update.json | ConvertFrom-Json
python -B -m etl --db $db run $update.id
$replay = python -B -m etl --db $db create etl/fixtures/manifest-update.json --key replay-demo | ConvertFrom-Json
python -B -m etl --db $db run $replay.id
```

- 首次运行在第 3 条输入后安全停止，快照仍为空。恢复后提交 8 条输入，合并同 DOI 的两条论文观测，隔离 1 条缺标题记录，生成 6 条模拟成果。
- 增量更新包含新增、修改和显式撤回各 1 条。重放返回相同快照且新增为 0。省略的来源或行保留原观测，撤回由输入显式声明。
- `stop` 可在另一个进程请求安全停止。暂时读取失败后，`run` 在 `retry_at` 到期后重新领取。到期前返回当前状态。终态 `FAILED` 需修正输入后用新幂等键创建任务。
- `approve-title SCOPE WORK_ID TITLE OPERATOR REASON` 登记人工批准标题与审计信息，下一版快照在许可有效时采用该标题。来源更新若与人工值冲突，保留来源证据并记录治理问题。

## 公开来源样本接入

```powershell
$sample = Join-Path $env:TEMP ("soff-openalex-" + [guid]::NewGuid().ToString("N"))
$capture = python -B -m etl.openalex $sample --limit 3 --approve-display | ConvertFrom-Json
$sourceDb = Join-Path $sample "openalex.sqlite3"
$real = python -B -m etl --db $sourceDb create $capture.manifest | ConvertFrom-Json
python -B -m etl --db $sourceDb run $real.id
python -B -m etl --db $sourceDb preview openalex-sample
```

命令使用一次无密钥的 `/works` 查询，最多 100 条，冻结成果 ID、标题、DOI 和发表年份。原始查询参数、获取时间、许可链接和 JSONL 的 SHA-256 随清单保存。显式使用 `--approve-display` 后，这批字段可在本地快照预览。2026-12-07 实际导入 3 条论文元数据，真实计数为 3，模拟计数为 0。[OpenAlex API 文档](https://help.openalex.org/api/) · [OpenAlex 元数据许可](https://help.openalex.org/data/how-its-built/#share)

```powershell
$sample = Join-Path $env:TEMP ("soff-nsf-" + [guid]::NewGuid().ToString("N"))
$capture = python -B -m etl.nsf $sample --limit 3 --approve-display | ConvertFrom-Json
$sourceDb = Join-Path $sample "nsf.sqlite3"
$real = python -B -m etl --db $sourceDb create $capture.manifest | ConvertFrom-Json
python -B -m etl --db $sourceDb run $real.id
python -B -m etl --db $sourceDb preview nsf-sample
```

NSF Award Search 一次最多请求 25 条。响应含联系人信息，冻结时只取项目编号、标题和授予日期，以 `NSF` 作为资助方。授予日期转换成 ISO 日期并映射到现有快照的日期字段。2026-12-07 实际导入 3 条资助项目，真实计数为 3，模拟计数为 0。[NSF Awards API](https://resources.research.gov/common/webapi/awardapisearch-v1.htm) · [NSF 数据版权说明](https://www.nsf.gov/funding/award-search#additional-information)

429 时退出并报告可用的等待时间。HTML 或结构异常返回错误。2026-12-07 DBLP 原搜索端点返回 HTTP 202 和 HTML，随后官方 SPARQL 接口完成验收样本采集。[DBLP SPARQL 说明](https://blog.dblp.org/2024/09/09/introducing-our-public-sparql-query-service/)

### 四类成果统一验收集

```powershell
$sample = Join-Path $env:TEMP ("soff-acceptance-" + [guid]::NewGuid().ToString("N"))
$capture = python -B -m etl.acceptance $sample --approve-display | ConvertFrom-Json
$sourceDb = Join-Path $sample "acceptance.sqlite3"
$real = python -B -m etl --db $sourceDb create $capture.manifest --batch-size 50 | ConvertFrom-Json
python -B -m etl --db $sourceDb run $real.id
python -B -m etl --db $sourceDb projection real-acceptance --version 1 --limit 5
```

2026-12-07 成功从五个官方来源冻结并入库 219 条真实成果。模拟计数为 0，失败 0 条。运行时保存每个来源的请求定位、获取时间、条款链接、字段清单和文件 SHA-256。冻结后的 `manifest.json` 和各来源目录可一起离线导入。用同一份数据在服务默认的 `demo` 范围离线重跑后，HTTP 统计返回 219 条真实成果，专利检索返回 8 条，模拟统计为 0。重新采集公开接口可能收到更新后的记录。

| 来源 | 成果 | 记录 | 冻结字段与使用口径 |
| --- | --- | ---: | --- |
| OpenAlex | 论文 | 100 | 成果 ID、标题、DOI、年份。CC0 元数据。[许可说明](https://help.openalex.org/data/how-its-built/#share) |
| DBLP | 论文 | 50 | PVLDB 2024 论文 ID、标题、DOI、年份。CC0 元数据。[许可说明](https://dblp.org/faq/Under%2Bwhat%2Blicense%2Bis%2Bthe%2Bdata%2Bfrom%2Bdblp%2Breleased.html) |
| NSF Award Search | 项目 | 25 | 资助方、项目号、标题、授予日期。官方项目数据的公有领域声明。[版权说明](https://www.nsf.gov/funding/award-search#additional-information) |
| EPO European Publication Server | 专利 | 8 | 公开号、专利局、英文标题、公开日期。保留官方出处，限本课程元数据样本。[REST 接口与限额](https://www.epo.org/en/searching-for-patents/data/web-services/publication-server) · [条款第 6 节](https://www.epo.org/en/terms-of-use/terms-and-conditions-use-website-european-patent-office) |
| Nobel Prize API | 获奖 | 36 | 奖项、类别、年份和生成的稳定编号。上游有 1 条日期与奖项年份不同，统一保留年精度。API 数据按 CC0 和服务条款使用。[API 条款](https://www.nobelprize.org/about/terms-of-use-for-api-nobelprize-org-and-data-nobelprize-org/) |

验收集冻结的是最小字段，响应中的奖项得主、联系人、专利全文和附件均未写入文件。清单保留来源，输出日期和空值经过规范化。`--approve-display` 用于这组课程验收字段的本地展示。该次清单 SHA-256 为 `245d5fb961842800c63b7907f2b9f1d51cf101d854df0209674793fd50f2b1f7`。

## 输入约定与内部交接

- [基准清单](fixtures/manifest.json)和[增量清单](fixtures/manifest-update.json)展示 `scope`、单调递增的 `version`、来源标识、成果类型、格式、文件 SHA-256、许可引用、公开审批及字段白名单。清单和规则版本共同锁定任务输入。修改规则或输入时使用新的数据版本。
- 数据文件使用 UTF-8，位于清单目录下。每条记录有稳定的 `id`，撤回行含 `deleted: true`。JSONL 的作者可携带来源 ID、ORCID 和机构列表。CSV 保留带引号换行的逻辑行。夹具中的域名和标识均供模拟。
- [本地迁移](001_local_etl.sql)使用 `etl_` 前缀。批次与检查点原子写入，最终事务更新来源观测、生成本地快照和出站事件，再切换该范围的发布指针。只给当前许可允许的字段生成展示投影。快照预览按真实与模拟范围分开。
- [PublishedCatalog](catalog.py) 面向进程内调用方提供当前快照 ID、版本和指定范围的获准成果。服务通过同一条 SQLite 查询读取发布指针及成果，缺少 ETL 数据库结构时返回 HTTP 503。初始化后尚无快照时返回空结果。[后端启动说明](../service/README.md)
- 机构别名在字符归一化后若指向不同 ROR，报告记录 `INSTITUTION_ALIAS_CONFLICT` 和来源行，最多列出 100 条受影响记录。存在直接 ROR 时保留直接标识，否则维持独立的来源身份。管理员核对后修订清单，以新的数据版本应用 `a-etl-2`。已按 `a-etl-1` 创建的冻结任务仍可按原规则恢复和重放。
- [成员 2 接口 SPEC](../docs/contributions/member-02/component-design/SPEC-M2-ETL-HANDOFF-001.md) 给出管理页面、索引读取、真实验证集和暂停恢复的交接范围。

### 成员 3 索引读取

对已运行本页基准、增量命令生成的 `$db`，可查看版本 2 的事件和当前可展示文档。

```powershell
$page = python -B -m etl --db $db changes demo --after-version 1 --limit 2 | ConvertFrom-Json
python -B -m etl --db $db changes demo --version $page.version --after-work-id $page.next_after_work_id --limit 2
python -B -m etl --db $db projection demo --version 2 --limit 5
$upsert = $page.events | Where-Object action -eq 'UPSERT' | Select-Object -First 1
if ($upsert) { python -B -m etl --db $db projection demo --version 2 --work-id $upsert.work_id }
```

也可直接调用只读 [IndexFeed](index_feed.py)。每个版本带 `snapshot_id`、`previous_version`、`events` 和 `next_after_work_id`。按版本和成果 ID 续页，`next_after_work_id` 为空表示该版本读完。`UPSERT` 的 `projection_hash` 用于校验按 ID 取回的当前版本文档。`RETRACT` 按 `work_id` 移除。失败重试使用同一 `event_id`，空事件页也可确认版本。保存索引消费端检查点前，需收到索引写入回执。

当前版本发生切换时，旧版详情读取会失败。可从最新版本的 `projection` 分页重建并核验完整 ID 集合，确认后再切换索引。历史事件只提供引用和摘要，获准文档只能从当前版本读取。[成员 3 端口语义](../docs/contributions/member-03/component-design/03-api-and-async.md#3-内部异步协议)

### 成员 4 采集管理

[采集管理接口](../service/README.md#采集管理联调)复用后端管理员会话和 ETL 的任务状态、检查点、质量报告。浏览器侧使用登记的清单标识创建任务，启动后轮询任务详情，并提供停止和恢复操作。

## 验证

```powershell
python -B -m unittest discover -s etl/tests -v
python -B -m unittest discover -s service/tests -v
python -B -m etl.tests.benchmark --rows 10000
python -B -m etl.tests.benchmark --rows 100000
python -B -m etl.tests.benchmark --rows 1000000
python -B -m etl.tests.benchmark --rows 1000000 --stop-after-batches 500
```

23 项 ETL 测试和 8 项后端测试通过。HTTP 测试覆盖采集管理权限、创建、分页、启动、同范围互斥、停止、恢复和报告，以及导入后检索、年份筛选、统计、撤回和增量重放。索引读取测试覆盖分页、重复投递、已发布集合对账和旧版本文档读取限制。

容量命令使用单来源、带唯一 DOI 的合成论文。既有单次测量中，1 万条约 2.8 秒，10 万条约 44.1 秒。2026-12-07 在 Windows、Intel Core Ultra 9 185H（22 个逻辑处理器，运行时报告可用内存约 31.6 GiB）上，使用 Python 3.14.5 和 SQLite 3.50.4 测得 100 万条模拟成果入库成功。真实公开成果为 0 条。1000 个批次的创建任务、入库及快照发布合计 497.577 秒，约 2010 条/秒，SQLite 主库文件为 3,361,112,064 字节（约 3.13 GiB）。该次运行基于 `a@50a678b` 加本轮新规则实现，在补入旧任务兼容逻辑前启动。计时从已生成的输入文件开始，覆盖本地 ETL，检索和统计性能另行测量。

同一台机器的独立恢复试验在第 500 个批次提交后停止，检查点为 500,000。关闭 SQLite 连接后重新打开，确认停点一致且当时没有发布快照。恢复后累计 1000 批，恰好发布 1,000,000 条模拟成果，真实公开成果为 0。第一阶段 36.608 秒，恢复和发布 347.538 秒，活动时间合计 384.146 秒，SQLite 主库文件为 3,361,112,064 字节。

`SUCCEEDED` 表示本地快照可读。页面和 Elasticsearch 服务使用上面的接口联调，百万级检索与统计纳入共享验收。[设计与验收场景](../docs/contributions/member-02/component-design/03-validation-and-handoff.md)
