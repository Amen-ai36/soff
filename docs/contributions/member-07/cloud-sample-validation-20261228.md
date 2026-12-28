# 成员 7 · B 组云端小样本联调记录（ETL → RDS → CSS）

2026-12-27 夜至 2026-12-28 凌晨（北京时间）｜成员 7｜依据：组长 12-27 交接文档 `docs/deliverables/05-implementation/cloud-resources-20261227.md` 与 Issue #23「成员 2、7：验证小样本发布，再扩大规模并对账」。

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

## 6. 未完成 / 阻塞

1. **OBS 未验证**：没有 B 组受限身份（AK/SK 或临时凭据），`dev/b/` 上传、回读、清理与跨组隔离未测；`etl_b` 目前也没有 OBS 上传代码。
2. **受限业务账号未就绪**：RDS 用实例管理员账号、CSS 用 `admin` 账号完成样本验证；B 组受限账号/权限待成员 5、10 或资源负责人提供（ECS `/etc/soff-cloud/` 无 B 组业务账号文件）。
3. **候选 ES 映射不兼容**：`wildcard` 类型在 CSS 7.10.2 不支持，需成员 8 改为 `keyword`/`text` 或调整查询策略。
4. **规模**：已分批做到 1,000 → 10,000 → 100,000 条真实样本；全量 1,006,537 条未执行——成员 8 的 `backend_b` `load`+`publish` 全量外推约 12 GB 内存，超过 ECS 的 7.5 GB（无 swap），需改为流式发布或换更大内存的机器，发布窗口待成员 1、6 和成员 8 协调。
5. 未做（属成员 3、8）：RDS 迁移回退（`migrate --down`）、受限账号权限验证、CSS 别名切换、outbox 消费。
6. 云上遗留：RDS `soff_b_sample` 库（5 个 release，active 为 100,000 条真实，394.5 MB）与 3 个 CSS 样本索引（`soff-dev-b-m7-sample-real-10315bb8fb15` 1,000、`…-62f7c67ba65c` 10,000、`…-62328956a7d1` 100,000 文档）保留，是否清理待定。
