# A-CLOUD-STATS-02 · DBLP 云读取的类型统计适配

2026-12-30，Codex GPT-6。基线为 A 组 `4a8e7c0`。任务是对现有 DBLP 发布补齐公开类型统计，在受限的只读云连接上核验批次、类型和年份，维持既有统计、检索和详情语义。依据 [SPEC-A-CLOUD-STATS-02](../../../contributions/member-03/implementation/SPEC-A-CLOUD-STATS-02.md)、SPEC-M3-CLOUD-001、SPEC-M3-STATS 和公共 OpenAPI 0.3.0。

## 代码与本机验证

- `service/api.py` 按云模式分派。启用后缺少 DBLP 目录或依赖即失败，拒绝模拟数据和不支持的参数。
- `service/dblp_distribution.py` 复用目录校验、云只读事务和 CSS 总数检查。无时间范围时使用发布回执中的物理计数，有时间范围时按同版 RDS 索引计数，结束前再次核对已验证指针。返回四类分组，只有 DBLP 论文参与本批次。
- `service/tests/test_dblp_distribution.py` 先复现默认误走本地统计的缺口。首轮 9 项中 5 项断言失败、3 项报错、1 项通过。修复后增加旧路由兼容、逐次校验及依赖故障测试。使用本机模拟 RDS 和 CSS 的返回值进行离线测试。
- 执行 `python -B -m unittest service.tests.test_dblp_distribution service.tests.test_cloud service.tests.test_domain`，新增测试 12 项，合计 24 项通过。三个 Python 文件均通过 Python 3.10 语法解析。

此记录限适配器和离线回归。真实部署、RDS/CSS 逐 ID 对账及公网性能需核对对应环境的单独报告。未变更数据库表、发布指针或四类课程数据公开范围，待团队人工复核。
