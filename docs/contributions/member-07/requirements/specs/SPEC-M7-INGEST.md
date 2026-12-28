# SPEC M7 INGEST 采集任务与增量更新规范

编号SPEC-M7-INGEST，版本0.1。关联M7-INGEST-01、M7-TASK-01、M7-UPDATE-01、M7-QUALITY-01。状态：待共同评审；状态名和操作输入为逻辑候选，不冻结公共API。

## 1 目标与操作

通过批准的API、官方数据文件或明确标记的模拟文件读取四类成果，完成可追溯的处理与发布。管理员操作包括create、query、stop、retry；执行工作器使用受控来源凭据。来源不是公网任意URL，须选择注册表允许的源，防止SSRF、内网地址和任意文件读取。

创建输入含source、type、过滤条件、文件版本或查询范围、规则版本、request_key；认证主体由服务端会话取得，不信任客户端admin字段。输出task_id、attempt、状态、计数、错误摘要、数据版本及时间。停止/重试附expected_version，重复请求幂等；同一键不同参数冲突。幂等保存期交1/6/8确认。

## 2 来源闸门

首次运行和发布前核验获取、存储、展示、导出许可及适用字段；未获获取权限不能开始网络采集，未获展示权限只能在允许范围内受限处理。实际使用不能超过来源授权。EPO原包不能因清洗或A/B比较而公开共享。

URL重定向仍须允许域名、HTTPS和网络边界检查。HTML挑战页不是API JSON；HTTP200且无业务字段不能算成功。证书验证失败须停止检查环境，禁止关闭TLS。禁止轮换账号、IP或解验证码规避拒绝。User-Agent按来源要求标明项目、版本和真实联系信息，未确定邮箱前不虚构。

## 3 状态与事件

[状态转移表](../diagrams/collection-transitions.json)是本包枚举依据，源稿与预览由它生成。最小六态对应课程：待执行PENDING、运行中RUNNING、成功SUCCEEDED、失败FAILED、重试RETRY_WAIT、已停止STOPPED；增加STOPPING表示安全停止中的内部状态，公共展示是否单列待批准。

RUNNING覆盖获取、处理、入库及等待索引确认等阶段，通过stage区分，不将每个步骤冒充新的业务状态。正常结束需待发布版本核对并发布成功，才进入SUCCEEDED。失败后管理员显式retry，在条件修复及权限有效时增加attempt并回PENDING，旧尝试日志不可改写。停止终态不自动恢复；需要重新运行时创建新任务并引用前任务。

## 4 重试及停止

超时、临时网络故障、可重试5xx及429进入RETRY_WAIT。优先解析Retry-After秒值或HTTP日期；不得早于该时点发送请求。没有合法Retry-After时建议指数退避1/2/4/8秒并加抖动，最多四次自动重试，第五次失败转FAILED；预算耗尽或更长限流等待需人工安排，不紧密轮询。具体配置须遵守来源更严格限制。

401、403、412明确防护/拒绝、验证码、许可拒绝或不可恢复格式错误立即FAILED并请求人工处理，不自动重试。RETRY_WAIT仍响应stop；RUNNING收到stop进入STOPPING，在批次安全边界释放连接、撤销未提交写入、保留检查点与账目，然后STOPPED。停止不能承诺中断所有正在执行的远程请求，但不得新发请求、不得提交新的发布版本。

成功和停止后的迟到响应丢弃；并发完成与停止由版本/原子比较决定一个赢家。完成已成功则stop返回已成功，不改成已停止；stop先获准则完成不能发布。任务租约、停机恢复及并发机制由实现选型设计，但必须验证同一来源范围不会重复发布。

## 5 增量更新与发布

将稳定来源键和内容哈希作为幂等判断：已有同键同哈希unchanged，同键新哈希update，新键new。哈希应依据获准的规范化内容计算，不把请求时间或日志ID计入内容。每条变化仍经清洗、去重及权限闸门。

若来源支持可靠更新时间，读取上次成功水位至本次固定上界，并保留评审确定的重叠窗口以容忍迟到数据；若没有可靠时间，比较批准的版本文件或受控全量导入，不能伪称精确增量。分页游标只是检查点，不是成功发布水位。

处理在候选版本中进行。批次检查点可在候选版本持久化，不能让失败或停止的部分版本自动成为正式公开版本。完成入库、去重计数、许可过滤、索引确认及版本对账后原子切换active data_version，再推进水位。索引未确认保持RUNNING的等待发布阶段，超时可FAILED；水位不提前推进。

发布对账、快照写入与 outbox 写入必须按 work_id 分块流式读写，峰值内存不随成果总数增长（7.5 GB 内存、无 swap 的单机也须能发布百万级版本）；流式实现不得改变 snapshot_hash 的取值，须与对完整列表一次性计算摘要的结果逐字节一致。

权限撤销、删除和隐藏优先于任何旧索引：立刻在权威公开响应层阻止返回，并安排索引/统计同步，不能等待新版本构建再阻止泄露。来源一页缺失不当作删除；仅来源明确撤回标记或完整快照核对规则才能发起删除。

### 5.1 管线中的成功水位（2026-12-28 补充，B 组实现口径）

- **存储**：本地候选库 `watermark` 表按来源记录 `source`、`watermark`、`task_id`、`version_id`、`updated_at`。
- **上界**：文件来源没有可靠更新时间，清单是受控的冻结输入，故以清单各来源声明的 `acquired_at` 作为"本次固定上界 U"；水位表示已成功发布的来源上界，不冒充精确增量时间。
- **推进时机**：只在 `_publish` 发布事务内、候选快照与权威成果对账通过并切换 `active` 版本、写入 outbox 之后推进，与版本切换同一事务提交；失败或回滚时水位不变。批次提交、检查点保存、停止、退避等待、发布对账失败均不推进水位（AC07-22）。
- **单调性**：新上界早于已记录水位时不回退；相同上界时刷新 `task_id`/`version_id`。各来源独立推进。
- **读取**：`Scheduler.watermarks()` 返回 `{source: {watermark, task_id, version_id, updated_at}}`；`etl_b report` 输出 `watermarks`。
- **抓取侧接入**：2026-12-28 起 Crossref / OpenAlex 抓取器支持按水位做增量过滤，见 §5.2（成员 7 决定实现口径；重叠天数等参数可由运维调整，公共契约如需变更仍待成员 1/6 确认）。

### 5.2 水位驱动的增量抓取（2026-12-28 补充，B 组实现口径）

- **窗口**：`[W − overlap, U]`。`W` 为上一成功水位（ETL `watermark` 表中该来源的值，或显式 `--since`）；`U` 为本次固定上界（默认启动时刻，可用 `--until` 固定，UTC 秒级 `YYYY-MM-DDTHH:MM:SSZ`）；`overlap` 为重叠天数，默认 7 天（`--overlap-days`，可为 0）。要求 `U > W`。
- **日期粒度**：过滤条件用 UTC 日期 `YYYY-MM-DD`（`since = (W − overlap).date`，`until = U.date`），日期粒度带来的边界重复由入库幂等（同一 `(source, source_record_id)` 更新为 updated，不产生重复成果）和重叠窗口吸收；抓取器不做删除检测，增量不替代定期全量对账。
- **来源字段**：
  - Crossref：`type:journal-article,from-deposit-date:<since>,until-deposit-date:<until>`（2026-12-28 实测：`from-deposited-date` 不是有效过滤字段，正确字段为 `from-deposit-date`/`until-deposit-date`；`deposit-date` 为最近一次存入/更新日期，覆盖新增与更新；8 天窗口 `type:journal-article` 约 61 万条，7 天重叠约 53 万条，仍在 100 万条预算内）。
  - OpenAlex：**不做增量**。2026-12-28 实测免费层对 `from_updated_date`/`from_created_date` 过滤返回 403 `Plan upgrade required`（daily sync 属 Member+/Partner 计划）；按 §5 "没有可靠时间不能伪称精确增量"，OpenAlex 仍为全量快照导入。
- **水位读取**：抓取器 `--db <ETL sqlite 路径> [--source <来源 id>]` 以只读方式读取 `watermark` 表；或 `--since <UTC 时间>` 显式给 `W`。两者都未提供、或库中无该来源水位 → `INCREMENTAL_WATERMARK_MISSING`（先做一次全量抓取并成功发布）。`--incremental` 可显式开启增量模式，`--since`/`--db` 任一提供也视为增量模式；与 `--balanced` 互斥。
- **续抓**：窗口在首次启动时确定并写入 `fetch_state.json` 的 `window` 字段；重跑同一命令复用该窗口（`U` 与清单 `acquired_at` 不变），不重新计算；`--since`/`--until` 与进度文件中的窗口不一致 → `FETCH_STATE_MISMATCH`。
- **清单**：增量清单的 `sources[0].acquired_at = U`（发布成功后成为新水位），`sources[0].incremental = {mode: "incremental", watermark, since, until, until_at, overlap_days}`；`approved` 仍默认 `false`。
- **错误码**：`INCREMENTAL_WINDOW_INVALID`（时间格式非法、`overlap-days` 非法、`U ≤ W`）、`INCREMENTAL_WATERMARK_MISSING`（无水位可读）、`FETCH_STATE_MISMATCH`（续抓窗口不一致）。
- **共用实现**：`etl_b/incremental.py`（时间解析、水位只读、窗口计算与续抓复用）；Crossref 的过滤参数与指纹由 `fetch_crossref.py` 生成（`incremental_params`）。
- **实测（2026-12-28）**：Crossref `--incremental --since 2026-12-20T00:00:00Z --until 2026-12-28T00:00:00Z --count 1000` 成功返回 1000 行（`deposit-date` 窗口含 1998 年旧论文的重新存入，符合"覆盖更新"语义）；清单 `acquired_at=2026-12-28T00:00:00Z`、`sources[0].incremental` 与 `fetch_state.json` 的 `window` 正确，文件中无邮箱。

## 6 计数和故障账目

运行计数至少包含read_rows、valid_rows、quarantine_rows、filtered_rows、new_rows、updated_rows、unchanged_rows、duplicate_rows以及发布版本canonical_count。每个输入行只属于一个处置类别。

提案账目：read_rows=valid_rows+quarantine_rows+filtered_rows；valid_rows=new_rows+updated_rows+unchanged_rows+duplicate_rows。此处四项按来源行分类，不等于成果总数；new_rows可能多源指向同一新成果，因此发布canonical_count另按唯一成果ID核对。精确分类顺序在验收夹具确认，不混用网络请求次数和输入行数。

来源总量未知时进度显示已处理数量和“总量未知”，不捏造百分比。空查询可以成功零新增，但应保留合法查询及零结果证据；依赖失败不是空查询成功。重复输入、失败、停止和隔离不膨胀规模计数；真实/模拟、四类分布及许可状态分别报告。

## 7 验收与依赖

AC07-17至24覆盖状态、限流、停止、受控重试、水位、幂等及版本发布。需成员8共同确认入库到索引的确认接口、公开权限闸门及并发错误语义，成员9确认页面状态展示，成员10执行故障注入。当前没有生产任务运行或百万级（1,000,000 条）数据导入证据；规模口径按用户 2026-12-24 要求改为百万级，以成员 1/6 最终确认为准。
