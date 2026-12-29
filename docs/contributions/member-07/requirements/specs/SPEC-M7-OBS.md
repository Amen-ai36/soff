# SPEC-M7-OBS：ETL 产物上传 OBS（B 组候选实现）

日期：2026-12-28。适用分支：B 组实现分支（成员 7）。依据：`main` 上 `docs/deliverables/05-implementation/obs-access.md`、`etl-release-contract.md` §1、十人分工表（成员 2/7：ETL、OBS 和数据迁移）。本文是成员 7 对 `etl_b/` 的 OBS 上传规范，不修改公共契约；凭据环境变量名与对象键前缀为本组候选，待成员 1/6 与资源负责人确认。

## 1 目标与不在范围

目标：把 ETL 的**原始文件、批次回执和数据库备份**保存到 B 组 OBS 前缀（`OBS_PREFIX`，B 组为 `dev/b/`），用标准库实现 S3 兼容的 SigV4 签名上传，离线命令执行，可重复运行（同键同内容覆盖写幂等）。

不在范围：
- 不把 OBS 上传放进发布事务或批次事务：发布事务只做本地 SQLite 提交；上传由管理员在任务完成后运行离线命令（失败重试不改变任务状态与账目）。
- 不实现下载恢复、跨桶复制、生命周期或桶策略。
- 不改公共 API、数据库语义、任务状态集合与账目口径。
- 不把凭据写入仓库、清单、进度文件、日志、异常消息或命令行参数。

## 2 配置与凭据（对应契约 §1「凭据走运行身份」）

- 路径三项沿用 `OBS_ENDPOINT`、`OBS_BUCKET`、`OBS_PREFIX`（`etl_b/config.py` 已有校验：任一提供则三项必填、HTTPS 且不含用户信息、前缀以 `/` 结尾且不得指向另一组前缀）。
- 凭据由运行环境注入，候选变量名（待成员 1/6 确认）：
  - `OBS_ACCESS_KEY_ID`：运行身份 AK；
  - `OBS_SECRET_ACCESS_KEY`：运行身份 SK；
  - `OBS_SECURITY_TOKEN`：可选，临时凭据的会话令牌（有则随请求发送 `x-amz-security-token`）。
- 只提供 AK/SK 之一时 `Config.from_env` 拒绝启动（`ConfigError`）；三项都不提供时配置仍合法（本机不使用 OBS 上传），只有实际执行上传命令时才要求凭据齐全（`OBS_CREDENTIALS_MISSING`）。
- 凭据字段不进入 `repr`、日志、错误消息、清单或进度文件；`obs.py` 的任何异常文本不得包含 SK 或令牌。

## 3 对象键与内容

对象键一律为 `{OBS_PREFIX}{kind}/...`，前缀必须与配置的 `OBS_PREFIX` 一致；任何键不得以 `/` 开头、不得含 `..` 路径段、不得含控制字符或反斜杠。

| 类别 `kind` | 键 | 内容 |
| --- | --- | --- |
| 原始文件 `raw` | `{prefix}raw/{scope}/v{version}/{source_id}/{sha256}.{ext}` | 来源冻结文件的原字节；`sha256` 为清单登记的来源文件摘要（上传前按清单复核实际字节摘要，不符则 `OBS_SOURCE_HASH_MISMATCH`，不上传）；`ext` 为来源格式 `jsonl`/`csv` |
| 批次回执 `batches` | `{prefix}batches/{task_id}/batch-{batch_no:06d}.json` | 该任务 `batch_receipt` 的规范化 JSON：`{"task_id","batch_no","checkpoint","counts"}`；一个已提交批次一个对象 |
| 数据库备份 `backups` | `{prefix}backups/{group}/{utc_stamp}.sqlite3` | 用 SQLite 在线备份 API（`Connection.backup`）从当前库生成的一致性副本；`utc_stamp` 为 UTC `YYYYMMDDTHHMMSSZ`，避免覆盖旧备份 |

- 同键同内容重复上传幂等（覆盖写）；同一任务重复执行上传不新增对象键（备份除外，每次生成新时间戳对象）。
- 上传响应返回 `ETag` 且为 32 位十六进制（单次 PUT 的对象 MD5）时，与上传内容 MD5 比对，不符则 `OBS_VERIFY_FAILED`。

## 4 协议与签名

- 使用 OBS S3 兼容接口，HTTPS，**path-style**：`{OBS_ENDPOINT}/{bucket}/{key}`。
- 请求头：`Host`、`x-amz-content-sha256`（请求体 SHA-256 十六进制）、`x-amz-date`（`YYYYMMDDTHHMMSSZ` UTC）、`Authorization`（AWS4-HMAC-SHA256）；临时凭据加 `x-amz-security-token`。
- 签名算法为 AWS Signature Version 4，服务名 `s3`，区域取自 `OBS_ENDPOINT` 主机名 `obs.{region}.myhuaweicloud.com` 中的 `{region}`（不匹配时可显式传 `region`，默认 `cn-north-4`）。
- 支持操作：`PUT`（上传）、`GET`（回读，用于验证）、`DELETE`（清理测试对象）。不实现分片上传与列表。
- 重试：HTTP 429、500、502、503、504 与网络超时按 1/2/4 秒退避重试，最多 3 次；其余 4xx（含 401/403）立即失败，不重试、不轮换凭据。
- 错误码：`OBS_NOT_CONFIGURED`、`OBS_CREDENTIALS_MISSING`、`OBS_ACCESS_DENIED`（401/403）、`OBS_HTTP_ERROR`、`OBS_NETWORK_ERROR`、`OBS_KEY_INVALID`、`OBS_SOURCE_HASH_MISMATCH`、`OBS_VERIFY_FAILED`。

## 5 命令

```bash
python -B -m etl_b obs-upload <task_id> [--raw] [--batches] [--backup]
python -B -m etl_b obs-get <key> <out_file>
```

- `obs-upload` 默认上传 `--raw` 与 `--batches`；`--backup` 额外生成并上传数据库备份。输出 JSON 摘要（键列表、字节数、SHA-256、是否备份），不含凭据。
- `obs-get` 把对象下载到本地文件并打印 `{"key","bytes","sha256"}`，用于回读校验与清理前确认。
- 任务不存在或未产生批次回执时上传该类别为空列表；`--raw` 读取任务清单并核对来源文件摘要。

## 6 验收与测试

`etl_b/tests/test_obs.py` 用本机回环 HTTP 服务验证：SigV4 签名可被独立重算比对、`x-amz-content-sha256`、`x-amz-date`、可选 `x-amz-security-token`；PUT/GET/DELETE 请求路径含 bucket 与完整键；原始文件/批次回执/备份三类键与内容正确；来源摘要不符拒绝上传；键校验拒绝 `..`、绝对路径、越出前缀；503 重试后成功、403 不重试；凭据不出现在 repr 与异常文本中；配置 AK/SK 成对校验。

**真实上传（2026-12-29，部分验证）**：ECS 实例委托（agency）的临时凭据可从元数据服务取得（`/openstack/latest/securitykey`，无 AK/SK 落盘；`/latest/api/token` 在本机返回 404）。用 `etl_b obs-upload` 以 `OBS_PREFIX=dev/b/datasets/` 对 1,000 条样本任务 `Tef6452616dec` 上传成功：原始文件 1 个（552,248 字节）+ 批次回执 5 个，PUT 返回 2xx，退出码 0（详见 `cloud-sample-validation-20261228.md` §5.3）。委托权限按前缀限制：`dev/b/datasets/*` 可 PutObject，`dev/b/imports/*`、List、Get、Delete 均 403——因此**回读校验、清理与跨组隔离未验证**；按 `soff-b.env` 的 `dev/b/` 前缀（即 `dev/b/raw/...`、`dev/b/batches/...`）上传会被 403，需组长/成员 1 扩展委托策略或提供 B 组受限运行身份 AK/SK 后复测。`obs-access.md` 记录目前只用控制台账号手工验证过前缀。

**B 组全量快照归档（2026-12-29，对照 A 组）**：按 `soff-obs@a` 的做法新增 `/etc/soff-obs/b.env`（仅 `ETL_DB_PATH=/opt/soff-m7-20261226/var/crossref-1m/etl.sqlite3`，0600），执行 `soff-obs@b.service`（`/opt/soff-obs/archive.py b`，`security_provider_policy='ECS'`，同一实例委托，无 AK/SK 落盘）：把 B 组 ETL 库 `data_version` 活动版本（`task=T42a373b277b9`、`version=1`、`canonical_real=1,006,537`、`canonical_simulated=0`）的 `snapshot` 全量导出为 159 个 gzip 分片，全部成功后提交 `dev/b/datasets/bda5abda5f3648fabba611be6ab6b22a/manifest.json`（`committed … 159 parts`，退出码 0，约 1 分钟；回执 `/var/lib/soff-obs-b/96100b25…`，清单 SHA-256 `b51941ef…`）；重复运行 0 秒跳过。随后启用 `soff-obs@b.timer`（与 `soff-obs@a.timer` 同一模板，每小时 :30）。该脚本的对象键为 `dev/b/datasets/<uuid>/part-*.jsonl.gz` + `manifest.json`，与 `etl_b/obs.py` 的 `dev/b/raw/…`、`dev/b/batches/…` 布局不同；委托仍只允许 PutObject，回读/列表/删除仍 403（A 组同样），需控制台或 IAM 授权。另：2026-12-29 用 `etl_b obs-upload Tef6452616dec --backup`（`OBS_PREFIX=dev/b/datasets/`，同一实例委托临时凭据）把 1,000 条样本任务的 SQLite 在线备份上传成功：`dev/b/datasets/backups/b/20261229T091125Z.sqlite3`（5,894,144 字节，SHA-256 `4e0a39f7…`）；`etl_b obs-upload` 的原始文件、批次回执、备份三类均已在允许前缀内验证上传，回读仍 403。2026-12-29 另用同一实例委托与 `OBS_PREFIX=dev/b/datasets/` 执行 `etl_b obs-upload T42a373b277b9 --raw --batches`：全量任务原始 `papers.jsonl`（652,014,434 字节，SHA-256 `83c0ae8d…`）上传为 `dev/b/datasets/raw/crossref-articles/v1/crossref/83c0ae8dbe510a16e4164e0c9e84ebacf5186dcc36020e298a5a72f9d17f20c2.jsonl`，504 个批次回执上传为 `dev/b/datasets/batches/T42a373b277b9/batch-000001.json` … `batch-000504.json`；全量 `etl.sqlite3`（6.9 GB）未上传备份。
