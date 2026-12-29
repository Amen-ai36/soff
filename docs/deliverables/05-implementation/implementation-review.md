# 功能实现阶段说明与复核

第 10～17 周统一汇编材料。成员 5 负责汇编，成员 10 提供 B 组运维验证和本次交叉复核。基线 `main@542711f`，候选 `a@68fa0b5`、`b@95c5138`。最终候选状态以各证据对应的提交为准。

| 功能或门槛 | 方案 A | 方案 B | 联合复核结论 |
| --- | --- | --- | --- |
| 采集、清洗、去重、消歧 | 支持四类成果夹具与合规样本。DBLP 百万论文完成正式读取批次 | Crossref 百万论文在 ECS 独立 ETL 环境发布。含隔离、重复处理、断点及水位验证 | 两组输入和数据分布不同。统一功能比较须以同一冻结夹具和字节摘要重跑 |
| 存储、索引、可追溯 | DBLP 批次 `dblp-real-8eb60dc02b60a315` 在 RDS/CSS 正式读路径留证 | `b-96293dcd-0001-524f92dea128` 的 1,006,537 条在 SQLite。10 万真实样本单独进入 RDS/CSS 并对账 | 可展示 A 的线上读链路及 B 的独立样本对账。B 正式业务库全量发布待复核 |
| 检索、详情、过滤与排序 | 真实 DBLP 读链路和末页修复有线上记录 | 本机 PostgreSQL/ES 验证搜索、深分页、版本和漏写拒切 | 全量公开契约与正式站端到端仍需联合验证 |
| 认证、角色、认领及审核 | 候选有本地认证、角色及审核测试，当前候选保留 Bearer 路径 | 本机 Cookie/CSRF、认领、并发审核、门户权限有测试记录 | 按共同冻结的认证与证明材料规则验收；B 的 PostgreSQL 证明材料存储与私有 OBS 基线仍有差异 |
| 采集任务与恢复 | 本地冒烟验证停止、恢复、重放 | B 组 ETL 覆盖停止、重试、水位，后端有 worker 交接入口 | 联调确认管理页面、任务状态及实际发布版本同源 |
| 统计与创新 | 合作网络支持展开边并回查原论文，正式读发布计数一致 | Vue 有合作路径等创新候选，本机演示及自动化测试已留证 | 优先展示能回查支撑论文的合作网络 |
| 构建、测试与部署 | 成员 10 复跑 A 验证器、容量冒烟和后端测试。团队已有 ECS 发布及隔离回退记录 | 成员 10 验证 ETL、Vue 生产构建及 16 个含真实搜索的后端用例，提供 CodeArts 可调用入口 | CodeArts 实际运行记录和 B 正式 HTTPS、端到端发布仍需补证 |

**复核发现。** 同一 `soff-smoke-v1` 冻结夹具实际读到 8 条，公共说明登记 7 条。A 发布 6 条模拟成果，B 发布 5 条，需共同确认专利格式和冲突处置预期。A 验证器的 `gaps` 字段含较早的前端模拟和后端缺失描述，当前状态以候选后端测试及正式读取记录为准。B 的百万真实 ETL、10 万真实云样本和百万合成后端容量属于独立实验，耗时和规模不具可比性。联合生产 P95 待同口径采样。

**阶段演示。** [功能实现阶段演示稿](page://page_657b6e4d05508191a08031edd7ad95b8) 汇总两组候选、同源夹具结果及进入联调的条件。公开读链路和最终答辩流程见[第 17 周答辩演示稿](page://page_549407b54dec8191b1168479ec658fa0)。数据、权限和 CodeArts 状态以[统一测试报告](../06-defense/final-test-report.md)为准。

**复核交接。** 上述为成员 10 岗位复核供稿。正式汇编由成员 5 确认。团队主版本和公共差异处置由成员 1、6 确认。

### 证据

- [A 组正式读路径与隔离回退](https://github.com/Amen-ai36/soff/blob/68fa0b5/docs/contributions/member-03/implementation/20261228-cloud-verification.md)
- [B 组真实 ETL 与数据规模](https://github.com/Amen-ai36/soff/blob/95c5138/etl_b/README.md)、[云样本](https://github.com/Amen-ai36/soff/blob/95c5138/docs/contributions/member-07/cloud-sample-validation-20261228.md)、[后端和前端验证](https://github.com/Amen-ai36/soff/blob/95c5138/docs/contributions/member-08/implementation/cloud-validation.md)
- [成员 10 可执行验证入口](../../contributions/member-10/implementation/verify_b.py)、[公共验收口径](phase-1-joint-baseline.md)
