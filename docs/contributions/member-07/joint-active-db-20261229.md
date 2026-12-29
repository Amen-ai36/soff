# 成员 7 · 共同输入 `soff-scale-1m-v1` 的 B 组活动库与来源 ID 对账

日期：2026-12-29。输入：成员 2 的 `soff-scale-1m-v1.zip`（SHA-256 `58424431ef9a146a32ed9d11a8956dc82f88e32f7f7876895f97a106d3eb64fd`，123,984,391 字节，受控存放于仓库外）。依据：`joint-data-verification-20261229.md`、`SPEC-SCALE-001.md`、`ab-comparison-status-20261229.md`「共同百万级测试数据（成员 2、7）」。执行环境：成员 7 的 ECS 目录 `/opt/soff-m7-20261226/var/joint-1m/`，代码为当前分支 HEAD 的 `etl_b` 导出（ECS 上 `python3 -B -m unittest discover -s etl_b/tests -t . -q` 247 项通过）。

**结论：成员 7 用同一份输入包独立在 ECS 生成 B 组活动库，任务 `Ta290d7a04753` 为 `SUCCEEDED`，活动版本 1：真实 1,000,069 / 模拟 0，四类计数与共同清单一致；按来源 ID 排序的摘要与输入摘要完全一致（`e62d2fe3…`）。该库可供成员 8 在冻结后用于受限账号发布、迁移与逐 ID 对账。**

## 1. 输入核对

输入包由用户放到仓库根目录后，成员 7 将其移出到仓库外 `C:\Users\Helium\Desktop\soff-data-archive\soff-scale-1m-v1\`，再上传到 ECS `/opt/soff-m7-20261226/var/joint-1m/` 并解压到 `input/`；原始数据不进 Git。

| 文件（ECS `var/joint-1m/` 下） | 字节 | SHA-256 |
| --- | ---: | --- |
| `soff-scale-1m-v1.zip` | 123,984,391 | `58424431ef9a146a32ed9d11a8956dc82f88e32f7f7876895f97a106d3eb64fd` |
| `input/manifest.json`（共同清单） | 4,402 | `a77a811388a3db272d31b287abce06470247069e29785edc5abd0e3bed5bee28` |
| `input/manifest-b.json`（B 派生清单） | 5,142 | `3007c47dc8d6752235ebbcd4a255f32f8afa125cc656e5e5b8d05f3417e0779b` |
| `input/dblp.jsonl` | 337,302,268 | `e20a59ef3a8e85b5dfac3346682264956cd81ee5f618365393bd11163f724c22` |
| `input/nsf.jsonl` | 5,738 | `3d86730b462d02a46b78e982f6be19601c53b0e5dafe4bc9d744373b039f5a9e` |
| `input/nobel.jsonl` | 7,650 | `ab14b44388375a3bb2086c96a3601b256e9b276711bffcb82f86511e2d67b807` |
| `input/epo.jsonl` | 1,438 | `73e5508bf3a0a7d56e45cc6a95d7bda7b6a0657bf00a9bcdfd17719f9acea6ba` |

- 上述摘要与 `joint-data-verification-20261229.md` 第 1 节及 `manifest-b.json` 登记一致；输入包摘要与成员 2 登记一致。
- B 组使用派生清单 `manifest-b.json`（B 指纹 `ee427b6435649babdec7deaae530ece2e9647f5449d8489f398c56878369e276`），`ETL_DATASET_VERSION=soff-scale-1m-v1`、`ETL_MANIFEST_SHA256=a77a8113…`（`verify_manifest` 比对 `converted_from_manifest_sha256`）。

## 2. 任务与活动版本

| 项 | 值 |
| --- | --- |
| 任务 ID | `Ta290d7a04753`（`request_key=joint-1m-20261229`，`source_code=nsf,nobel,epo,dblp`） |
| 清单 | `input/manifest-b.json`，`manifest_hash=ee427b64…` |
| 规则版本 | `b-etl-1`，`mode=live`，`batch_size=500` |
| 状态 | `SUCCEEDED`，`stage=published`，`attempt=1`，`auto_retries=0` |
| 任务计数 | read 1,000,069 / valid 1,000,069 / new 1,000,069；duplicate 0 / filtered 0 / quarantine 0 / review 0 / unchanged 0 / updated 0 / withdrawn 0 |
| 批次回执 | 2,001（`batch_no=2001`） |
| 活动版本 | `data_version` id 1，`code=b-f2c3de79-0001-6ffc715bd826`，`group_code=b`，`publish_seq=1`，`status=active`，`canonical_real=1,000,069`，`canonical_simulated=0` |
| 摘要 | `scope_hash=f2c3de79…`，`input_hash=ee427b64…`，`snapshot_hash=6ffc715b…` |
| 数据库 | `/opt/soff-m7-20261226/var/joint-1m/etl.sqlite3`（4,917,760,000 字节，仓库外） |

- `work` 1,000,069（全部 `active=1`、`simulated=0`）：paper 1,000,000 / project 25 / award 36 / patent 8；`snapshot` 1,000,069；`outbox` 1,000,069 条 `upsert`；`observation` 1,000,069 条全部 `disposition=valid`（dblp 1,000,000、nsf 25、nobel 36、epo 8）；`quarantine` 0。
- `review` 表有 1,275 条 `kind=weak_match`、`status=open` 记录（任务 `Ta290d7a04753` 产生，依据 `title+year+author` 的同一来源内工作对，`source='-'`），用于后续人工判断是否合并；它们不在任务计数 `review` 中，也不影响已发布 1,000,069 条。此项作为数据质量观察项记录，不阻塞对账。

## 3. 来源 ID 对账（`audit_joint.py`）

脚本：ECS `/opt/soff-m7-20261226/joint-1m/audit_joint.py`（只读连接，退出码 0）。

- **输入摘要**：重算 `manifest-b.json` 四个来源文件 SHA-256 后，按 `(source, external_id, kind)` 排序的 1,000,069 行紧凑 JSON 行的 SHA-256 = `e62d2fe3d737860c5d209dd373a12109a7af5ecb096e251f02d8650dbe6206fa`。
- **B 活动快照摘要**：`observation JOIN snapshot JOIN work`，筛选 `disposition=valid AND withdrawn=0 AND simulated=0 AND work.simulated=0 AND work.active=1 AND observation.work_type=work.work_type`，按 `(source, source_record_id, work_type)` 排序的 1,000,069 行同法计算 = `e62d2fe3d737860c5d209dd373a12109a7af5ecb096e251f02d8650dbe6206fa`。
- 结果：`input_rows=1,000,069`，`real_source_ids=1,000,069`，`snapshot=1,000,069`，`public_by_type={paper:1,000,000, project:25, award:36, patent:8}`，`same_source_set=true`，`complete=true`，活动 `data_version` 仅 1 条（id 1，`Ta290d7a04753`，1,000,069，0，active）。

## 4. 与云端及成员 8 的交接

- 本库只在成员 7 的 ECS 目录（`/opt/soff-m7-20261226/var/joint-1m/`），未发布到 RDS/CSS，未上传或归档到 OBS；`soff-obs@b` 定时归档仍指向 Crossref 全量库 `/opt/soff-m7-20261226/var/crossref-1m/etl.sqlite3`（OBS 数据集目录 `bda5abda5f3648fabba611be6ab6b22a`）。
- 成员 8 在成员 1、6 冻结 `soff-scale-1m-v1` 后，用受限账号把本库发布到 RDS/CSS、执行迁移与逐 ID 对账（B 全量发布为成员 8 + 成员 5/10 责任）；成员 7 不修改成员 8 的部署脚本和云资源。
- 成员 8 如需复核：本库任务 `Ta290d7a04753`、`data_version` code `b-f2c3de79-0001-6ffc715bd826`、摘要 `e62d2fe3…` 可直接引用；`etl_b report` 输出可按需提供。

## 5. 待办与边界

- **冻结（成员 1、6）**：确认冻结 `soff-scale-1m-v1`（共同清单 `a77a8113…`、B 派生清单 `3007c47d…`、输入规则 `m2-joint-1`、B 规则版本 `b-etl-1`、原始输入包摘要 `58424431…`）并明确 `joint-data-verification-20261229.md` 第 5 节两处冒烟预期。
- **成员 8**：受限账号发布、迁移、逐 ID 对账；是否把本库归档到 OBS 由成员 8 决定。
- **OBS**：组内受限回读/列表/删除仍 403（需控制台账号或 IAM 授权）；本库未上传 OBS。
- **成员 7**：人工审查已于 2026-12-29 确认通过（见 `docs/ai/model-b/usage-log.md` B-M7-001、003、005～024）；其余等待他人事项不属成员 7 单方可完成。
