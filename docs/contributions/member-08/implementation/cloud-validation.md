# 成员 8 · B 组云适配验证记录

2026-12-28，基于 b 分支 ed30e5d。当前证据覆盖本机 PostgreSQL 17.8、Elasticsearch OSS 7.10.2、Python 3.14.5 和 Node 24.24.0。云端 B 业务库、CSS 受限授权、ELB、CodeArts 和真实数据发布仍待项目环境验证。

## 容量与一致性

| 本机测量项 | 结果 |
|---|---|
| 输入 | 1,000,000 条合成成果，每条两位作者，真实成果 0。直接生成模拟的 SQLite 公开快照，未计采集及去重耗时 |
| 数据库发布 | 189.866 秒，1,000,000 条成果，1,001,000 名学者 |
| 检索索引 | 145.478 秒，含写入、刷新、逐条 ID 与模拟标记对账、别名切换 |
| 发布进程内存 | Windows Python 进程峰值工作集 87.4 MiB，不含数据库、搜索引擎和系统缓存 |
| 首次就绪 | 22.060 秒，含初次全量指纹核验。后续将这次核验移到云模式开放监听之前 |
| 类型分布 | 0.777、0.747、0.849 秒，每次分母均为 1,000,000 |
| 关键词 graph 首页 | 0.373、0.448、0.233 秒，精确总数 1,000,000，与统计共用版本 |
| 深分页 | 20 条每页，第 501 页返回 20 条，越过 10,000 结果窗口 |

测量使用本机 Flask 测试客户端、单请求顺序执行。数据内容、并发和网络环境均与真实云端不同。三次采样不能推算生产 P95/P99。容量测试运行后还细化了权限、指纹预热、对账游标批量和来源验证，最终版本另执行下列回归。成员 7 的 [10 万条真实样本记录](../../member-07/cloud-sample-validation-20261228.md) 属于此前独立实测，本次没有重做该项。

## 验证结果

- 后端 16 项全部通过，包括 PostgreSQL 迁移、002 单独回退和重新迁移、重复发布、跨批次重复 ID 回滚、上游撤回、权限、审批并发、真实 Elasticsearch 查询与本地结果对照、长文本跨段、索引漏写拒切、索引重试及 9 个公共读取接口的响应结构。
- 覆盖率由 coverage.py 在后端测试中观测。catalog 92%，db 90%，app 88%，css 86%，cloud 81%。整体 78%，独立运行的命令行测试未计入此值。
- ETL 247 项通过。Windows 首次检出的 CRLF 造成两条固定摘要校验失败，核实换行差异后按 Git 原始 LF 字节复跑通过。未修改成员 7 的测试及预期。前端测试 22 个文件、240 项全部通过，HTTP 模式构建成功。
- 三种本机数据库角色分别进行发布、索引、网站访问。普通网站角色无法更新发布记录，发布角色无法查材料，索引角色无法查账号。认领、审核、门户修改、治理建议及材料清理经过受限网站角色验证。使用本机备份恢复到独立目标库，活动版本 4 条模拟成果计数相符。
- 实际 B 配置包仅作离线解析和证书加载。独立本机 TLS 1.3 PostgreSQL 与 HTTPS 测试代理后方的 Elasticsearch 在 12,000 条模拟数据上得到相同版本和数量。重复发布未增加版本，正式发布命令拒绝纯模拟输入。未使用云端管理员凭据。
- 仍须按 [部署说明](../../../../backend_b/CLOUD.md) 实测云端账号、服务 CA、迁移授权、真实快照发布、搜索及网站联调。云资源配置就位本身不足以证明业务验收。

## 复测入口

在仓库根目录，测试依赖为后端固定依赖、coverage、jsonschema 和 psutil。设置 SOFF_TEST_DATABASE_URL 指向可建独立 schema 的专用本机 PostgreSQL，SOFF_TEST_ES_PORT 指向本机测试用 Elasticsearch 7.10.2，SOFF_OPENAPI 指向 main 的 docs/deliverables/04-component-design/models/openapi.json。缺少配置时部分测试会跳过，验收时检查跳过数。容量测试自动清理自己随机创建的 schema 和索引。

```text
python -m coverage run --source=backend_b -m unittest discover -s backend_b/tests -v
python -m coverage report --include="backend_b/*.py"
python -m unittest discover -s etl_b/tests -t . -q
python -m backend_b.tests.benchmark_cloud --rows 1000000 --css
```

前端在 frontend 目录设置 VITE_API_MODE=http，运行 npm test 与 npm run build。原始清单需保持 Git 登记字节。
