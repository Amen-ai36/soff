# B-M8-TEAM-003 · 本机联调与答辩前验证

2026 年 12 月 29 日，Codex（GPT-6）辅助。依据 [SPEC-M8-JOINT](../../../contributions/member-08/implementation/joint-acceptance-spec.md) 第 3、5 项及 [SPEC-M8-CLOUD](../../../contributions/member-08/implementation/cloud-spec.md)。保留原有公共契约、授权方式和默认配额。

- 任务摘要：复核两组验收差距，补充 B 组限流、联调、测试、构建和部署准备，将候选代码与联合答辩材料交到 b。
- 后端修改：在 backend_b/__main__.py 增加默认关闭的本机单代理选项。仅云模式显式开启时信任回环代理覆盖的来源地址。frontend/deploy/soff-b-api.inc 覆盖传入的转发来源。启用前应确认专用代理及负载均衡的地址传递。
- 测试与工具：新增 backend_b/tests/test_team_gateway.py，覆盖独立配额、429、Retry-After 与错误配置。scripts 目录新增 HTTPS 只读检查、浏览器回放取证、临时库恢复、本机模拟压力测试及构建入口。ops 提供运维配置和 CodeArts 检查脚本。GitHub 工作流不部署服务。
- 自动复核修正：首版构建脚本曾把测试名称中的 skipped 判为跳过，已改为检查实际摘要。浏览器演练改为等待筛选项、统计表及审核列表实际刷新。提交前发现 PostgreSQL 容器端口映射可能令角色测试无法确认回环地址，改用临时执行机的本机网络并核对数据库端地址。没有删除角色断言。
- 实测：在隔离环境执行 python -B scripts/verify_b.py、scripts/team_e2e.py、scripts/team_scale.py 并指定各自独立输出目录。候选版 525 项自动测试通过，浏览器双角色操作及独立库恢复通过。模拟数据默认限额下持续测试未通过，临时放宽本机限额后通过。详见[联合报告](../../../contributions/member-08/defense-20261229/02-联合测试报告.md)及[复现条件](../../../contributions/member-08/defense-20261229/03-部署与恢复.md)。
- 提交前在 243903a 之上追加复核。python -B -m unittest discover -s etl_b/tests -t . -v 通过 247 项，发布检查单测通过 3 项，python -B -m unittest backend_b.tests.test_team_gateway backend_b.tests.test_contract -v 在独立 PostgreSQL 实例通过 3 项。两组小样本对账与留存结果一致。以上均为重复验证。
- 人工复核待成员 8、6 确认代理信任范围、限流与云端角色。成员 10 复核运行环境及回退流程。未代签，自动修正不计作人工案例。远端构建结果与云端实测分开记录。
