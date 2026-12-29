# 成员 1、6｜A/B 数据与查询冻结单

2026-12-29，按用户委托冻结 `soff-scale-1m-v1` 和 `soff-queries-100-v1`，仅用于课程组内受控测试。依据一期基线 1.3、SPEC-SCALE-001 和 SPEC-DEPLOY-ETL-001。本单固定测试输入，不是人工签名、对外发布授权或验收通过证明。

**交接入口：[freeze.json](freeze.json)**。原始字节 SHA-256 为 `fc10cb697a791d942b6cadade56d92c8e7dbcf5caa97d2718a4295cdca5433ec`。两份历史清单保留 `status=candidate` 原文，冻结决定单独绑定其摘要。不要改字段、换行或顺序；更换数据、规则或查询须另发版本，保留旧证据。

## 成员 3、8：发布输入

| 文件 | SHA-256 |
| --- | --- |
| [manifest.json](manifest.json) | `a77a811388a3db272d31b287abce06470247069e29785edc5abd0e3bed5bee28` |
| [manifest-b.json](manifest-b.json) | `3007c47dc8d6752235ebbcd4a255f32f8afa125cc656e5e5b8d05f3417e0779b` |
| `soff-scale-1m-v1.zip`（另行受控交接） | `58424431ef9a146a32ed9d11a8956dc82f88e32f7f7876895f97a106d3eb64fd` |
| [queries.json](queries.json) | `268ce91831055c9029f676e9983e72d27c28b4f2232e0b348d825c15ff1295c1` |

两组同设 `ETL_DATASET_VERSION=soff-scale-1m-v1`，`ETL_MANIFEST_SHA256` 均填 **manifest.json** 的完整摘要。A 读取共同清单，B 读取派生清单并另验其摘要与原清单绑定。输入规则 `m2-joint-1`，A `a-etl-2`，B `b-etl-1`。万条、十万条子集摘要见 `calibration_only`，不作正式验收。

| 来源 | 类型 | 原始记录 | 使用边界（按交接清单） |
| --- | --- | ---: | --- |
| DBLP | paper | 1,000,000 | CC0，题名、DOI、日期、作者 |
| NSF | project | 25 | 题名、日期、资助方、项目号 |
| Nobel Prize | award | 36 | CC0，题名、日期、公告、类别、奖项号 |
| EPO | patent | 8 | 仅限课程，题名、日期、局别、公开号 |

合计 **1,000,069 条真实，0 条模拟**。执行各清单字段白名单和实时撤回策略。仅在受控空间交接原件与活动库，不提交 Git，不向公众转发整包或 EPO 记录。权限不清、撤回或版本变化时暂停，不能静默删掉某类后沿用本版结果。

本轮复算原包、两份清单和四个 JSONL 的摘要，A/B 读取器逐行一致。按 `(来源, 来源记录 ID, 类型)` 排序，输入、本机 B 快照、[A 对账](https://github.com/Amen-ai36/soff/blob/5899227e66bc8f094920bd6d3adc7814d74f63ce/docs/contributions/member-02/deployment/joint-1229/full-a-audit.json)和 [B 活动库记录](https://github.com/Amen-ai36/soff/blob/89b2c1f42909a9eea00326ddd8c445d9578c892f/docs/contributions/member-07/joint-active-db-20261229.md)均为 `e62d2fe3d737860c5d209dd373a12109a7af5ecb096e251f02d8650dbe6206fa`。B 的 1,275 对弱匹配仍待复核，不能当作已确认重复。

成员 3、8 用受限角色分别发布四类成果，记录各自的 `data_version`、批次、时间、真实/模拟数与四类分布。每组 RDS 与 CSS 公开 `work_id` 双向差集均须为空；组间不要求内部 ID 相同。旧 DBLP 或 Crossref 发布、来源摘要一致都不能替代本步。

## 成员 5、10：查询与测量

原样采用[成员 8 的 100 条字符串](https://github.com/Amen-ai36/soff/blob/89b2c1f42909a9eea00326ddd8c445d9578c892f/docs/contributions/member-08/defense-20261229/joint/queries-candidate.json)。Q001 至 Q100 对应数组下标 0 至 99。保留大小写、标点、Q081 的双空格及顺序，参数按 UTF-8 百分号编码。B 脚本对数组重新紧凑序列化，报告的 `queries_sha256` 应为 `b68faf87ecb71e778f1400affa5e9aaf367ab401cebf4d16b1963e749561d527`，不能与上表文件摘要混用。

**先校准。** 以下均按同一冻结批次运行。每个编号的题名参考数见 `calibration.title_hits`，按 NFKC、casefold、折叠空白、多词 AND 子串匹配流式计算，不是 CSS 实测总数或新的排序规则。Q001–090 各命中 31 至 89,608 条；Q001、082、083 均为 32,748。Q091–099 中文题名均无命中，不能证明中文正向召回。Q100 预期 HTTP 200、`total=0`、`items=[]`；依赖失败不得当空集。保留每条 API 实测总数及与参考值的差异说明。

| 关联编号 | 必做的联查（不另增检索词，不计入计时窗口） | 预期 |
| --- | --- | --- |
| Q001–004 | 依次用 `probes.filters` 请求 `GET /api/v1/works`，不带 `q`，类型与起止年份同时生效 | 论文 142,306、专利 8、项目 25、获奖 36；检查返回类型和年份 |
| Q082–083 | 按 `probes.homonyms` 两对 `[dblp.jsonl 行号, 作者序号]`（均从 1 起）读取 `authors[].name`，去末尾空格和四位消歧码，用共同姓名请求 `GET /api/v1/scholars?name=…` | 核对两个不同消歧码的对应学者不得仅因同名合并；缺少映射记未验证。只记录编号与核对结果，不输出人员明细 |

**再测量。** 每组固定同等资源、身份、限流与入口，核实发布版本及逐 ID 对账后，10 并发预热 30 秒，随后连续测量 300 秒。工作线程从各自下标 0–9 开始，每轮加 10 模 100。每轮按下列顺序发出只读请求：

1. `GET /api/v1/works`：`q` 取原词，第一页、20 条、默认相关性排序。核对 `data_version`、`total` 和 `items`，计时窗口内全部 100 个编号都须有成功记录。
2. `GET /api/v1/works/{work_id}`：取本组首项；空结果沿用同线程本版最近一次成功命中，无可用 ID 则记录跳过。核对详情 ID，不把上次详情算作当前词命中。
3. `GET /api/v1/statistics/distributions?dimension=type`：同版，分母和四类之和均为 1,000,069，分项与上表一致。

分别保留 P50/P95/P99、吞吐、状态码、超时、429、内容错误、跳过数与资源采样。检索/详情/统计 P95 上限分别 2/2/3 秒，服务端错误率低于 1%。记录提交号、实际命令、测量时间、限流设置、导入与恢复情况。测量缺口或版本漂移须披露，不能拼接成通过结论。

## 离线复核

在仓库根目录使用 Python 3.11 以上标准库。第一条只校验交接材料，第二条还逐文件验证并重新计算全部查询参考值。第二条中的路径是本次实测的仓库外解压目录，其他机器改为自己的受控目录。原包另用 `--zip` 指定；任一校验失败即停止。

```powershell
python -B docs/deliverables/05-implementation/freeze-v1/verify.py
python -B docs/deliverables/05-implementation/freeze-v1/verify.py --input D:/soff-joint-site-20261229/input
```

2026-12-29：元数据、原包和解压目录校验通过；缺失 JSONL、错误清单和错误压缩包均返回非零。此工具不连接 RDS/CSS、不执行 HTTP 压测。
