# 成员 5：需求调研与需求建模资料交接

整理日期：2026-10-11～12　整理人：王悠然

本目录供成员 10 交叉检查、成员 1/6 汇编，引用两个小组的现有贡献，不形成两套 A/B 正式成果。公共 SRS、SPEC、业务状态及验收阈值仍由成员 1/6 确认。未修改其他成员文件和根目录规则。

## 直接使用

- **历史交付入口：[12 月 20 日环境交付](implementation/20261220-environment-handoff.md)**：记录首次 ECS 交接、巡检与备份安装；当前状态以最新核验记录为准
- **最新答辩前复验：[12 月 29 日复验](implementation/20261229-defense-recheck.md)**，含 A/B 回归、公开演示、定时归档及可引用的答辩数据
- [12 月 27 日部署复核](implementation/20261225-final-deployment-verification.md#8-12-月-27-日复核)，含 RDS/CSS 连通性和 SQLite 隔离恢复

- [PPT内容与分页交接](slides/PPT内容与分页交接.md)：14页内容、来源与交接提示词；不制作PPT，不规定审美
- [讲稿与问答](slides/讲稿与问答.md)：对应内容提纲的时间、可核查结论和问题准备
- [证据索引](research/证据索引.md)与[来源清单](references/sources.json)：固定提交版本，可从 GitHub 打开原文
- [全局需求追踪表](requirements/需求追踪表.csv)：R01～R15，不另造一套全局编号
- [规范评审记录](review/规范评审记录.md)、[图表目录](models/图表目录.md)
- [提交清单与时间](handoff/提交清单与时间.md)、[修改说明与版本记录](review/修改说明与版本记录.csv)、[AI使用声明](handoff/AI使用声明.md)
- [交接核查记录](handoff/交接核查记录.md)：检查范围、结果及不能代替人工审批的限制
- [当前主线集成就绪核验](implementation/20261210-current-integration-readiness.md)：统一构件设计归档的实际复跑结果、已修复路径与未完成边界
- [一期服务器部署核验](implementation/20261218-phase-1-server-verification.md)：已购 ECS 上 A 组现有阶段一 API 的实际状态、已验证边界与后续部署清单
- [阶段一运维脚本与运行说明](implementation/ops/README.md)：可回滚发布、周期健康检查及实际执行命令；不含任何凭据
- [阶段一测试协调包](implementation/20261218-test-coordination-kit.md)：已执行冒烟、A/B 统一记录字段、责任分界和当前阻塞项
- [发布、回滚与巡检执行记录](implementation/20261218-release-and-healthcheck-execution.md)：已实际完成的 systemd 巡检和无业务变更的 release/rollback 演练

## 交接前必须知道

1. main 已有统一调研报告 MD/Word v0.2，待成员1/6复核及最终Word逐页检查；a 已有成员1总体需求/用例与SVG，b已有成员6展示及Word贡献稿。它们仍是工作稿，不等于完整SRS/SPEC或CodeArts交付
2. 已有认领活动/状态图是成员 8 的 PlantUML 提案，保留原文来源。老师要求 CodeArts Modeling 模型与导出图，仍须责任人在平台完成并替换展示参考图
3. 真实科研人员/管理员访谈、正式评审和 10,000 条数据测试没有仓库证据，不填写虚构记录

## 工作分支

基于 `a@c7816d93ee39ef74e698124cccacf7cf7bf2fcb1`。B 组材料引用 `b@4993e0198ab29ceab89891973d39b680bb5c69b3`，公共材料取自 `main@30f7d084c46c08c2e27e8374bc2167899d8d6a44`。仅新增本目录，交叉审阅后可将该目录合入 `a`，公共正式版本由成员 1/6 合入 `main`。

新材料的[岗位编号对照](requirements/岗位编号对照.md)保留各作者编号，不擅自统一公共契约。main报告第6.2节Q9仍有63.34%的舍入误差，本包按19/30=63.33%展示，提请1/6同步修正。main原先“成员5未上传”的状态可在收到本分支后增量更新。
