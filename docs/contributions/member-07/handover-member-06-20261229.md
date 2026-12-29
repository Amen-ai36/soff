# 成员 7 → 成员 6 交接信息

日期：2026-12-29。致：成员 6（汇编与公共口径确认，抄送成员 1）。来源分支：`member-07/etl-implementation-20261214`。本信息汇总成员 7 在 B 组 ETL 候选实现与共同百万级测试数据上的交付状态、可引用的证据、需要成员 6 确认的事项和仍受阻的事项。

## 1. 一句话状态

- B 组 ETL 候选实现 `etl_b/`（使用记录 B-M7-001～025）已完成，成员 7 已于 2026-12-29 审阅并确认人工审查通过；ECS 与本机 `etl_b` 测试 247 项通过。
- 共同百万级测试数据 `soff-scale-1m-v1`：成员 7 已核对清单，并在 ECS 用同一输入包独立生成 B 组活动库（任务 `Ta290d7a04753`，1,000,069 条真实、0 模拟），来源 ID 对账摘要与输入完全一致（`e62d2fe3…`）。
- 仍待成员 1、6 确认：冻结 `soff-scale-1m-v1` 与两处冒烟预期（见 §4）。

## 2. 已交付文档（可直接汇编或引用）

| 文档 | 内容 |
| --- | --- |
| [etl-implementation-b.md](etl-implementation-b.md) | B 组 ETL 实现说明与数据质量；人工审查已确认 |
| [cloud-sample-validation-20261228.md](cloud-sample-validation-20261228.md) | 真实样本 1,000 → 10,000 → 100,000 → 1,006,537 云端联调、发布与 OBS 上传记录 |
| [data-archive.md](data-archive.md) | 数据归档说明与 OBS 归档键（§6） |
| [b-group-unified-test-20261229.md](b-group-unified-test-20261229.md) | B 组统一测试（三模块 + 云端只读对账） |
| [joint-data-verification-20261229.md](joint-data-verification-20261229.md) | `soff-scale-1m-v1` 清单核对、冒烟差异与 B 组意见 |
| [joint-active-db-20261229.md](joint-active-db-20261229.md) | 共同输入的 B 组活动库与来源 ID 对账 |
| [README.md](README.md) | 成员 7 材料阅读顺序（含需求阶段材料） |
| `docs/ai/model-b/usage-log.md` B-M7-001～025 | AI 使用记录；人工审查栏已由成员 7 于 2026-12-29 确认（B-M7-002 于 2026-12-14 确认） |

## 3. 关键数据与摘要（可引用）

| 项 | 值 |
| --- | --- |
| 共同清单 `manifest.json` SHA-256 | `a77a811388a3db272d31b287abce06470247069e29785edc5abd0e3bed5bee28` |
| B 派生清单 `manifest-b.json` SHA-256 / B 指纹 | `3007c47dc8d6752235ebbcd4a255f32f8afa125cc656e5e5b8d05f3417e0779b` / `ee427b6435649babdec7deaae530ece2e9647f5449d8489f398c56878369e276` |
| 原始输入包 `soff-scale-1m-v1.zip` | SHA-256 `58424431ef9a146a32ed9d11a8956dc82f88e32f7f7876895f97a106d3eb64fd`，123,984,391 字节（仓库外受控存放，不进 Git） |
| 计数（四类） | dblp paper 1,000,000 / nsf project 25 / nobel award 36 / epo patent 8 = **1,000,069 真实，0 模拟** |
| B 活动库（共同输入） | 任务 `Ta290d7a04753`，`SUCCEEDED`；活动版本 1，code `b-f2c3de79-0001-6ffc715bd826`，规则 `b-etl-1`；真实 1,000,069 / 模拟 0 |
| 来源 ID 摘要（输入 = B 活动快照） | `e62d2fe3d737860c5d209dd373a12109a7af5ecb096e251f02d8650dbe6206fa`，`same_source_set=true`，`complete=true` |
| 复核观察项 | `review` 表 1,275 条 `weak_match`（open，同一来源内 `title+year+author` 工作对）；不影响已发布 1,000,069 条，不阻塞对账 |
| Crossref 全量 B 活动库 | 任务 `T42a373b277b9`，1,006,537 真实 / 0 模拟；OBS 归档 `dev/b/datasets/bda5abda5f3648fabba611be6ab6b22a/manifest.json`（159 分片）；RDS/CSS 逐 ID 对账 `ids_match=true`（管理员账号，迁移 001/002） |
| B 组冒烟复跑 | canonical simulated 5 / quarantine 2 / open_reviews 1（`converted_from_manifest_sha256=5988ee3e…`） |

## 4. 请成员 6（与成员 1）确认的事项

1. **冻结 `soff-scale-1m-v1`**：共同清单 `a77a8113…`、B 派生清单 `3007c47d…`、输入规则 `m2-joint-1`、B 规则版本 `b-etl-1`、子集清单 `4b0e5965…` / `db89d9b6…`、输入包摘要 `58424431…`。
2. **冒烟差异预期**（详见 `joint-data-verification-20261229.md` §5）：
   - `patent#1` 的 `SIM-001-A1`：B 组按 `normalize_patent_number` 判 `INVALID_PATENT_NO`（规则对应真实专利号形态），A 组接受。B 组意见：保留规则、当前夹具摘要 `5988ee3e…` 不改；如需新模拟专利号，建议在夹具新版本用合法形态（如 `EP0000001A1`），由成员 1、6 决定是否升级。
   - `paper-b/b-1` 与同 DOI 另一条标题含 `&amp;` 与 `&`：B 组 `title_key` 不做 HTML 实体解码，判 `TITLE_CONFLICT` 转入复核；A 组判重。B 组意见：`b-etl-1` 维持现有规则；如需实体解码，作为新规则版本（如 `b-etl-2`）登记并重跑。
3. **100 条候选查询集**：成员 8 提供的 `joint/queries-candidate.json` 待校准并由成员 1、6 确认后用于正式性能复跑。
4. **最终 A/B 对比与主版本建议**：成员 7 的数据侧输入已齐（§2、§3），仍需成员 8 的受限账号云发布与逐 ID 对账、成员 4/9 的 HTTPS 入口、成员 5/10 的统一真实复跑。

## 5. 仍受阻与边界

- **OBS 组内受限访问**：成员 7 只验证了上传（ECS 实例委托 PutObject 到 `dev/b/datasets/*`；已上传 159 分片归档、全量原始 `papers.jsonl`、504 个批次回执、样本备份与 7 个测试对象）；回读/列表/删除仍 403，需控制台账号或 IAM 授权。按成员 8 意见，只上传成功不登记为恢复成功。
- **B 全量发布与受限授权**：RDS/CSS 受限授权及 B 全量发布由成员 8（成员 5/10 协助）负责；成员 7 不修改其脚本与云资源。
- **共同输入活动库位置**：仅在成员 7 的 ECS 目录 `/opt/soff-m7-20261226/var/joint-1m/`（4,917,760,000 字节），未发布 RDS/CSS、未上传 OBS；是否归档 OBS 由成员 8 决定。
- **成员 7 侧**：当前没有单方可完成的阻塞项；需要成员 7 配合的复跑、核对或补充说明可随时提出。

## 6. 提交与使用记录

- 分支 `member-07/etl-implementation-20261214` 已通过 PR #26、#27、#28、#29 合入 `origin/b`；本交接文档随本分支新 PR 提交。
- 使用记录：`docs/ai/model-b/usage-log.md` B-M7-001～025（提示词摘要见 `docs/ai/model-b/prompts/`）。
