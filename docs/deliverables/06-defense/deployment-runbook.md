# 统一部署与操作说明

本说明保留 A 组已实测路径与 B 组待执行候选路径。部署对象按成员 1、6 确认的最终提交、数据版本和上线窗口冻结。已有 A 读服务和 B 样本环境可分别提供演示证据。

## 1. 版本、入口与职责

| 环节 | 当前证据与操作责任 |
| --- | --- |
| A 公开读站 | 已记录 A ECS 的正式读服务和同批次 DBLP 演示。成员 5、3 在交接渠道确认实际站点根地址、域名和可用路径。`55b77e3` 为有上线证据的 A 程序版 |
| B 业务候选 | `b@f635e0c`，后端运行入口见 [B 组部署步骤](https://github.com/Amen-ai36/soff/blob/f635e0c/backend_b/CLOUD.md)。成员 7 交快照和来源清单，8 交迁移及索引映射，9 交 Vue HTTPS 配置，10 负责受限运行账户、构建、部署和复测 |
| 云资源 | 复用项目已有 ECS、ELB、RDS、CSS、OBS、CES。应用与数据库、索引走授权内网，数据库和搜索后端仅开放所需来源。由成员 5、10 按现有资源和角色安排操作 |
| 应用产物 | B HTTP 模式打包产物和 SHA-256 由[成员 10 验证入口](../../contributions/member-10/implementation/README.md)生成。部署记录需附该哈希、Git 提交与数据版本 |

## 2. CodeArts 构建与发布

1. 为 B 组候选关联 CodeArts Repo 的固定提交。编译构建先执行成员 10 的基础验证。可访问隔离 PostgreSQL 与 Elasticsearch 的执行机再运行集成模式。静态检查沿用团队现有规则。以失败退出、测试和产物日志作为构建结果。
2. 保存构建任务、运行号、Git 提交、测试结果、构建 ZIP 和哈希。流水线关联构建产物，部署阶段指定已授权的隔离测试目标，再做正式切流审批。运行账号分别管理应用、发布、索引和迁移权限。流水线日志应只包含去敏结果。
3. B 组接入依赖 `SOFF_ETL_DB` 一致性快照、共同与派生清单及摘要、RDS 业务库及 CA、CSS 专用 slot 和受限身份、正式 HTTPS origin、私有 OBS 证明目录、文件扫描器和备份。成员 8 已在候选实现接入私有 OBS，正式权限与读写回收仍需在云上验收。

在当前北京四租户已创建独立的 `SOFF B组验收` 项目。构建任务填写了名称并进入模板页面，保存、流水线编排与实际执行待验证。构建模板使用官方自定义 Shell 步骤。 [华为云 CodeArts Build 执行 Shell 命令](https://support.huaweicloud.com/usermanual-codeci/codeci_ug_0033.html)

## 3. B 组上线顺序

沿用成员 8 已记录的入口。运行目录使用同一 Git 提交下的 `backend_b`、`etl_b` 和搜索映射。通过受控配置注入服务地址及证书。

| 顺序 | 实际操作与通过条件 |
| --- | --- |
| 1. 备份与迁移 | 校验冻结清单和输入文件 SHA-256。由成员 7、8 确认活动 SQLite 库，在停写窗口按候选说明安装发布门禁。独立业务库由所有者执行迁移 001～003，配置 Web、发布和索引角色。先演练还原到独立目标 |
| 2. 部署前检查 | Web 身份执行 `python -m backend_b preflight`，检查 RDS TLS、CSS 权限、路径、来源和扫描器，全部条件满足才能继续 |
| 3. 发布与索引 | 正式发布用 `python -m backend_b publish-etl --real-only --formal --batch-size 1000`。索引身份执行 `python -m backend_b sync-css`。各自记录版本、批次、计数、对账和索引别名 |
| 4. 决定接流 | Web 身份执行 `python -m backend_b check-cloud --formal`。正式版本真实至少 1,000,000 条、模拟 0、四类计数已披露，`ids_match=true`。启动 `serve --formal` 后核对 `/health`、`/ready`。不足百万的版本只用于隔离校准 |
| 5. 前端与 HTTPS | 发布经过验收的 `dist`，同源代理转发 `/api/v1/`，现有 B 前端入口 `/api/v1/b` 指向其 API。站点二级路径另依据当前 Vue 路由和代理部署说明核验。检查 ELB、TLS 和只读路径，这些通过后才使用演示账号验证写路径 |
| 6. 一致性复核 | 在界面核对列表、详情、门户、合作依据和统计。受限用户验证认领、证明下载和审批。记录活动版本、角色、断言结果与响应时间 |

## 4. 巡检、恢复及停止条件

- 巡检按 ECS CPU/内存/磁盘/进程、ELB 后端状态和 4xx/5xx、RDS 连接与慢查询、CSS 健康和延迟、ETL 批次失败、OBS 归档、应用错误日志检查。记录告警事件与实际通知到达。成员 5 已有巡检、备份、CES 规则记录，B 正式端连通和证据仍需补录。
- 出现 `/ready` 失败、版本/数量/ID 不符、访问控制异常或 HTTPS 不可用时，保持或移出 B 流量。优先切回仍获授权的旧程序、配置、活动批次和对应索引。独立库中的 003/002 回退按候选部署说明演练。恢复后复核就绪、计数、首条详情、统计、角色及日志，记录恢复耗时。
- A 组回退依成员 3 的[已验证隔离回退说明](https://github.com/Amen-ai36/soff/blob/68fa0b5/docs/contributions/member-03/implementation/20261228-cloud-verification.md)选择版本。在 `55b77e3` 之前的云读版本可能复现深分页问题。现场断网时以[演示脚本](defense-run-of-show.md)安排只读证据回放。

### 上线记录

待填内容仅由实际执行人补录。至少记发布提交、产物哈希、数据版本、CodeArts 运行号、测试环境、HTTPS 验证、监控/恢复证据、值班人和回退点。当前确认状态见[统一测试报告](final-test-report.md)。

### 共用 ECS 的 B 组隔离交接

团队确认 A、B 共用 ECS。成员 10 已核对 SSH 主机指纹并登录。成员 9 的 `127.0.0.1:18590` 样本演练站仍可访问。成员 10 另部署 `f635e0c` 的独立只读 HTTP，回环监听 `127.0.0.1:18591`，将公开读请求转发到已有样本 API `127.0.0.1:18589`。制品目录为 `/var/www/soff-b-m10-read/f635e0c`，启用配置为 `/etc/nginx/sites-enabled/soff-b-m10-read`。`nginx -t` 通过后平滑重载，原站与 B 检索、统计返回 200，POST 返回 403，认证接口被代理拦截。SSH 转发已本机复测通过。[Nginx 配置](../../contributions/member-10/implementation/nginx-soff-b-m10-read.conf)、[成员 9 样本演练记录](https://github.com/Amen-ai36/soff/blob/f635e0c/docs/contributions/member-09/final-defense/README.md)

正式 HTTPS 用团队分配且证书覆盖的独立主机名接入 B 服务。已核对租户的一处公网 DNS 区域，只有默认 NS、SOA 记录，B 主机名、备案和证书待确认。保留同源 `/api/v1/b`，避免把基于根路径的现有 Vue 构建直接挂到 A 的子目录。资源侧核对监听器路由、证书链和续期；数据库侧使用 B 独立库及 Web、发布和索引身份；CSS 只授权本轮 slot；OBS 分别核验数据归档和私有证明前缀，百万备份恢复到独立目录并复验摘要与条数。 [B 组当前部署步骤](https://github.com/Amen-ai36/soff/blob/f635e0c/backend_b/CLOUD.md)

成员 8 可以使用上述只读入口和已核对的共同输入继续准备。服务器上两份清单与冻结 SHA-256 相符，SQLite 活动版 `b-f2c3de79-0001-6ffc715bd826` 为 1,000,069 条真实、0 条模拟。正式发布门禁触发器尚未安装，按成员 7、8 的维护窗口执行。

已在 `/etc/soff-cloud/soff-b-m10-joint.env` 写入无凭据的独立验收配置，指向共同清单、SQLite 快照、数据库 `soff_b_m10_joint` 和专用 CSS slot `m10joint`。成员 10 在现有 RDS 实例创建了 UTF-8 验收库，控制台显示正常，初始所有者为 RDS 管理员。已从 ECS 确认现有 RDS 连接配置对应此实例，TLS 校验模式为 `verify-full`。迁移、正式导入和独立所有者及服务角色授权待执行。CSS 现有集群开启安全模式，已确认角色管理入口要求集群账号登录。应用平台管理员账号用于业务验收。

`soff-obs@b.timer` 已启用且最近一次服务执行成功。使用现有 ECS 委托回读 B 组归档回执所指清单返回 403。策略草案位于 `/etc/soff-cloud/soff-b-m10-obs-evidence-policy.json` 和 `/etc/soff-cloud/soff-b-m10-obs-restore-policy.json`，分别限制私有证明前缀的读写清理和数据归档前缀的回读。策略待资源负责人绑定到指定身份。正式 HTTPS 主机名和授权入口通过团队私有渠道交接。
