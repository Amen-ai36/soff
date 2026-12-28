# 成员三全阶段交付入口（A组）

日期：2026-11-17；分支：`a`。本目录汇总成员三从需求调研到构件设计的个人供稿，供统一课程交付物汇编。个人供稿不是第二套正式课程报告；公共实体、API、数据库语义和验收标准仍以 main 的联合材料及成员 1/6 共同确认结果为准。

## 五个阶段

| 阶段 | 入口 | 当前交付状态 | 可执行核验 |
| --- | --- | --- | --- |
| 需求调研 | [research/成员3需求调研报告.md](research/成员3需求调研报告.md)、[证据记录](research/证据记录与复核事项.md) | 证据、平台观察、限制和需求推导已整理；真人复核待实际完成 | 静态链接与证据边界人工检查 |
| 需求建模 | [requirements/README.md](requirements/README.md) | SRS贡献、8个用例、接口约束、4个SPEC、24项验收、认领图和追踪表已完成 | `python docs/contributions/member-03/requirements/diagrams/build_activity_preview.py`；阅读 [validation-report](requirements/validation-report.md) |
| 需求分析 | [analysis/README.md](analysis/README.md) | 核心类模型、5张分析图、业务交互和统一汇编草稿已完成；已更新成员二/四交接状态 | `python docs/contributions/member-03/analysis/validate.py` |
| 架构设计 | [architecture/README.md](architecture/README.md) | 存储/业务、检索/统计/发布、ADR输入、容量与交接已完成 | 见构件验证报告中的架构引用检查 |
| 构件设计 | [component-design/README.md](component-design/README.md) | SPEC、E-R、候选表/约束、ES映射、18个API操作、异步端口、追踪和修正记录已完成 | `python docs/contributions/member-03/component-design/validate.py` |

## 统一核验结果

2026-12-28，A 组已上线 100 万条 DBLP 论文的 RDS/CSS 读取服务。见[正式版本、分页修复和回退实测](implementation/20261228-cloud-verification.md)、[首次切换](implementation/20261227-cloud-cutover.md)和[早期 OpenAlex 样本联调](implementation/real-backend-integration-evidence.md)。

2026-11-17 复核本入口时：需求建模活动图脚本可执行；需求分析静态校验通过（16条需求、24项验收、5张SVG图）；构件设计静态与 SQLite 设计试验通过（25个试验、18个候选API操作、12项固定Git来源）。详细数字以各阶段报告为准。

## 仍需他人完成的事项

- 成员 3 本人、成员 8 交叉复核，以及成员 1/6 对公共契约、字段、状态和范围的共同确认。
- 成员 4/9 核对 ELB 与 HTTPS，成员 5/10 组织同环境并发、性能及跨实例恢复验证。
- CodeArts 原生图工程、统一 PPT 汇编和课程平台提交。

这些是协作审批或系统实现事项，不把已有个人文档标成未完成；本入口也不代签或虚构运行结果。
