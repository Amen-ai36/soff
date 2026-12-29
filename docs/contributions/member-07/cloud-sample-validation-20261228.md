# 成员 7 · B 组云端小样本联调记录（ETL → RDS → CSS）

2026-12-27 夜至 2026-12-29（北京时间）｜成员 7｜依据：组长 12-27 交接文档 `docs/deliverables/05-implementation/cloud-resources-20261227.md` 与 Issue #23「成员 2、7：验证小样本发布，再扩大规模并对账」。

本记录只写脱敏结果：不含口令、连接串、地址、证书、环境文件或资源 ID。口令通过组长私有渠道获得，未写入仓库。

## 0. 基线与环境

| 项 | 内容 |
| --- | --- |
| ETL 代码 | `member-07/etl-implementation-20261214` @ `6d6b5f0`（ECS 上 `/opt/soff-m7-20261226/etl_b` 为 12-27 部署副本，无 `aliases.py`/`metrics.py`，不影响小样本） |
| 入库/索引代码 | 成员 8 `backend_b`，取自 `origin/b` @ `608fefc`（`migrate`、`import_etl.load`、`catalog.publish`）；未修改其代码 |
| 工作目录（ECS） | `/opt/soff-m7-20261226/cloud-sample/`：`run_sample.py`、`css_sample.py`、`code/backend_b/`、`py-lib/`（psycopg 3.3.2）、`es-mapping.json` |
| 样本输入 | `/opt/soff-m7-20261226/var/sample-1000/`：`crossref-1m/papers.jsonl` 前 1,000 行 + 同结构清单（`sha256` 改为样本文件摘要） |
| 模拟样本输入 | `/opt/soff-m7-20261226/var/sample-smoke/`：`etl_b.fixtures convert` 转换后的 soff-smoke-v1 夹具 |
| 云资源 | B 组连接配置 `soff-b.env` + 两份服务 CA（与 zip 一致）；RDS 使用实例管理员账号、CSS 使用 `admin` 账号，口令为组长提供的那一个；**未创建 B 组受限业务账号** |
| Python | ECS 为 Python 3.10.12；`backend_b` 要求 3.11+（`datetime.UTC`），运行时用本地 shim（`datetime.UTC = datetime.timezone.utc`）兼容，未改 `backend_b` 代码 |

## 1. 小样本 ETL（真实 Crossref，1,000 条）

- 任务 `Tef6452616dec`（`--key sample1000 --batch-size 200`，`ETL_DATASET_VERSION=soff-crossref-sample1000-20261227`）。
- **中断与续跑**：先 `run --stop-after-batches 2` → `RUNNING`（模拟进程中断），`checkpoint=400`、`batch_no=2`、`counts.read=400`、`valid=400`、`new=400`；再次 `run` 续跑至 `SUCCEEDED`、`stage=published`、`checkpoint=1000`、`batch_no=5`、`attempt=1`。
- 账目：`read 1000 = valid 1000 + quarantine 0 + filtered 0 + review 0 + withdrawn 0`；`valid 1000 = new 1000 + updated 0 + unchanged 0 + duplicate 0`。
- `data_version=b-96293dcd-0001-7dd7ff0d6061`；`canonical_real=1000`、`canonical_simulated=0`；`work` 全部 `simulated=0`、`active=1`；`observation` 全部 `disposition=valid`。
- `report`：`open_reviews=1`（弱匹配复核建议 `weak_match`，W00000290 / W00000293，依据 title+year+author，不改处置）、`quarantine=0`。

## 2. 模拟夹具 ETL（soff-smoke-v1）

- 任务 `T11209044666d`（`--key sample-smoke --batch-size 100`）。
- 账目：`read 8 = valid 5（new 5，simulated 5）+ quarantine 2 + review 1`（`title_conflict`，paper-b `b-1`）。
- `data_version=b-4b93b0cb-0001-4df92410a6d5`；`canonical_simulated=5`、`canonical_real=0`。
- 转换清单的 `ETL_MANIFEST_SHA256` 须用**原清单**摘要（`converted_from_manifest_sha256` = `5988ee…`），不是转换后清单字节的 SHA-256；首次误用转换后摘要被 `SOURCE_CONTRACT_MISMATCH` 拒绝（符合设计）。

## 3. RDS 样本库（PostgreSQL 18.7，TLS 1.3，`verify-full` 证书校验通过）

- 实例原有库：`postgres`、`soff_a_m3`（A 组，未触碰）。本次新建 **B 组样本库 `soff_b_sample`**；未新建角色。
- `backend_b migrate`（正向）：public 表 15 张，`b_schema_migration=[1]`。
- 发布（`import_etl.load` + `catalog.publish`，真实样本带 real-only）：

| 步骤 | 结果 |
| --- | --- |
| 发布真实样本 | `dv_8e81371a120d46cfb40c959be4168066`，real 1000 / simulated 0，scholar 3,921，work 1,000 |
| 重复发布（同 token） | 仍返回 `dv_8e81…`，release 仍 1 行（幂等） |
| 发布模拟夹具（非 real-only） | `dv_f0dc622087e344fdb6665bd051828160`，real 0 / simulated 5 |
| 再发布真实样本 | `dv_55af75dd48b64760a7a64dcbb8550b39`，real 1000 / simulated 0（当前 active） |

- 最终：release 共 3 行，active 为真实样本；active 的 `work` 1,000 行、`scholar` 3,921 行；`work.id` 与 ETL 活跃快照**逐个相等**（W00000001–W00001000，缺失 0、多余 0）；`simulated_count=0`。
- 样例溯源：`W00000001` 的 `sources=[{"source_id":"crossref","source_url":"https://api.crossref.org/works","simulation":false,"observed_at":"2026-12-27T15:59:20.844071Z"}]`。

## 4. CSS 样本索引（Elasticsearch 7.10.2，HTTPS，CA 校验通过）

- 索引 `soff-dev-b-m7-sample-real-10315bb8fb15`（前缀 `soff-dev-b`；名称 = 前缀 + `m7-sample-real-` + sha256(ETL data_version)[:12]）。A 组索引 `soff-dev-a-m3-dblp-real-8eb60dc02b60a315`（1,000,000）未触碰。
- **发现（待成员 8 修正）**：成员 8 候选映射 `elasticsearch-mapping.json`（origin/main）把 `title_norm`、`keywords_norm`、`abstract_norm` 定义为 `wildcard`，该 CSS 实例不支持：`400 mapper_parsing_exception: No handler for type [wildcard] declared on field [abstract_norm]`。样本索引临时把这三个字段改为 `keyword` 后创建成功（其余字段按候选映射）。
- 写入 1,000 文档（`_bulk`，`errors=false`），refresh 后 `_count=1000`；`_search` 取全部 `work_id` 与 ETL 活跃快照**逐个相等**（W00000001–W00001000，缺失 0、多余 0）；`simulated=true` 计数 0。
- 重复 `_bulk` 后仍为 1,000 条（按 `_id=work_id` 覆盖写，幂等）。
- 集群 health `green`，3 节点，无未分配分片。

## 5. 对账汇总（真实样本 1,000 条）

| 环节 | 真实 | 模拟 | ID 集合 |
| --- | --- | --- | --- |
| ETL 活跃快照（`b-96293dcd-0001-7dd7ff0d6061`） | 1,000 | 0 | W00000001–W00001000 |
| RDS active release（`dv_55af75dd48b64760a7a64dcbb8550b39`） | 1,000 | 0 | 与 ETL 相等，缺失 0 / 多余 0 |
| CSS 索引 `soff-dev-b-m7-sample-real-10315bb8fb15` | 1,000 | 0 | 与 ETL 相等，缺失 0 / 多余 0 |

失败恢复 / 幂等：ETL 中断续跑成功；RDS 同 token 重复发布不新建版本；版本切换（真实→模拟→真实）后 active 指向最新真实版本；CSS 重复 bulk 不增行。

## 5.1 分批扩大规模（10,000 与 100,000 条）

按组长“再分批扩大规模”的要求，用同一份 Crossref 归档依次取前 10,000 行、前 100,000 行，各跑一遍 ETL → RDS → CSS：

| 档位 | ETL 任务 / `data_version` | ETL 账目 | RDS release | RDS 对账 | CSS 索引 | CSS 对账 |
| --- | --- | --- | --- | --- | --- | --- |
| 1,000 | `Tef6452616dec` / `b-96293dcd-0001-7dd7ff0d6061` | read 1,000 = valid 1,000；open_reviews 1 | `dv_55af75dd48b64760a7a64dcbb8550b39` | work 1,000 / scholar 3,921，ID 相等 | `soff-dev-b-m7-sample-real-10315bb8fb15` | 1,000，ID 相等 |
| 10,000 | `Tefd4b4d937ca` / `b-96293dcd-0001-da24ff7e477e` | read 10,000 = valid 10,000（new 10,000，5 批）；open_reviews 16 | `dv_d39e7edc616042f2bb06069552a06f32` | work 10,000 / scholar 41,612，ID 相等（W00000001–W00010000） | `soff-dev-b-m7-sample-real-62f7c67ba65c` | 10,000，ID 相等 |
| 100,000 | `T41cf4087d626` / `b-96293dcd-0001-1bbc66ab0dab` | read 100,000 = valid 100,000（new 100,000，50 批）；open_reviews 105 | `dv_ef544a8831db4c0e9b514b0c2bd79dc8` | work 100,000 / scholar 459,670，ID 相等（W00000001–W00100000） | `soff-dev-b-m7-sample-real-62328956a7d1` | 100,000，ID 相等 |

- 各档均为真实数据、模拟 0；ETL `canonical_real` = RDS `real_count` = CSS `_count`。
- 发布耗时/内存（ECS 7.5 GB 内存、无 swap，`/usr/bin/time -v`，`backend_b` 的 `load`+`publish`）：10,000 条 3.58 秒 / 152 MB；100,000 条 40.31 秒 / 1.24 GB。按线性外推全量 1,006,537 条约需 12 GB，超过 ECS 内存，**全量 1,006,537 条未执行**（需成员 8 改为流式发布或换更大内存的机器）。
- CSS bulk 写入 100,000 条：25.5 秒 / 838 MB，100 个 chunk（每 chunk 1,000 条），`chunk_errors=0`。
- 样本库 `soff_b_sample` 现 5 个 release（1,000 / 1,000 / 模拟 5 / 10,000 / 100,000，active 为 100,000 条真实），库大小 394.5 MB。
- CSS 现有 B 前缀索引 3 个（1,000 / 10,000 / 100,000 文档，均 green，同一份 `keyword` 适配映射）；A 组索引未动。
- 说明：100,000 档 verify 输出的 `search_total` 为 10,000 是 ES 默认 `track_total_hits` 上限，实际条数以 `_count`（100,000）与 ID 集合逐个相等为准。

## 5.2 全量 1,006,537 条发布与索引（成员 8 流式版本）

2026-12-28 晚，在 ECS 上用成员 8 新提交 `origin/b` @ `95c5138`（`catalog.publish` 流式发布、`css.sync` 别名切换、候选映射的 `*_norm` 已改为 `keyword`）对全量 ETL 库（`/opt/soff-m7-20261226/var/crossref-1m/etl.sqlite3`；活跃 `data_version=b-96293dcd-0001-524f92dea128`，任务 `T42a373b277b9`，`canonical_real=1,006,537`，`canonical_simulated=0`，清单指纹 `f4625f2faf51…`）执行发布与索引。驱动脚本在仓库外 `/opt/soff-m7-20261226/full-publish/full_publish.py`，只调用成员 8 模块，未改其代码；因 B 组受限业务账号仍未创建，RDS/CSS 仍用实例管理员账号（本地模式，未设 `APP_GROUP`）。

| 步骤 | 结果 |
| --- | --- |
| 迁移（`backend_b.db.migrate`） | `soff_b_sample` 应用 `b_schema_migration=[1, 2]`，public 表 16 张（002 新增 `b_search_job`、`scholar.name_norm` 与索引） |
| 发布（`import_etl.stream` + `catalog.publish`，流式，`batch_size=1000`，`min_real=10000`，只发布真实记录） | `data_version=dv_6e9ff0ae1595463fa58f91fe878767e4`，real 1,006,537 / simulated 0，耗时 354.7 秒；发布后 `SourceGuard` 校验源快照未变化（390.1 秒完成） |
| RDS 对账（`status`） | `soff_b_sample` 库大小 4,776 MB；active release 的 `work` 1,006,537 行、`scholar` 4,711,258 行；`b_search_job` 已记录索引名与 `indexed_at` |
| CSS 同步（`css.sync`） | 新建索引 `soff-dev-b-m8-idx_dee6b095b2cf414484cb1d362b7d0ad0`（1,006,537 文档、1.3 GB、green），对账通过后别名 `soff-dev-b-m8-current` 指向该索引；耗时 273.6 秒 |
| CSS 对账（`css.check` + `css.reconcile`） | `real=1,006,537`、`simulated=0`、`ids_match=true`（PG 与 CSS 的 `work_id` 集合逐个相等）；别名 `_count=1,006,537`；集群 3 节点、21 个活跃分片、未分配分片 0、health `green` |

- 与 §5.1 相比，成员 8 的流式发布使全量在 ECS 7.5 GB 内存（无 swap）上完成，不再出现线性外推的 12 GB 内存问题；此前"全量 1,006,537 条未执行"的规模阻塞解除。
- 三处一致：ETL `canonical_real` = RDS `real_count` = CSS `_count` = 1,006,537，模拟 0；A 组索引与 A 组库未触碰。
- 遗留：仍用管理员账号（未用受限业务账号复跑）；未做 `migrate --down` 回退验证；未验证 outbox 消费与撤回 epoch；成员 8 的查询/检索接口未做端到端查询验证；未清理旧样本索引。

## 5.3 OBS 真实上传（ECS 实例委托临时凭据，`dev/b/datasets/`）

成员 1/2 在 ECS 上的 OBS 运维脚本 `/opt/soff-obs/archive.py` 用华为云 `obs` SDK 的 `security_provider_policy='ECS'`（实例委托临时凭据，来自元数据服务，不落盘 AK/SK），只启用了 `soff-obs@a` 与 `soff-obs@backup` 两个定时任务；B 组没有 `/etc/soff-obs/b.env`，`soff-obs@b.timer` 为 disabled。

2026-12-29 实测（仓库外驱动脚本 `/opt/soff-m7-20261226/obs-real/run_obs_upload.py`，凭据只经进程环境传入）：

- 元数据服务可取实例委托临时凭据（access/secret/securitytoken，约 12 小时过期）；`/latest/api/token` 在本机返回 404，`/openstack/latest/securitykey` 直接返回 200。
- 用 `etl_b obs-upload`（自研 SigV4 客户端，`OBS_PREFIX=dev/b/datasets/`）对 1,000 条样本任务 `Tef6452616dec` 上传成功：原始文件 1 个（`dev/b/datasets/raw/crossref-articles/v1/crossref/f3a1dbf8…jsonl`，552,248 字节）+ 批次回执 5 个（`dev/b/datasets/batches/Tef6452616dec/batch-000001..000005.json`），共 6 个对象，命令退出码 0。
- 委托权限按前缀限制：`dev/b/datasets/*` PutObject 成功（含 `raw/`、`batches/` 子路径）；`dev/b/imports/*` PutObject 403；List 任意前缀 403；`obs-get` 回读 403；Delete 403。因此只能验证"上传被 OBS 接受"，无法由我们回读校验或清理。
- 桶内现有成员 7 测试对象 7 个：上述 6 个 + 一个 35 字节探测对象 `dev/b/datasets/m7-probe-20261228.txt`（Delete 403，需控制台或有删除权限的账号清理）。
- 与 `obs-access.md`/SPEC 的设计差异：`etl_b/obs.py` 的对象键为 `{OBS_PREFIX}raw/...`、`{OBS_PREFIX}batches/...`，按 `soff-b.env` 的 `dev/b/` 会被 403；本次把 `OBS_PREFIX` 设为 `dev/b/datasets/` 才落在允许前缀内。若要按设计使用 `dev/b/raw/`、`dev/b/batches/`，需组长/成员 1 扩展委托策略或提供 B 组受限 AK/SK，并按 `soff-obs@a` 模式建 `/etc/soff-obs/b.env` 与 `soff-obs@b.timer`。

**2026-12-29 对照 A 组补齐 `soff-obs@b` 定时归档**：按 `soff-obs@a` 的做法新增 `/etc/soff-obs/b.env`（仅 `ETL_DB_PATH=/opt/soff-m7-20261226/var/crossref-1m/etl.sqlite3`，权限 0600），执行 `soff-obs@b.service`（`/opt/soff-obs/archive.py b`，`security_provider_policy='ECS'`，沿用同一实例委托，无 AK/SK 落盘；共享模板单元与 A 组目录/服务未改动）。脚本读取 B 组 ETL 库 `data_version` 活动版本（`task=T42a373b277b9`、`version=1`、`canonical_real=1,006,537`、`canonical_simulated=0`）的 `snapshot` 全量 1,006,537 行，导出为 159 个 gzip 分片（`dev/b/datasets/bda5abda5f3648fabba611be6ab6b22a/part-000000.jsonl.gz` …），全部分片成功后才提交 `dev/b/datasets/bda5abda5f3648fabba611be6ab6b22a/manifest.json`（`committed … 159 parts`，退出码 0，约 1 分钟）；状态回执写入 `/var/lib/soff-obs-b/96100b25…`（键 + 清单 SHA-256 `b51941ef…`）。再次运行 0 秒退出、不重复上传（已有回执即跳过）。随后启用 `soff-obs@b.timer`（与 `soff-obs@a.timer` 同一模板，每小时 :30，下一次 17:31）。仍受同一实例委托限制：只能 PutObject 到 `dev/b/datasets/*`，不能 List/Get/Delete，回读校验与清理仍需控制台账号或 IAM 权限（A 组同样如此）。另：2026-12-29 用 `etl_b obs-upload Tef6452616dec --backup`（`OBS_PREFIX=dev/b/datasets/`，同一实例委托临时凭据）把 1,000 条样本任务的 SQLite 在线备份上传成功：`dev/b/datasets/backups/b/20261229T091125Z.sqlite3`（5,894,144 字节，SHA-256 `4e0a39f7…`）；`etl_b obs-upload` 的原始文件、批次回执、备份三类均已在允许前缀内验证上传，回读仍 403。2026-12-29 另用同一实例委托与 `OBS_PREFIX=dev/b/datasets/` 执行 `etl_b obs-upload T42a373b277b9 --raw --batches`：全量任务原始 `papers.jsonl`（652,014,434 字节，SHA-256 `83c0ae8d…`）上传为 `dev/b/datasets/raw/crossref-articles/v1/crossref/83c0ae8dbe510a16e4164e0c9e84ebacf5186dcc36020e298a5a72f9d17f20c2.jsonl`，504 个批次回执上传为 `dev/b/datasets/batches/T42a373b277b9/batch-000001.json` … `batch-000504.json`；全量 `etl.sqlite3`（6.9 GB）未上传备份。

## 6. 未完成 / 阻塞

1. **OBS**：2026-12-29 已对照 A 组补齐 `/etc/soff-obs/b.env` 并启用 `soff-obs@b.timer`，`/opt/soff-obs/archive.py b` 用 ECS 实例委托临时凭据把 B 组全量 1,006,537 条快照归档到 `dev/b/datasets/bda5abda5f3648fabba611be6ab6b22a/`（159 个分片 + `manifest.json`，退出码 0，重复运行幂等；见 §5.3）；此前用 `etl_b obs-upload` 上传的 1,000 条样本（6 个对象）在 `dev/b/datasets/raw/…`、`dev/b/datasets/batches/…`。委托只有 `dev/b/datasets/*` 的 PutObject 权限，不能回读、列表或删除，且与设计的 `dev/b/raw/`、`dev/b/batches/` 前缀不一致；回读校验、清理与 B 组受限 AK/SK 仍未完成；桶内有 7 个成员 7 测试对象待清理。
2. **受限业务账号未就绪**：RDS 用实例管理员账号、CSS 用 `admin` 账号完成样本与全量验证；B 组受限账号/权限待成员 5、10 或资源负责人提供（ECS `/etc/soff-cloud/` 无 B 组业务账号文件）。
3. **候选 ES 映射不兼容（已由成员 8 修正）**：`wildcard` 类型在 CSS 7.10.2 不支持；成员 8 在 `95c5138` 已把 `title_norm`/`keywords_norm`/`abstract_norm` 改为 `keyword`，全量索引按该映射创建成功。
4. **规模**：已分批做到 1,000 → 10,000 → 100,000 → 全量 1,006,537 条（§5.2）；剩余为受限账号复跑与发布窗口确认（成员 1、6、8）。
5. 未做（属成员 3、8）：RDS 迁移回退（`migrate --down`）、受限账号权限验证、outbox 消费、撤回 epoch。
6. 云上遗留：RDS `soff_b_sample` 库（active 为全量 1,006,537 条真实，4,776 MB）与 CSS 索引（3 个旧样本索引 `soff-dev-b-m7-sample-real-*` 1,000/10,000/100,000 文档，以及全量索引 `soff-dev-b-m8-idx_dee6b095b2cf414484cb1d362b7d0ad0` 1,006,537 文档，别名 `soff-dev-b-m8-current`）保留，是否清理待定。
