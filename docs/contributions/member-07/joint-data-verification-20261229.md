# 成员 7 · 统一测试数据候选 `soff-scale-1m-v1` 核对与交接

日期：2026-12-29。来源：成员 2 在 `origin/a` 提交 `28373e4` 的 `docs/contributions/member-02/deployment/joint-1229/`（候选版，`status=candidate`，`input_rule=m2-joint-1`）。依据：`phase-1-joint-baseline.md` 1.3、`SPEC-SCALE-001.md`、`ab-comparison-status-20261229.md`「共同百万级测试数据（成员 2、7）」。

**结论：候选清单与 B 派生清单在清单层面核对一致，可由成员 1、6 冻结；成员 7 未持有原始输入包 `soff-scale-1m-v1.zip`，未独立重跑百万正文。** 冒烟差异给出 B 组意见供成员 1、6 确认。

## 1. 清单与摘要

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `manifest.json`（共同清单） | 4,402 | `a77a811388a3db272d31b287abce06470247069e29785edc5abd0e3bed5bee28` |
| `manifest-b.json`（B 派生清单） | 5,142 | `3007c47dc8d6752235ebbcd4a255f32f8afa125cc656e5e5b8d05f3417e0779b` |
| `soff-scale-1m-v1.zip`（原始输入包，仓库外受控） | — | `58424431ef9a146a32ed9d11a8956dc82f88e32f7f7876895f97a106d3eb64fd`（成员 2 登记） |

- `manifest-b.json` 的 `converted_from_manifest_sha256` 等于 `manifest.json` 的 SHA-256 `a77a8113…`，`converted_files` 四项摘要与各来源 `sha256` 逐一相等。
- 成员 2 的 `compare.json` 记录两组读取相同四份文件、逐行一致（`identical_rows`：dblp 1,000,000、nsf 25、nobel 36、epo 8）。

## 2. 计数、来源与许可（成员 7 重算）

| 来源 | 类型 | 记录数 | 许可依据 | 模拟 |
| --- | --- | ---: | --- | --- |
| dblp | paper | 1,000,000 | DBLP-CC0-1.0 | 否 |
| nsf | project | 25 | NSF-Award-Search-Public-Domain | 否 |
| nobel | award | 36 | Nobel-Prize-API-CC0-1.0 | 否 |
| epo | patent | 8 | EPO-EPS-Official-Publication-Course | 否 |
| 合计 | 四类 | **1,000,069** | — | **0** |

- 清单声明 `real=1,000,069`、`simulated=0`、`dataset_version=soff-scale-1m-v1`、`version=1`、`input_rule=m2-joint-1`；四来源均 `approved=true`、`is_simulated=false`、`format=jsonl`、HTTPS URL，且带 `sha256` 与 `original_sha256`。
- 清单只含元数据，不含凭据或敏感数据；EPO 条目限课程内使用，原文与压缩包不进 Git。

## 3. B 组清单解析器核对（`etl_b.sources.load_manifest`）

- `manifest-b.json`：解析通过（4 个来源，B 指纹 `ee427b6435649bab…`）。字段映射：epo 的 `patent_office`/`publication_number` 映射为 `patent`，并从 `publication_date` 派生 `year`；nsf 增加 `year`；nobel 增加 `year`、`award_year`；dblp 增加 `year`。所有 `store_fields`/`display_fields` 均在 B 白名单 `FIELDS` 内且 `display_fields ⊆ store_fields`。
- `manifest.json`：按 B 白名单解析失败（`SOURCE_CONTRACT_MISMATCH`），原因是 epo 的 `patent_office`、`publication_number` 不在 B 白名单——与成员 2 README 说明一致；B 组须使用派生清单 `manifest-b.json`，共同清单保持原样供 A 组与冻结登记。

## 4. 已有运行记录与清单摘要交叉核对

| 档位 | 共同清单 SHA-256 | B 派生清单 SHA-256 | B 记录（成员 2 `joint-1229`） |
| --- | --- | --- | --- |
| 10,000 | `4b0e5965…` | `b1748610…` | `10k-b.json`：manifest `b1748610…`，read 10,000 / valid 10,000，`SUCCEEDED` |
| 100,000 | `db89d9b6…` | `a047e13e…` | `100k-b.json`：manifest `a047e13e…`，read 100,000 / valid 100,000，`SUCCEEDED` |
| 1,000,069 | `a77a8113…` | `3007c47d…` | `full-b.json`：manifest `3007c47d…`，规则 `b-etl-1`，read/valid/new 均 1,000,069，`SUCCEEDED`；`full-a.json`：manifest `a77a8113…`，1,000,069，2,001 批 |

- 重放 `replay.json`：两组各 10,000 条未变，损坏文件在读取时被拒绝。
- 冒烟 `smoke.json`：B 组 read 8 / valid 5 / quarantine 2 / review 1 / public 5。成员 7 在本机用 `etl_b/fixtures/soff-smoke-v1` 复跑一致（`converted_from_manifest_sha256=5988ee3e…`，canonical simulated 5、quarantine 2、open_reviews 1）。

## 5. 冒烟差异与 B 组意见（供成员 1、6 明确预期）

1. `paper-a#3` 空标题：两组都隔离，无差异。
2. `patent#1` 的 `SIM-001-A1`：B 组按 `clean.normalize_patent_number`（去空白、转大写后须匹配 `([A-Z]{2})(\d{4,15})([A-Z]\d?)?`，即局别代码 + 数字 + 可选 kind code）判 `INVALID_PATENT_NO`；A 组接受。**成员 7 意见**：B 规则对应真实专利号形态，保留规则；当前夹具与登记摘要（`5988ee3e…`）不改动；如需新的模拟专利号，建议在夹具新版本中用合法形态（如 `EP0000001A1`），由成员 1、6 决定是否升级夹具。
3. `paper-b/b-1` 与同 DOI 另一条的标题分别含 `&amp;` 与 `&`：B 组 `title_key` 只做 NFKC、空白折叠与 casefold，不做 HTML 实体解码，故两标题键不同，转入 `TITLE_CONFLICT` 复核；A 组判重。**成员 7 意见**：实体解码属于清洗规则口径，`b-etl-1` 维持现有规则；若成员 1、6 要求实体解码，应作为新规则版本（如 `b-etl-2`）登记并重跑，不在本轮静默修改。

## 6. 交接与待办

- **冻结请求（成员 1、6）**：请确认冻结 `soff-scale-1m-v1`：共同清单 `a77a8113…`、B 派生清单 `3007c47d…`、输入规则 `m2-joint-1`、B 规则版本 `b-etl-1`、子集清单 `4b0e5965…` / `db89d9b6…`、原始输入包摘要 `58424431…`；并明确第 5 节两处冒烟预期。
- **成员 7 的边界**：原始输入包不在成员 7 手中（不在 Git），成员 7 未独立重跑百万正文；第 4 节 B 组结果为成员 2 在 B 提交 `e5f8a02`、规则 `b-etl-1` 下的记录，成员 8 `recheck-20261229` 也注明未取得正文。独立复跑需由成员 2 交接输入包（仓库外受控位置）后进行，不得提交进 Git。
- **B 活动快照交接**：B 组当前云端活动版本是 Crossref 数据（任务 `T42a373b277b9`，版本 1，真实 1,006,537 / 模拟 0；OBS 归档 `dev/b/datasets/bda5abda5f3648fabba611be6ab6b22a/manifest.json`，159 个分片；RDS/CSS 逐 ID 对账 `ids_match=true`，管理员账号、迁移 001/002），与 `soff-scale-1m-v1`（1,000,069 条四类）来源和版本不同。共同输入在 B 云端的受限账号发布、迁移 003 与逐 ID 对账由成员 8 及成员 5/10 在冻结后执行。
- **成员 7 剩余**：OBS 组内受限访问只验证了上传（实例委托 PutObject 到 `dev/b/datasets/*`），回读/列表/删除仍 403，待控制台账号或 IAM 授权。

## 补充（2026-12-29）：原始输入包已取得，B 组独立活动库与对账完成

用户已将 `soff-scale-1m-v1.zip`（`58424431…`）放到仓库根目录，成员 7 将其移到仓库外受控位置并上传到 ECS，用 `manifest-b.json` 独立生成 B 组活动库：任务 `Ta290d7a04753`，`SUCCEEDED`，活动版本 1（`b-f2c3de79-0001-6ffc715bd826`），真实 1,000,069 / 模拟 0；按来源 ID 排序的摘要与输入摘要一致（`e62d2fe3…`）。详见 [joint-active-db-20261229.md](joint-active-db-20261229.md)。第 6 节「成员 7 未持有原始输入包」的边界自此不再适用；冻结请求与第 5 节冒烟预期仍待成员 1、6 确认。
