# 模型 A 使用记录

## 2026-12-28 · 成员 2 云端百万成果对账

- 恢复后移除两条临时授权记录，两次复测确认 ECS 已恢复只写权限。

- Codex（GPT-6）。按用户转达的云资源交接与最终答辩要求，承接 SPEC-M2-REAL-001 和 SPEC-M3-CLOUD-001。基于 A 组 e8efb23，核查成员 3 已切换的版本，使用只读身份，未改写云端业务数据。
- 新增 scripts/audit_dblp.py 和[云端对账记录](../../contributions/member-02/deployment/cloud-defense.md)。先核对 100 条，再核对 500 批共 100 万条，本地独立计算的 ID 摘要一致。脚本增加原始摘要断言后复跑 100 条。ECS 5 项部署测试和本地 12 项相关测试通过。
- 使用组长补充的 ELB 地址验证公网转发。第二轮按四档复核百万条，耗时 219.42 秒。新增 scripts/archive_dblp.py 和 service/tests/test_dblp_archive.py，写入 84 个分块及清单，从本地分块恢复后核对独立库。完整 ETL 和服务测试共 52 项通过。
- 在用户批准的版本目录限时只读授权下，运行 scripts/archive_dblp.py 的下载模式及 scripts/check_real.py，远端恢复后 100 万条真实论文、摘要、全文索引和 HTTP 结果均验证通过。ELB 验证覆盖 HTTP 转发，末页反向查询方案已做只读核对。尚无人工审阅记录。

## 2026-12-25 · 成员 2 百万真实论文

- Codex（GPT-6），任务 SPEC-M2-REAL-001，承接 SPEC-M2-ETL-HANDOFF-001。用户转达组长要求，将最终答辩数据规模提高至百万，验证 A 组数据链路及真实数据质量。
- 新增 etl/real.py、004_real.sql、real_catalog.py、etl/tests/test_real.py 和 scripts 下的 check_real、demo_real。service/domain.py 增加独立库读取，保留原范围的查询。服务测试遇到 Windows 套接字关闭异常，修正 test_member3_http.py 的清理顺序后全通过。
- 执行 python -B scripts/verify_a.py、python -B -m unittest discover -s service/tests 及百万库 HTTP 对账。30 项 ETL、10 项服务测试通过。独立实测结果见[验收记录](../../contributions/member-02/deployment/real-million.md)。未进行云端百万级验收。人工审阅记录由实际审阅者填写。

## 2026-12-23 · 成员 2 部署与采集联调

- 使用 Codex（GPT-6）按组长部署分工完成成员 2 的 A 组工作。以 `main@09e82c1` 的 SPEC-DEPLOY-ETL-001 为依据，从 `a@4e2d054` 创建 `member-02/deployment-etl-20261223`。
- `etl/deployment.py` 与 `002_deployment.sql` 适配停止、续跑、重试及请求幂等。`etl/cloud.py` 与 `003_postgres.sql` 提供冻结输入核验、OBS 归档及 RDS/CSS 发布入口。配置样例不含凭据。`scripts/verify_a.py` 将迁移与配置样例纳入候选包。
- 执行 `python -B scripts/verify_a.py`、ECS 上的 28 项 ETL 测试、`etl.cloud check` 和 `archive`。实测输入 8 条、有效 7 条、唯一成果 6 条。OBS 成功写入 12 个归档对象。PostgreSQL 事务仅在本地 PGlite 验证，CSS 以模拟响应测试，未切换线上版本。
- [执行记录、容量测试与接入条件](../../contributions/member-02/deployment/README.md)列出复现命令和范围。统一输入计数口径与云端权限由项目负责人协调。

## 2026-12-07 · 成员 2 实现交接与百万条恢复

- 模型为 Codex（GPT-6）。用户要求补齐成员 2 的实现交付，按 DATA-001、002、005、006 和 [SPEC-M2-ETL-HANDOFF-001](../../contributions/member-02/component-design/SPEC-M2-ETL-HANDOFF-001.md) 完成来源接入、管理接口、索引读取端口和恢复实测。
- `etl/acceptance.py` 冻结 OpenAlex、DBLP、NSF、EPO 和 Nobel Prize API 的获准字段。DBLP 原搜索接口返回 HTML，改用发布方提供的 SPARQL 并在连接失败时退避一次。诺贝尔奖数据存在日期与奖项年冲突，按奖项年记录年精度。真实清单共 219 条，离线重跑后 HTTP 统计和检索通过。[运行及许可记录](../../../etl/README.md#四类成果统一验收集)
- `etl/management.py`、`service/etl_admin.py` 提供清单选择和任务管理 HTTP 接口。`etl/index_feed.py` 提供出站分页、稳定事件 ID 和当前可展示文档读取。测试验证权限、异步停止恢复、撤回、重复投递及集合对账。23 项 ETL 与 8 项后端测试通过。
- 在第 500 批停止并重新打开 SQLite，从 500,000 检查点续跑，最后成功发布 100 万条模拟记录。阶段用时 36.608 秒和 347.538 秒，累计 1000 批。页面和 Elasticsearch 服务联调、百万级查询与统计验收由对应岗位承接。人工代码审阅以实际审阅记录为准。

## 2026-12-07 · 成员 2 数据接入与 HTTP 联调

- 模型为 Codex（GPT-6）。按用户要求核对主分支的新阶段分工。依据 `main@75e4562` 的实现计划、`a@50a678b` 的现有候选和 SPEC-DATA-001～006，在 A 组分支补齐数据接入与后端交接。
- 增加 OpenAlex 论文及 NSF 科研项目样本导入、机构别名冲突治理和 ETL 快照只读接口。复现并消除 HTTP 工作线程复用 SQLite 连接的问题。联调使用成员 3 现有的检索和统计路由。[ETL 运行说明](../../../etl/README.md)
- 21 项 ETL 测试与 7 项后端测试通过。验证旧规则任务续跑、样例导入、版本切换、撤回和重放，另实测 OpenAlex 论文、NSF 科研项目各 3 条本地导入。人工代码审阅、页面和 Elasticsearch 联调待执行。
- `python -B -m etl.tests.benchmark --rows 1000000` 在本地发布 100 万条模拟论文，真实成果为 0 条。ETL 与快照发布用时 497.577 秒，1000 个批次。运行环境、数据口径和库文件体积见 [ETL 容量记录](../../../etl/README.md#验证)。

## 2026-12-07 · M3-IMPLEMENTATION-01

- 远端：拉取 `origin/a` 到 `a537ae1`，本地未推送提交先变基保留；当前 A 组已有成员二 ETL 和成员四前端候选，成员三此前没有后端运行代码。
- 产物：新增 `service/` 标准库后端候选，复用 ETL 发布快照，提供公开成果检索/分页排序、基础统计、会话认证、认领申请和管理员审核；新增启动说明与单元测试。
- 依据：SPEC-M3-AUTH/SEARCH/CLAIM/STATS、成员三构件设计和 ETL 的 `etl_snapshot_entry` / `etl_published` 结构。没有修改公共 API 文档或 ETL 公共语义。
- 验证：`python -m unittest discover -s service/tests -v` 与 `python -m unittest discover -s etl/tests -v` 均通过；后者 15 项，前者 5 项。真实 ES、生产并发、CSRF、百万规模和端到端部署仍需后续联调。
- 人工审查：本轮为成员三代码候选，公共契约和实现框架仍待团队评审；未推送远端。

## 2026-11-26 · 成员 2 功能实现

- 模型为 Codex（GPT-6.2 Sol）。用户在确认 §5.6 的成员 2 分工后授权开始实现，先跑通四类样例，再验证停止、恢复、重试和增量。
- 对应 SPEC-DATA-001～006。基于 `a@e734679`，添加冻结文件导入、清洗及身份匹配、SQLite 批次事务、版本化公开投影与质量报告。[ETL 运行说明](../../../etl/README.md)
- 实际运行四类夹具的命令行流程和 15 项自动化测试，完成 1 万和 10 万条模拟导入。验证覆盖已提交批次恢复、故障回滚与当前字段许可。人工代码复核及与成员 3 的正式存储和 Elasticsearch 联调待执行。
## 2026-12-01 · M4-IMPLEMENTATION-01

- 模型：Codex（GPT-6.2-sol）。
- 任务：补齐成员 4 A 组前端实现并提交到分支 `a`，依据 `SPEC-M4-FRONTEND-001`。
- 产物：`docs/contributions/member-04/implementation/`，包含实现 SPEC、原生 HTML/CSS/ES module 前端、合成数据提供者、状态与隐私边界纯函数、合作关系候选视图和 Node 内置测试。
- 人工审查与修正：保持模拟模式提示，写操作只更新浏览器内存，不接收证明材料或私有联系方式，不新增公共 API、数据库字段、业务状态或依赖版本。合作关系只使用公开模拟成果和规范学者 ID，并提供文本表格替代。
- 验证：`npm test` 通过 7 个测试；`node --check src/app.js src/data.js src/domain.js` 通过；使用 `python -m http.server 4174` 后检查入口、脚本、样式和模块均返回 HTTP 200。真实 API、真实用户测试、屏幕阅读器运行走查和课程验收仍待对应负责人完成。

## 2026-11-16 · M2-COMP-01

- 模型为 Codex（GPT-6）。用户委托完成成员 2 下一阶段的工作，并指示先完成 UML 以外的部分。
- 依据《双组并行开发与合并方案》§5.5、SPEC-DATA-001～006、方案 A ETL 架构及成员 3 的内部异步端口。
- 产物为[数据采集与 ETL 构件设计](../../contributions/member-02/component-design/README.md)，包含接入调度、清洗消歧、增量发布、质量规则和 ETL-01～10 验收设计。
- 静态核对通过，覆盖 6 项 SPEC、10 个验收场景编号和既有 UML 图片及 XML。运行 `python docs/contributions/member-02/analysis/validate.py`，既有分析材料校验通过。验收场景将在实现阶段执行。
- 2026-11-17 在华为云 CodeArts 完成 M2-COMP-01 顺序图，使用工具面板的生命线、消息及回复模板。重新打开后逐一核对 5 条生命线、14 条消息的名称、类型、起点和终点。文档收录[图形区域 PNG](../../contributions/member-02/component-design/diagrams/M2-COMP-01-codearts.png)及[导出 XML](../../contributions/member-02/component-design/diagrams/M2-COMP-01-codearts.xml)。

## 2026-11-11 · M3-ARCH-01 / M3-COMP-01

- 模型：Codex（GPT-6系列；精确部署版本未提供，不编造小版本）。岗位：A组成员三。
- 提示：[M3-ARCH-COMP-20261111](prompts/M3-ARCH-COMP-20261111.md)；用户要求拉取远端、判断阶段、再做两个阶段，先列任务、逐项完成并检验，期间指示“继续”。
- 依据：SPEC-M3-AUTH/SEARCH/CLAIM/STATS；本轮先编制 SPEC-M3-DESIGN-001，再建立候选SQL/JSON与验证脚本。固定a@87724d1、main@982ddca、b@6f3c8fb，需求分析复核已完成，按百万公开规范成果目标设计。
- 产物：[成员三架构供稿](../../contributions/member-03/architecture/README.md)、[构件供稿](../../contributions/member-03/component-design/README.md)：存储/业务/检索统计/一致性、三项ADR输入、E-R、表索引、ES映射、18操作OpenAPI候选、内部异步端口、16需求追踪及验证。没有修改公共契约、根团队规则或业务代码。
- 实际检验：`python docs/contributions/member-03/component-design/validate.py`，25个SQLite单连接设计试验通过，静态核查18操作、16需求、24项AC定义映射、4张图源和12项固定Git来源；`python docs/contributions/member-03/analysis/validate.py`原分析静态检查通过；`git diff --check`通过。新增未跟踪文本也由脚本检查尾随空白。最终精确计数以[验证报告](../../contributions/member-03/component-design/validation-report.md)为准。
- AI自检修正：[真实失败与修正](../../contributions/member-03/component-design/self-review-corrections.md)，先保留复现断言，修复历史关系可变、已发布快照可解冻、SQLite文本主键允许null三个问题；原失败摘要保留。不是“人工修正”证据。
- 人工审查：成员三本人审阅、成员八交叉复核和成员一/六共同确认尚未实际发生，不代签。公共字段、路径、状态及数据库引擎仍为候选。
- 限制：没有真实HTTP、官方OpenAPI验证器、ES集群、生产数据库并发、百万容量、CodeArts原生工程或云部署验证。无Git提交/远端推送、采购、真实认领、对他人发消息或课程平台提交。

## 2026-11-11 · M4-ARCH-UI-09-11

- 模型：Codex（GPT-5）。
- 提示：以成员 4 身份完成第 9～11 周工作，承接《双组并行开发与合并方案》§5.4～§5.5，提交到分支 `a`。
- 输入：成员 4 第 7～8 周页面交互/状态/异常材料；成员 1 的 A 组架构与构件边界、成员 3 的认证/检索/认领/统计 SPEC，以及根目录协作规则。
- 产物：`docs/contributions/member-04/architecture/` 的展现层架构、前后端通信、页面模块/创新接入、追踪交接；`docs/contributions/member-04/component-design/` 的信息架构、视觉规范、页面设计、交互状态、创新 UI 和评审交接；更新成员 4 总入口。
- 人工审阅与修正：保留“候选/待共同确认”状态；未新增公共 API、字段、业务枚举、数据库语义或前端代码，创新功能仅按 UI 接入边界描述。
- 验证：检查相对链接、Mermaid 围栏、需求编号引用、公共契约关键词和 `git diff --check`；未执行构建、端到端、性能或真实用户测试，因为仓库尚未确定技术栈和可运行前端。

## 2026-11-11 · M4-COMPONENT-10-12

- 模型：Codex（GPT-5）。
- 提示：在上一轮成员 4 第 9～11 周架构/UI 供稿基础上完成第 10～12 周构件设计收尾，提交到分支 `a`。
- 产物：新增 `component-design/07-validation-report.md` 和 `08-ppt-materials.md`；更新构件设计 README、成员 4 总入口和本记录。
- 人工审阅与修正：将第 12 周范围限定为静态验证、PPT 交接和实现待办；保留真实用户测试、前端构建、公共契约和创新选择为待确认事项。
- 验证：执行相对链接、代码围栏、UI4 编号和 `git diff --check` 检查；未执行构建、端到端或无障碍运行测试，因为仓库仍未确定前端技术栈。

## 2026-11-17 · M4-REVIEW-CORRECTION

- 模型：Codex（GPT-5）。
- 提示：检查成员 4 第 12 周前工作并继续补齐第 12 周前所有任务，提交到分支 `a`。
- 产物：新增 P03、P05、P06、P09～P12 页面状态原型源文件、7 张 PNG 导出证据、页面状态覆盖说明和架构设计 PPT 页稿；更新线框索引、视觉令牌、响应式基线、验证报告、PPT 图源路径、架构追踪引用和成员 4 入口。
- 人工审阅与修正：将原先“只有页面映射”的覆盖声明改为实际 PNG 证据；保留候选令牌、静态渲染和待共同确认边界，未声称完成前端、真实用户测试或公共契约冻结。
- 验证：重新导出页面状态 PNG，检查图片尺寸、相对链接、代码围栏、`git diff --check` 和分支 `a` 的远端提交；运行时无障碍、对比度和端到端验证仍待实现阶段。

## 2026-11-05 · M2-ARCH-01

- 模型：Codex（GPT-6）。
- 提示：“你做一下这个架构设计吧。”范围承接《双组并行开发与合并方案》§5.4 的成员 2 职责。用户要求先查看本地交付，再决定是否提交 PR。
- 约束来源：SPEC-DATA-001～006、M2-AN-01～04、统一需求分析及成员 7 分析材料。
- 产物：[数据采集与 ETL 架构设计](../../contributions/member-02/architecture/01-data-pipeline-architecture.md)和[架构决策依据](../../contributions/member-02/architecture/02-architecture-decision-inputs.md)。正文包含架构图、事务边界、双水位、投影发布、容量目标和验收场景。
- 人工审阅与修正：交付本地审阅版本。人工改动以实际记录为准。
- 图表：按用户要求，在华为云 CodeArts Modeling 中创建 M2-ARCH-01，使用原生 UML 组件和依赖连线。保存并刷新后核对 14 个构件、16 条依赖，将画布截图嵌入正文。
- 模型文件：从已保存的 CodeArts 图导出架构图和 4 张顺序图的 XML，与已有采集任务状态机 XML 一起按图归档。
- 验证：静态检查覆盖架构文档的本地引用、6 项 SPEC 和截图文件。运行 `python docs/contributions/member-02/analysis/validate.py`，原分析材料校验通过，包含 28 条追踪记录及 4 张 PNG。运行容量和性能将在实现阶段实测。

## 2026-12-03 · 成员5构建测试与候选制品

- 任务/SPEC：SPEC-M5-VERIFY-A-001
- 模型工具：Codex（未取得更细服务版本，不冒称CodeArts模型）
- 提示记录：`prompts/member05-verify-a-20261203.md`
- 变更：`scripts/verify_a.py`、其保护旧证据/失败退出测试、面向a分支的GitHub工作流与成员5实现说明/摘要
- 验证：15项ETL原测试、7项Node原测试、3项编排保护测试；3个ETL模块覆盖率82.95%、93.64%、93.50%；CLI停止恢复/增量/重放/负向退出，1万条模拟导入，静态HTTP与制品解压校验
- 事实边界：前端与ETL尚未联调真实后端，CodeArts与云端部署未执行；人工业务审查/签字待组员完成
- AI迭代自检修正不计入老师要求的人工修正案例；原始结果与浏览器记录由成员5课程目录保留，精简结果随PR交付

## 2026-12-20 · M4-IMPLEMENTATION-02

- 使用 Codex（GPT-6），依据 SPEC-M4-FRONTEND-001、002。提示摘要为检查并补齐成员 4 的前端与私有部署，参照其他成员现有实现，保留现有服务。敏感输入不归档。
- 修改 member-04/implementation 下的页面、HTTP 客户端、测试、联调适配和部署说明。先用浏览器复现翻页重置，再区分重新检索和翻页。审核按钮改为读取提交按钮，取消编辑不提交表单。首次打包发现遗漏 ETL SQL，补入后部署验证通过。
- 自动验证含 14 项前端单测、5 项交互回归、10 个公开响应结构、独立测试库端到端、A 组构建和后端测试。命令、限制及截图见[成员 4 交接](../../contributions/member-04/implementation/integration/verification.md)。
- 人工审查、创新确认、真实材料处理和正式容量验收仍待团队完成。上述纠错为工具执行记录，不代签人工复核。

## 2026-12-22 · M4-IMPLEMENTATION-03

- Codex（GPT-6）依据 SPEC-M4-003 修复仅恢复 SQLite 后业务记录缺失，补成员 4 前端、测试和部署交接。任务摘要为独立完成当前可做的成员 4 工作，通过测试后推送 a 并发布。
- 先重现缺少授权与资料，再增加演示库 SQL 迁移、失败恢复、同批任务核对、真实成果只读分页、正式客户端证明处理、门户懒加载和合作图谱。提取持久化函数时单测发现请求键引用错误，改为从已验证请求取值。
- 自动验证、成员 5 备份脚本隔离恢复和限制见[12 月 22 日记录](../../contributions/member-04/implementation/integration/recovery-1222.md)。未代签人工复核或云端验收，未上传真实证明或发布个人资料。

## 2026-12-22 · M4-VERIFICATION-04

- Codex（GPT-6）依据 SPEC-M4-003、004 复核云端备份与可独立执行的前端验证。仅更新成员 4 的 performance.mjs、SPEC、恢复交接及此记录。
- 复核时发现旧记录中待安排的 OBS 定时上传已在运行。核对两库隔离恢复和回执，将远端回读 403 单列为待办。浏览器检查改用总数文案匹配，避免版本号包含相同数字时误判。
- 18 项前端单测、6 项恢复测试、10 个响应样本、8 个移动页面和四档合成数据检查通过。命令与限制见[复核记录](../../contributions/member-04/implementation/integration/recovery-1222.md)。人工复核和云端恢复由团队确认。

## 2026-12-24 · M4-VERIFICATION-05

- Codex（GPT-6）按 SPEC-M4-005 将成员 4 答辩容量目标改为百万条。增加跳页、ETL 快照只读演示、验证脚本、部署单元和交接资料。保留真实接口及原始统计。
- 复现默认接入真实接口后静态测试返回 404，仅临时测试站注入模拟配置。前端 18 项、恢复 6 项、快照 3 项、静态交互、A 组构建和两端浏览器检查均通过。
- 复现与限制见[百万条验证记录](../../contributions/member-04/implementation/integration/million-1224.md)。人工复核、真实百万验收和正式容量测试仍待团队完成。

## 2026-12-24 · M4-DEFENSE-06

- Codex（GPT-6）按 SPEC-M4-006 复查并完成成员 4 的前端整合、创新候选、答辩演示与私有发布。修改该成员的客户端、样式、测试、打包、联调适配和演示资料。
- 复现筛选参数遗漏、字段映射不一致、真实样本范围错误，先补测试再修复。通过真实服务隔离测试发现新建任务为 DRAFT，补上启动操作。新增共同词推荐、可核对的合作路径和统一导航。
- 22 项前端、6 项恢复、3 项容量库、10 项服务测试通过。其余浏览器核对、命令、限制和待人工确认项见[答辩走查](../../contributions/member-04/implementation/integration/defense-1224.md)。未代签验收，未提交数据库和登录凭据。

## 2026-12-28 · M4-CLOUD-07

- Codex（GPT-6）依据 SPEC-M4-007，承接新增 ELB、RDS、CSS 的成员 4 真实前端联调。只使用 A 组已有接口和私有转发，未在仓库记录连接参数。
- 复现只读门户仍显示申请、翻页未绑定版本及跨版本结果混用，添加版本测试和浏览器复核。更新成员 4 的客户端、私有打包配置、导航和测试。保留模拟库及 OpenAlex 入口。
- 自动测试、范围与限制见[云端复核](../../contributions/member-04/implementation/integration/cloud-1228.md)。HTTPS、跨机恢复、人工审核及联合验收仍待团队确认。

## 2026-12-23 · M3-IMPLEMENTATION-05

- Codex（GPT-6）依据现有 `SPEC-M3-DESIGN-001` 和成员三阶段任务矩阵，拉取 `a` 分支后补齐成果详情读取和会话撤销的 HTTP 实现。
- 修改 `service/domain.py`、`service/api.py`、`service/README.md`，新增 `service/tests/test_member3_http.py`，覆盖详情公开投影、未知成果 404、登录登出和会话撤销后的 401。
- `python -B -m unittest discover -s service/tests -v` 10 项通过，成员三分析验证和构件设计验证通过，`git diff --check` 通过。门户持久化、真实 ES、生产并发和百万规模仍需对应岗位及联合验收。

## 2026-12-23 · M3-REAL-INTEGRATION-06

- 根据组长反馈补做真实证据。使用 ECS 上的 `etl.openalex` 访问 OpenAlex 公共 API，限制 3 条并保存 manifest 与 JSONL 哈希。
- 真实导入任务在 ECS 成功完成，`real_public_count=3`、`simulated_count=0`、失败数为 0。远端 API 的健康、检索、详情、统计和未登录认领边界均已复核。
- 新增 `docs/contributions/member-03/implementation/real-backend-integration-evidence.md`。前端成员四的 Cookie/CSRF 公共客户端与成员三 Bearer 候选接口仍有契约差异，记录明确保留该联调缺口，没有把页面模拟模式写成完成。

## 2026-12-23 · M3-REAL-RECHECK-07

- 复核发现真实 OpenAlex 数据先前只在 `/tmp` 独立数据库，在线服务和前端仍主要使用模拟路径，原记录不能证明完整联调。
- 修正服务 API 支持显式 `scope`，将 3 条真实 OpenAlex 论文导入 ECS 正在服务的 `/var/lib/softwork-a/soff.sqlite3` 的 `openalex-sample` 范围。
- 前端新增 `real.js` 并将核心成果目录、详情和统计切换到真实同源 API。ECS Nginx `127.0.0.1:18080` 访问页面并代理 `/api/v1`，同源检查返回 3 条真实记录。未接入页面明确报错，未伪装成功。

## 2026-12-23 · M3-FULL-REAL-FLOWS-08

- 继续补齐真实后端剩余路径。新增持久化门户、我的认领、管理员审核、门户资料更新、同源采集任务别名和运行时管理员账号初始化。
- ECS 验收通过管理员登录、创建认领、查询认领、批准认领、更新门户资料、任务列表，以及真实 OpenAlex 范围的检索、详情和统计。
- 合作图谱接口返回真实空图，因为当前 OpenAlex 展示白名单没有作者关系字段。没有用模拟作者或合作边填充真实页面。

## 2026-12-26 至 28 · M3-DBLP-CLOUD-09（补记）

- 先前线程记录的模型为 Codex（gpt-6.3-astra）。提示词摘要为拉取 A 组前置工作，继续完成真实学者、合作图和新增 RDS、CSS 资源接入。依据 SPEC-M3-DBLP-001 和 SPEC-M3-CLOUD-001。
- `2140a08` 增加 `scripts/index_scholars.py`、迁移 005/006、学者和门户读取、授权校验、前端真实数据适配和测试。`903d250` 增加迁移 007、`scripts/publish_dblp.py`、`service/cloud.py`、API 云读取与测试。文件清单以两次提交为准。
- 续办时复跑 `python -B -m unittest discover -s service/tests -v`，合并版本 19 项通过。核对真实发布记录和只读权限，发现百万条末页仍可返回 503，修复见下一条。没有收到人工审查或修正记录。

## 2026-12-28 · M3-CLOUD-10

- Codex（GPT-6），提示词 M3-CLOUD-10「做完这个线程没做完的事儿」。依据 SPEC-M3-CLOUD-001、SPEC-M3-SEARCH 和 SPEC-M3-DBLP-001。
- 在 `docs/contributions/member-03/implementation/check_cloud.py` 新增只读验收。实测第 200,000 页返回 503，先在 `service/tests/test_cloud.py` 新增两个测试并复现 3 个失败断言，再调整 `service/cloud.py`，用年份索引定位本页 ID 并从较近一端读取。AI 自检包含过滤后总数、升降序、末页不足一页和越界场景。
- `python -B -m unittest service.tests.test_cloud` 7 项通过，后端共 21 项通过。`python -B scripts/verify_a.py --output` 指定独立临时目录执行通过。ECS 隔离对照 8 组分页通过，正式切换后同源和公网检查通过。详见[实测与复跑步骤](../../contributions/member-03/implementation/20261228-cloud-verification.md)。
- 人工复核待成员 3 和交叉复核人完成，建议重点检查反向读取时的同年 ID 顺序和版本一致性。未代签人工修正。ELB、浏览器公网直连与跨实例恢复尚未验证。

## 2026-12-28 · M4-CLOUD-HTTPS-008

- Codex（GPT-6），按成员 4 要求复核 HTTPS 和云端并发，依据 SPEC-M4-008 和 A 组联调基线。先写分页、统计、关键词、网址与分位数检查，再实现只读压测和证书检查，限制在成员 4 范围。
- 本机与 ECS 新增测试各 5 项通过。前端 25 项、服务 21 项、成员 4 集成目录共 14 项、A 组构建、浏览器联调通过。云内实测 240 次分批请求、10 次关键词读取及 30 次突发请求，公网 HTTP 10 次并发读取均成功。[实测记录](../../contributions/member-04/implementation/integration/https-load-1228.md)
- 公网 HTTPS 未通过握手。现有云身份无法查询监听器，仅完成本机 TLS 验证。人工及交叉复核待办，建议核对证书轮换、读写隔离及 30 并发下的延迟余量。

## 2026-12-29 · 成员 2 · SPEC-SCALE-001

- Codex（GPT-6）按统一测试分工整理四类真实输入和摘要，执行 A 组本地 ETL、断点恢复、万条重放、损坏输入拒绝及来源 ID 对账。A 组全量公开快照 1,000,069 条，重复、失败和冲突均为 0。
- 另用 B 组既有代码验证输入兼容性，记录模拟专利号、标题实体解码差异。未改动共享部署。见[测试记录与复跑命令](../../contributions/member-02/deployment/joint-1229/README.md)。

## 2026-12-29 · M4-PUBLIC-009

- Codex（GPT-6），提示要求检查成员 4 剩余前端、HTTPS 和高并发任务。依据 SPEC-M4-009、008、007。修改成员 4 前端、浏览器测试及实测记录。
- 先复现重复查询未合并、网络错误缺少提示和目录失败无法重试。补充同批只读请求合并、目录重试、推荐延后加载、旧结果隔离与页面可见时间测量。未修改业务契约。
- 前端 27 项、服务 24 项、集成目录 14 项、10 份契约响应样本、移动恢复、真实接口浏览器和 A 组构建通过。见[逐条延迟与边界](../../contributions/member-04/implementation/integration/public-1229.md)。
- 待人工及成员 9 交叉复核。请重点检查切换批次后的重载和读写隔离。未代办团队签字。

## 2026-12-29 · M4-010

Codex GPT-6，按用户要求为 A 组接通注册、登录、个人中心、管理员审核和门户维护。依据 SPEC-M4-010，新增独立 HTTPS 业务服务、迁移和成员页面。服务端校验身份、来源和门户授权。3 项业务测试、候选浏览器真实目录联调和 A 组构建通过，见[验证与限制](../../contributions/member-04/implementation/integration/accounts/README.md)。证据审批标准、人工复核与备份演练待团队确认，未代签。

## 2026-12-29 · M4-011

Codex GPT-6，受用户委托继续账号备份恢复、真实采集联调及组间隔离检查。按 SPEC-M4-011 复用成员 2 的 TaskManager，不修改公共契约。验证本地和服务器后端各 5 项、前端 27 项、浏览器停止恢复与备份恢复。详见[验证与限制](../../contributions/member-04/implementation/integration/accounts/README.md)。异机容灾及正式发布仍需独立核验，未代签。

## 2026-12-29 · M4-012

Codex GPT-6，用户要求评估 1,000 并发。按 SPEC-M4-012 实现本机独立诊断。修复查询编号越界后重跑，三项单测通过。重复查询达到 1,000 人，直接查库 100 人未达到延迟目标，见[容量记录](../../contributions/member-04/implementation/integration/capacity-1229.md)。未对共享站点施压，未代作正式验收。

## 2026-12-29 · M4-013

Codex GPT-6，用户要求独立优化 A 组云端读性能，避免影响协作。依据 SPEC-M4-013，新增只读请求合并、批次复核、TLS 配置生成和隔离测试。修正部署目录权限后验证原路回退。5 项单测及独立网络分档测试通过。见[方法和边界](../../contributions/member-04/implementation/integration/public_read/README.md)。公网千并发及团队复核尚未完成。

## 2026-12-30 · M4-014

Codex GPT-6，用户委托四类页面真实联调并核对所有分支。依据 SPEC-M4-014，在成员 4 独立课程入口复用真实请求和视图，检查分支差异及访问权限。前端 30 项测试通过，浏览器核对四类检索、详情、返回、统计及移动端。见[受控联调记录](../../contributions/member-04/implementation/integration/course/README.md)。与统一冻结版分别统计，待团队复核。

## 2026-12-30 · M4-015

Codex GPT-6，受用户委托接入团队冻结百万数据，依据 SPEC-M4-015 增加独立只读投影、课程页面和核验程序。修正无效数据库连接未关闭、冻结入口首屏路径被拦截。4 项后端、30 项前端、固定查询和浏览器通过。范围与待复核项详见[联调记录](../../contributions/member-04/implementation/integration/course/README.md)。未修改成员 3 服务或共享数据指针。

## 2026-12-30 · A-STATS-01

Codex GPT-6，按用户要求优化 A 组统计，复测统一类型分布和原有综合统计。新增发布摘要校验、冻结版统计读取、只读 HTTP 性能测试和独立样本复算。详见[任务记录](prompts/A-STATS-01.md)和[复测证据](../../contributions/member-03/implementation/stats-performance-1230/README.md)。真实冻结版、模拟基准及正式云端判定分别记录，待团队复核。

## 2026-12-30 · A-CLOUD-STATS-02

Codex GPT-6，按委托为 A 组已有云端 DBLP 发布补齐类型统计。限定只读身份和真实版本，复查云端计数与当前发布指针。见[任务记录和离线验证](prompts/A-CLOUD-STATS-02.md)和[云端验收及复核材料](../../contributions/member-03/implementation/cloud-stats-1230/README.md)。待人工复核。
