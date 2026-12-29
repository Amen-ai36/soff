# 成员 10 · 实现与发布验证

本目录供 §5.6 和 §5.7 的构建、测试、CodeArts 与交接复核使用。统一阶段材料在[第 17 周交付入口](../../../deliverables/06-defense/README.md)。

## 本机复现

准备 Python 3.11+、满足前端构建要求的 Node/npm、Git，以及 `b` 的独立检出目录。测试夹具含固定摘要，Windows 检出用 `core.autocrlf=false`。若已用会转换换行的方式检出，请重新以 Git 原始字节准备独立测试副本。

从 B 组 `frontend` 目录运行 `npm ci`。然后在本仓库根目录，用 [verify_b.py](verify_b.py) 指向 B 组检出目录和新的结果目录。以下为本轮实际使用的参数形式，两个位置参数分别为 B 组有 Git 元数据的工作副本和未创建的结果目录。

```text
python -B docs/contributions/member-10/implementation/verify_b.py B_CHECKOUT NEW_OUTPUT_DIRECTORY
```

输入 `--integration` 时还需要后端 `backend_b/requirements.txt`、`coverage` 与 `jsonschema`，以及专用测试 PostgreSQL、回环 Elasticsearch 7.10.2，注入 `SOFF_TEST_DATABASE_URL`、`SOFF_TEST_ES_PORT`、`SOFF_OPENAPI`。从 `f635e0c` 开始，在专用本机一次性 PostgreSQL 集群额外设置 `SOFF_TEST_CREATE_ROLES=1`，启用独立角色测试。测试会在专用资源上建立临时 schema、角色和索引并清理。该模式缺少配置或有测试跳过时拒绝归档成功状态。

## CodeArts 可执行入口

1. 成员 6 确认 `b` 目标提交。经审阅后把本目录的 `verify_b.py` 放到 B 构建资源中。选支持 Python 和 Node 的运行环境，确保工作目录是仓库根。代码检出保持 LF 字节，先进入 `frontend` 执行 `npm ci`，再回到仓库根。
2. CodeArts Build 的“执行 Shell 命令”步骤调用 `python -B docs/contributions/member-10/implementation/verify_b.py . "$PWD/b-verification"`，每次使用新的输出目录。绑定归档 `summary.json`、步骤日志和 `soff-b-frontend.zip`。若执行机配有集成依赖和隔离服务，追加 `--integration`，归档覆盖率日志。命令非零即停止后续发布。
3. CodeArts Pipeline 引用该构建任务，关联测试环境部署阶段和正式发布审批。用[部署说明](../../../deliverables/06-defense/deployment-runbook.md)跟进。首次发布后记录运行号、提交、运行环境、各阶段时间戳、实际访问入口和回退点。

脚本基础与集成模式均在 Windows 的 B 候选上实际通过。最新 `f635e0c` 在隔离 PostgreSQL 17.8 和 Elasticsearch OSS 7.10.2 通过 30 项后端、0 跳过。北京四 `SOFF B组验收` 项目已创建，构建模板页面确认进入，实际运行仍待完成。 [CodeArts 官方构建步骤说明](https://support.huaweicloud.com/usermanual-codeci/codeci_ug_0033.html)

## 交叉复核与人工交接

- [A/B 功能矩阵与第 5.6 阶段复核](../../../deliverables/05-implementation/implementation-review.md)
- [统一测试报告与证据](../../../deliverables/06-defense/final-test-report.md)
- [固定提交、同源夹具和包哈希](verification-evidence.json)
- [双模型使用、提示资产及人工修正状态](../../../deliverables/06-defense/model-comparison-and-integration.md)
- [发布验证规范](SPEC-M10-VERIFY-B-001.md)

需要人工确认的项目为成员 5 对测试和部署材料的交叉复核，成员 1、6 对主版本和公共差异的合签，以及各代码作者的人工审阅与修正记录。真实答辩与课程平台提交按团队授权完成。

### 根项目说明交叉核查

[AGENTS.md](../../../../AGENTS.md) 和 [AGENT.md](../../../../AGENT.md) 的数据流、同契约和分支约束仍适用。根 [README.md](../../../../README.md) 和两个入口的“技术栈尚未确定、没有可验证命令”描述早于候选实现。依据 §6 的全员核查责任，将本轮跑通的 A 验证器、B 验证器及各自环境版本交成员 1、6 汇编。正式统一启动命令随最终提交和部署形态确定。
