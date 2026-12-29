# 12 月 29 日答辩前复验 · 成员 5

仓库快照为 `main@0ea94a0`、`a@5899227`、`b@fe15064`。验收口径见[联合基线 v1.3](../../../deliverables/05-implementation/phase-1-joint-baseline.md)。提交号标识本次取得的仓库版本，线上读请求另外核对数据发布版本。

## 本轮复跑

| 项目 | 结果 | 测试环境 |
| --- | --- | --- |
| A 组构建及回归 | 构建自测 3 项、ETL 30 项、前端 27 项、服务 24 项、集成 14 项均通过，共 98 项；另通过 1 万条模拟数据演练和候选源码打包 | 本地隔离检出，Python 3.13.1、Node 22.24.0。首次使用 Node 18 时两项上传测试因缺少全局 `File` 失败，换用 CI 同主版本后复跑通过 |
| B 组回归与构建 | 本地单独复跑 ETL 247 项通过；最新 Actions 制品记录为探测脚本 3 项、ETL 247 项、API 32 项、前端 243 项，共 525 项全通过，构建产物已生成 | 本地只跑 ETL。完整结果来自 [B 分支 Actions](https://github.com/Amen-ai36/soff/actions/runs/52491479879)，两处重复的 247 项只算一次 |
| 答辩候选材料 | B 分支已上传 PPT、部署恢复说明、联合测试报告、离线演示和原始测量。按 `SHA256SUMS.txt` 校验 44 个文件，全部匹配 | [成员 8 候选材料](https://github.com/Amen-ai36/soff/tree/fe15064954e8a0ef9193ef7a197b72e370439d88/docs/contributions/member-08/defense-20261229) |
| 公网 HTTPS | 组长给出的入口 HTTP、HTTPS 首页都返回 200。HTTPS 通过客户端系统证书链和 IP 匹配，协商 TLS 1.3。检查时线上证书到期时间为北京时间 2027-01-05 06:53:40 | 17:46，从外部客户端匿名读取。证书续期定时器启用、最近检查成功，正式自动换证尚待观察 |
| A 组公网 DBLP | 目录、检索、末页、详情、DOI 精确回查及统计均返回 200。首尾页、详情、回查、统计使用同一发布版本。总数 1,000,000 条真实论文，第 200,000 页有 5 条，末条 DOI 精确回查只命中原记录 | 公网只读冒烟。RDS、CSS、源库逐 ID 对账及 OBS 远端恢复另见[成员 2 实测](https://github.com/Amen-ai36/soff/blob/5899227/docs/contributions/member-02/deployment/cloud-defense.md) |
| B 组公网探测 | 同一入口的 B 组目录、检索和类型统计均返回 404 | 验证范围限组长给出的入口；B 组历史云端 Crossref 发布、隔离环境联调及 CI 记录单独归档 |
| 定时运维 | 环境巡检、SQLite 备份、A API 健康检查、A/备份 OBS 归档、证书续期 6 项启用且最近运行成功。B 组 OBS 定时器启用，17:31 读取 SQLite 时失败，17:57 手动复跑退出 0 | ECS 实测。B 组下一次定时执行与 OBS 回读恢复尚待检查，两项各自验收 |

A 组命令在 A 组检出目录运行，`verify_a.py` 的报告输出到工作树外。

```sh
python3 -B scripts/verify_a.py --output ../a-evidence
python3 -B -m unittest discover -s service/tests -q
python3 -B -m unittest discover -s docs/contributions/member-04/implementation/integration -q
```

B 组本地执行 `python3 -B -m unittest discover -s etl_b/tests -t . -q`。两组共同清单使用 B 分支答辩材料中的 `joint/audit_pair.py` 复算，核对冒烟输入与候选清单的来源摘要。

### 共同输入的最新进度

- **统一百万 ETL 已完成。** A 组本地与 B 组 ECS 隔离 SQLite 活动库处理的是同一候选输入。两组各得到 1,000,069 条真实成果、0 条模拟成果，分为论文 1,000,000、项目 25、获奖 36、专利 8。成员 5 对比两份运行记录，输入及两组快照的来源 ID 与类型摘要一致。本轮比对使用已归档的百万运行记录。 [A 组对账](https://github.com/Amen-ai36/soff/blob/5899227/docs/contributions/member-02/deployment/joint-1229/full-a-audit.json) · [B 组活动库与对账](https://github.com/Amen-ai36/soff/blob/89b2c1f42909a9eea00326ddd8c445d9578c892f/docs/contributions/member-07/joint-active-db-20261229.md)
- **共同冒烟已复跑。** 以 A 组 `5899227` 和 B 组 `89b2c1f` 的等效 ETL 可执行代码运行 `PYTHONPATH=../b python3 -B -m scripts.joint_audit ../smoke-recheck-final`。两组各读 8 条原始逻辑记录，A 公开 6 条、B 公开 5 条。差异集中在模拟专利号校验和同 DOI 标题的 HTML 实体处理，预期仍待成员 1/6 确认。 [共同冒烟规则与记录](https://github.com/Amen-ai36/soff/tree/5899227/docs/contributions/member-02/deployment/joint-1229)
- **数据和 100 条查询已冻结。** 主线 `6fd6b17` 固定共同输入与查询字节。正式统一接口与性能验收仍需完成共同批次的 RDS/CSS 发布、逐 ID 对账和固定查询集的 10 并发 5 分钟测量。 [冻结单](https://github.com/Amen-ai36/soff/tree/6fd6b17/docs/deliverables/05-implementation/freeze-v1)
- **千并发脚本已复验。** 在本地隔离目录运行冻结清单校验与 `node --test docs/deliverables/05-implementation/capacity-1000/run.test.mjs`，Node 22.24.0 下两项通过。模拟 HTTP 服务实测首轮峰值为 1,000 个在途请求，覆盖全部 100 条查询；错版本、429 和 503 的停止检查通过。正式容量测试须在已发布共同数据的隔离回环 API 上逐档执行。 [容量工具和运行口径](https://github.com/Amen-ai36/soff/tree/6fd6b17/docs/deliverables/05-implementation/capacity-1000)

## 供组长引用的验证结论

- A 组公网可以演示百万 DBLP 论文检索、深分页及详情与统计对账。成员 4 已做 5 分钟分批读取，240/240 成功，分页与统计 P95 分别为 787.62 ms、134.05 ms。另做 30 并发单轮，30/30 成功；样本范围限两类公开读取。 [成员 4 性能记录](https://github.com/Amen-ai36/soff/blob/5899227/docs/contributions/member-04/implementation/integration/public-1229.md)
- B 组 525 项回归与构建可引用最新 Actions。认领、证明、审核和维护采用隔离环境的实测记录或离线回放。旧云端版本已有 1,006,537 条真实 Crossref 的 RDS/CSS 逐 ID 一致记录；最新受限权限部署仍需复验。百万模拟数据 30 并发两轮均成功，5 分钟容量场景在独立本机环境调宽限额后 15,438/15,438 成功，默认匿名限额场景有 429。 [成员 8 联合测试报告](https://github.com/Amen-ai36/soff/blob/fe15064954e8a0ef9193ef7a197b72e370439d88/docs/contributions/member-08/defense-20261229/02-联合测试报告.md)
- A 组已记录 OBS 远端分块恢复。B 组已记录旧 Crossref 成果的归档及独立本地库恢复，OBS 授权回读恢复仍待验证。两组当前云端数据来源和测量环境各异，正式联合对比仍须用冻结的共同数据。 [成员 2 恢复记录](https://github.com/Amen-ai36/soff/blob/5899227/docs/contributions/member-02/deployment/cloud-defense.md) · [成员 7 数据交接](https://github.com/Amen-ai36/soff/blob/fe15064954e8a0ef9193ef7a197b72e370439d88/docs/contributions/member-07/joint-data-verification-20261229.md)

## 下一轮验收

1. 组长确认演示版本、正式材料及写入功能发布窗口后，成员 4/9 提供演示入口，成员 5/10 复跑登录退出、认领材料提交、审核、门户维护和采集任务管理。现有公网仅确认上述只读流程。
2. 成员 3/8 按冻结单完成共同批次的受限角色迁移、发布和逐 ID 对账，交接两套隔离实例的本机端口与各自 API 发布版本。成员 5/10 先跑 10 并发统一验收，再按容量包的 10、50、100、250、500、750、1,000 档位执行容量测试，保留搜索、详情、统计、资源和回退证据。
3. B 组 OBS 复查下一次定时运行，待指定恢复身份具备对应归档的读取权限后，在独立目录完成回读恢复。CES 告警送达仍需从当前通知主题确认接收状态并留一次投递记录。
