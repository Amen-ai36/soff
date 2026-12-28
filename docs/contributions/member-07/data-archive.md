# 成员 7 真实数据归档说明（2026-12-27）

本文件记录 B 组成员 7 ETL 候选实现（`etl_b`，分支 `member-07/etl-implementation-20261214`）用到的两套 Crossref 真实数据归档位置、文件与校验和。**数据文件不进入 git 仓库**（`papers.jsonl` 约 0.58~0.65 GB、`etl.sqlite3` 约 6.2~6.9 GB），只在本机与 ECS 服务器上保存。

## 1. 本机单游标版（2026-12-26，1,000,961 行）

- 位置：`C:\Users\Helium\Desktop\soff-data-archive\local-single-cursor-20261226\`（由本机临时目录 `%TEMP%\cr-full-1m-v2`、`%TEMP%\cr-full-db` 复制而来，附 `ARCHIVE.md`）
- 环境：Windows，Python 3.14.3 / SQLite 3.50.4

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `papers.jsonl` | 583,676,915 | `7e82c4e21cbb74bbd70348899334617733f975bdc57a7a2009d47647ad9db43c` |
| `manifest.json` | 888 | `080fc7431afe5f0bd4894a82da797d4b691a05b3ed99043be56e592215218e0c` |
| `fetch_state.json` | 231 | `f424670f82e7bf47adda3ac7effd76779638821a545cd6f6abbb122d53801200` |
| `fetch.log` | 115 | `2b2ff5be2ea952185b47673b19bfaf2d26d50564eee00966817ba30068e99ede` |
| `etl.sqlite3` | 6,176,452,608 | `8533495c3fb9820f5145e912761df8d660888a4d60a4a0aa3ac82a6d92da7b6a` |
| `run.log` | 1,418 | `0d101dc276cb0c226934de934e04ee4e57921e6739627c5b048cdb0cf76af49d` |

入库结果：任务 `T2ad9b291f62d` `SUCCEEDED`；read 1,000,961 = valid 1,000,096 + quarantine 865（`EMPTY_TITLE`）；弱匹配复核建议 7,537；`data_version=b-96293dcd-0001-2527f221d100`，`canonical_real=1,000,096`；年份 2015 占 97.7%。

## 2. ECS 按年分桶版（2026-12-26 至 2026-12-27，1,006,819 行）

- 位置：ECS `119.3.189.220`，`/opt/soff-m7-20261226/var/crossref-1m/`（独立目录，root 运行，仅验证用）
- 环境：Ubuntu 22.04，Python 3.10.12 / SQLite 3.37.2，7.5 GB 内存、无 swap

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `papers.jsonl` | 652,014,434 | `83c0ae8dbe510a16e4164e0c9e84ebacf5186dcc36020e298a5a72f9d17f20c2` |
| `manifest.json` | 846 | `a95a1592050632ef8ef471443f4958bf8feb55b2353fe7b15ae4464645cadfe6` |
| `etl.sqlite3` | 6,886,150,144 | `dfdb281439e6c3a53dd5c42d3a071ea1d8de6747b77564b46df813145ab03d28` |

归档收尾：2026-12-27 在服务器上生成了 `status.json`、`report.json` 与 `SHA256SUMS`（`sha256sum papers.jsonl manifest.json etl.sqlite3`，记录的是相对 `/opt/soff-m7-20261226` 的路径 `var/crossref-1m/...`）。

入库结果：任务 `T42a373b277b9` `SUCCEEDED`（stage `published`，504 批，checkpoint 1,006,819）；read 1,006,819 = valid 1,006,537 + quarantine 282（`EMPTY_TITLE`）；弱匹配复核建议 2,989；`data_version=b-96293dcd-0001-524f92dea128`，`canonical_real=1,006,537`，`snapshot_hash=524f92dea12817b90a33b2b216dff6e6e9203eda1b41ac851546c01567c7a951`；snapshot/outbox 各 1,006,537 行；2015–2023 各年约 11.0%～11.2%。

## 3. ROR 官方数据转储与机构对照候选表（2026-12-28，v2.17）

- 来源：官方 GitHub 仓库 `ror-community/ror-data`（公开，默认分支 `main`）中的 `v2.17-2026-12-14-ror-data.zip`；ROR API v2 单查询上限 500 页（10,000 条）且过滤字段有限，Zenodo 与 ror.org/download 在本机不可达，故改用官方转储。
- 位置：`C:\Users\Helium\Desktop\soff-data-archive\ror-data-v2.17-20261214\`（含 `SHA256SUMS`，不进 git 仓库）

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `ror-data.zip` | 41,468,217 | `7811484f69ecc2db94d1ecf2f74a7a6e82d0103722295c36094cda9c996392e8` |
| `v2.17-2026-12-14-ror-data.json` | 345,899,264 | `96bbea729bada62d4c0234f55ff564abcc37ae4191d91e9ef86ebc695e7f9365` |
| `organization_aliases_v2.17.json` | 15,550,600 | `2c0efefaa32e9e25edd34601b26d7f01611c491137b9472c9ce4174345821b6e` |

候选表由 `python -B -m etl_b.aliases --ror <json> --out <out>` 生成：记录 153,858 条 → 227,251 个名称比较键，丢弃歧义键 1,703 个、非活跃记录 3,955 条；值为 `https://ror.org/...`。抽查 "harvard university"→`03vek6s52`、"tsinghua university"→`03cve4549`、"peking university"→`02v51f717`、"university of oxford"→`052gg0110`、"massachusetts institute of technology"→`042nb2s44`、"stanford university"→`00f54p054`。候选表**尚未人工批准**写入正式清单（`approved` 不由 AI 代填）。

## 4. 增量抓取真实冒烟（2026-12-28，Crossref）

- 位置：`C:\Users\Helium\Desktop\soff-data-archive\incremental-smoke-20261228\crossref\`（不进 git 仓库）
- 命令：`fetch_crossref --incremental --since 2026-12-20T00:00:00Z --until 2026-12-28T00:00:00Z --count 1000`（过滤字段 `from-deposit-date`/`until-deposit-date`）

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `papers.jsonl` | 423,159 | `aa4061ddb6dd37c9f9d04217f6984b9666f99bf367b732949dbd4e83a727c33b` |
| `manifest.json` | 1,107 | `c13f1cf28b5fe64eaf5ad7fa5a1511038ed7881ae1041a96eda111beba9d5668` |
| `fetch_state.json` | 386 | `0c75a3b54c3121c06723cd09443e256fedcdd5ef50eb5c7d681fe2455cda6303` |

结果：1000 行，`approved=false`，`acquired_at=2026-12-28T00:00:00Z`，`incremental={watermark: 2026-12-20T00:00:00Z, since: 2026-12-13, until: 2026-12-28, until_at: 2026-12-28T00:00:00Z, overlap_days: 7}`；首条为 1998 年论文（`deposit-date` 覆盖重新存入/更新的旧记录）。文件中无邮箱。

## 5. 复现命令

```bash
export CROSSREF_MAILTO=<真实联系邮箱>
# 单游标（本机版）
python -B -m etl_b.fetch_crossref --out <目录> --count 1000000 --approve
# 按年分桶（ECS 版）
python -B -m etl_b.fetch_crossref --out <目录> --count 1000000 --balanced --approve
# 入库
python -B -m etl_b --db <库> create <目录>/manifest.json --key real1 --batch-size 2000
python -B -m etl_b --db <库> run <task_id>
```

`mailto` 与任何凭据都不写入归档文件、清单、日志或仓库。
