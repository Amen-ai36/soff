# 成员 8 · 答辩后端验证记录

工作基线为 b 分支 `44b3200`。公共契约来源为 main 快照 `806e8ad` 的 `docs/deliverables/04-component-design/models/openapi.json`，版本 0.3.0-joint-baseline。验证环境为本机 Windows、PostgreSQL 17.8、Python 3.14.5、Node 24.24.0 与 Microsoft Edge。

| 验证 | 实际结果 | 复测入口 |
| --- | --- | --- |
| PostgreSQL 集成测试 | 7 项通过。覆盖正向与回退迁移、会话轮换、Origin 与 CSRF、授权与撤回、并发审批单一赢家、私有材料与清理、检索统计版本一致性、采集停止命令重放及续建、正式模式数据闸门 | `python -m unittest discover -s backend_b/tests -v` |
| 成员 7 的原有 ETL 测试 | 111 项通过 | `python -m unittest discover -s etl_b/tests -t . -q` |
| 成员 9 的前端测试和 HTTP 构建 | 22 个测试文件，240 项通过，`VITE_API_MODE=http` 的 Vite 构建成功 | `npm test`、`npm run build` |
| Edge 实际页面 | 普通用户登录并上传 PNG，创建认领。管理员登录、下载材料和审批。普通用户更新简介、隐藏成果，公开门户立即反映，成果仍可全站检索。检索和统计页均使用真实后端 | [启动和演示顺序](../../../../backend_b/README.md) |
| 万条级本机容量 | 合成输入 11,200 行，采集归一并发布 10,080 条模拟成果，真实成果 0。检索总数与类型统计分母均为 10,080，数据版本一致 | 使用 `etl_b.tests.benchmark.build` 生成样本，再经 ETL worker 和 `publish-etl` 导入 |

容量验证为单机、单请求顺序采样。ETL 处理约 2.04 秒，导入和发布约 0.55 秒。五次检索耗时 195–212 毫秒，五次类型统计耗时 211–295 毫秒。使用 Flask 测试客户端，包含本机 PostgreSQL 读写开销。该结果用于课程联调记录，真实数据质量、并发压测和部署指标由小组使用正式环境验收。

当前对接决定记录在 [运行说明](../../../../backend_b/README.md)。正式验收还需成员 7 的 10,000 条真实成果及许可/清洗记录，成员 1、6 的主版本决定，成员 10 的云环境和部署验证。实际云 RDS、CSS、OBS 及 CodeArts 尚无本次运行记录。
