# 成员 2 · A 组 ETL 部署记录

[A 组统一数据测试与复跑命令](joint-1229/README.md)记录四类真实数据候选版和统一冒烟结果。

依据 [部署分工](https://github.com/Amen-ai36/soff/blob/09e82c1/docs/deliverables/05-implementation/deployment-testing-optimization-team-plan.md)、[SPEC-DEPLOY-ETL-001](https://github.com/Amen-ai36/soff/blob/09e82c1/docs/deliverables/05-implementation/etl-release-contract.md) 和 [OBS 配置](https://github.com/Amen-ai36/soff/blob/09e82c1/docs/deliverables/05-implementation/obs-access.md)，代码基于 A 组 `4e2d054`。本次运行使用开发环境。ECS 上的部署形式是按需执行的批处理，已有应用和定时备份继续由原服务管理。

## ECS 执行与归档

在 Ubuntu 22.04、4 vCPU、约 7.4 GiB 内存、Python 3.10.12 的共享 ECS 上，使用独立目录 `/opt/soff-m2-20261223`。部署包 SHA-256 为 `23663fe6d8fbd851be50da7af0718dc1c032cd1efed2e82374898bd097a56b81`。以下命令在该目录验证通过，首次运行前确认暂存库路径独立于业务数据库。

```bash
cd /opt/soff-m2-20261223
umask 077
set -a
source etl/development-a.env.example
set +a
python3 -B -m unittest discover -s etl/tests
python3 -B -m etl.cloud check etl/fixtures/manifest.json
/opt/soff-obs/venv/bin/python -B -m etl.cloud archive etl/fixtures/manifest.json
```

- 28 项 ETL 测试通过。清单对应 `soff-smoke-v1`，按 Git 原始字节核验 SHA-256 及 5 份输入摘要。组别、环境、版本或文件摘要错误均阻止导入。
- 两个论文来源分别有 3 条、1 条，专利和项目各 1 条，获奖 2 条。按 CSV 逻辑记录计数共 8 条，含 1 条缺标题隔离记录。7 条有效输入中有 1 条同 DOI 重复，最终产生 6 条模拟成果、0 条真实成果。公共文档所写 7 条对应这里的有效输入数，原始记录应按 8 条核对。需成员 1、6 统一此处表述。
- 第 1 批提交后停止。旧任务保留 STOPPED 和检查点 3，旧任务重试触发冲突。新任务继承已提交批次和暂存行，累计 3 批、8 条输入。命令重放得到相同任务与候选摘要。采集阶段完成后，外部发布前的 `data_version` 为空。
- 使用 ECS 委托向北京四私有桶写入 12 个对象，包含清单及 5 个原始文件、3 个压缩批次、压缩快照备份、质量报告和最后提交的归档清单。每个 PUT 带 Content-MD5，清单逐项记录长度与 SHA-256。重复上传使用同一批对象键。结果保存在服务器部署目录的 `archive-final.json`。
- OBS 归档入口为 `dev/a/datasets/member-02/89d98251c61570fac1e269be25b97fae02312fd3ce05844de1226773e48ab0e5/a889a2a6c00d449c8af7993d4a7e2ded/manifest.json`。请桶管理员清理 `dev/a/datasets/m2-check-` 前缀下本次 17 字节测试对象。百万条备份恢复结果见[最终答辩记录](cloud-defense.md#百万条归档与恢复)。
- 运行后检查 `softwork-a.service` 和 `soff-m4.service` 均为 active。

## 成员 3 接入与发布条件

[部署任务适配器](../../../../etl/deployment.py) 供完成会话、管理员权限和 CSRF 检查后的后端调用。当前注册范围为 `soff-smoke-v1` 全部四类。创建请求使用管理员账号、幂等键、来源配置 ID 和类型集合，续跑增加 `previous_task_id`。同一账号和操作的幂等结果保存 24 小时，冲突按公共接口约定处理。任务操作携带预期版本，失败重试沿用任务 ID。任务阶段历史由 [SQLite 迁移](../../../../etl/002_deployment.sql) 记录。旧版内部 CLI 和管理接口仍按原约定使用，公共路由由后端接入。

[云端发布适配器](../../../../etl/cloud.py) 的 `publish` 模式需要具备以下条件。

1. 成员 3 提供 A 组私网 PostgreSQL 的运行时 `DATABASE_URL`、受信任的 CA 和 `psycopg` 3。只在 A 组数据库使用 [003_postgres.sql](../../../../etl/003_postgres.sql) 创建 `soff_a_etl` 独立模式。首次运行需要相应建表权限。
2. 注入 A 组私网 HTTPS 的 `ELASTICSEARCH_URL` 和 `ELASTICSEARCH_INDEX_PREFIX=soff-dev-a`。如需认证，从运行环境提供 `CSS_AUTHORIZATION` 请求头值。CSS 集群需允许本前缀索引的创建、批量写入、计数和文档核对。
3. 发布事务按范围加锁，写入候选版本及成果，回读 PostgreSQL 比较文档，按版本向 CSS 写入，再核对数量、ID 和内容。核验通过才更新 `soff_a_etl.published`。下游按此指针选用版本索引。失败时数据库事务回滚，未引用的 CSS 候选由同版本重试覆盖。下游应避免使用通配符跨版本检索。

本地 PGlite 已验证迁移重复执行、6 条 JSON 文档一致性、重复写入和模拟索引失败后的事务回滚。单元测试覆盖 CSS 数量相同但 ID 不同、OBS 中途失败不写提交清单。ECS 未发现 RDS 和 CSS 的运行配置，本次没有执行真实 RDS 或 CSS 发布，暂存快照仅供数据链路验证。当前云端适配范围为固定小样本，大规模发布还需要分批写入与对账。

## 停止与回退

批处理完成后自动退出。停止时通过部署适配器提交 STOP，确认停止后才能从原任务续跑。回退时停止调度当前目录的批处理，保留暂存库和归档回执。已部署业务仍使用原有数据库。将来接入 RDS 后，如需回退，由发布负责人核实上一可用版本的数据库内容、索引与实时许可后再更新发布指针。避免删除历史任务或共享桶对象。

## 容量记录

本地 Windows、Intel Core Ultra 9 185H、Python 3.14.5、SQLite 3.50.4。每档独立临时数据库，单来源唯一 DOI 的模拟论文，真实数据占比 0%，每批 1000 条。耗时从生成文件后开始，覆盖任务创建到暂存快照生成。运行命令为 `python -B -m etl.tests.benchmark --rows N`，将 N 替换为下表条数。

| 模拟条数 | 批次 | 秒 | SQLite 字节 |
| ---: | ---: | ---: | ---: |
| 10,000 | 10 | 2.884 | 33,427,456 |
| 100,000 | 100 | 71.145 | 334,819,328 |
| 500,000 | 500 | 392.943 | 1,679,839,232 |
| 1,000,000 | 1,000 | 382.086 | 3,361,112,064 |

四档均通过成果数、批次数和任务成功状态断言。每档只运行一次，百万条耗时比五十万条少 10.857 秒，未控制后台负载，也未定位波动原因。这组结果只用于确认本机能完成相应规模的导入，不能用于推断性能提升或线上吞吐量。

成员 5、10 登记四档统一清单及其原始摘要后再进行 A/B 对比。API 延迟、资源峰值、实际公开规模及 CSS 对账仍属团队联调指标。
