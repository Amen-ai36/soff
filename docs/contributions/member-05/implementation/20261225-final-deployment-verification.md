# 成员 5 最终部署核验记录

核验日期：2026-12-25  
核验人：成员 5（王悠然）  
核验对象：华北—北京四 `ecs-a0a1` 及 SOFF A 组演示环境

> 新增云资源及备份的当前状态见[12 月 27 日复核](#8-12-月-27-日复核)。第 1～7 节保留 12 月 25 日的核验范围。

这份记录只写已经在服务器或云控制台看到的状态。A 组的“百万条”分成两种数据源分别记录，不能把模拟数据和真实公开数据合并成一个数字。

## 1. 服务器与服务

| 项目 | 实际状态 | 证据 |
| --- | --- | --- |
| ECS | Ubuntu 22.04，4 vCPU，约 8 GiB 内存 | SSH 主机核验 |
| A 组阶段一 API | `softwork-a.service` active | `GET /health` 返回 200 |
| A 组前后端联调 | `soff-m4.service` active | `http://127.0.0.1:17404/` 返回 200 |
| B 组演示站 | Nginx 代理页面返回 200 | `http://127.0.0.1:8081/` 返回 200 |
| Nginx 公共演示入口 | active，配置检查通过 | `nginx -t` 通过，端口 80 返回 200 |
| 环境巡检 | `soff-environment-check.timer` active | 最近一次 service `Result=success` |
| SQLite 备份 | `soff-sqlite-backup.timer` active | 最近一次 service `Result=success` |
| OBS 归档 | `soff-obs@a.timer`、`soff-obs@backup.timer` active | 两个 service 最近一次 `Result=success` |

## 2. 百万条数据核验

### 2.1 真实公开 DBLP 数据

服务器上的 `soff-m2-real.service` 使用 A 组最新提交 `d4d9dcfdd51bd7b04a17d32466639b52482a71a0`，工作目录为 `/opt/soff-m2-real-d4d9dcf/app`。只读接口实际返回：

```text
GET /real-million/api/v1/statistics?scope=dblp-real&simulated=false
HTTP 200
total = 1,000,000
by_type.paper = 1,000,000
```

首页 `/real-million/` 通过 Nginx 返回 HTTP 200。该数据集是 DBLP 公开数据的课程演示快照，验收时仍应保留来源、许可证、下载时间和数据集哈希。

### 2.2 合成数据演示

`soff-m4-million.service` 仍然保留，用于稳定的只读容量演示。数据库 `catalog.db` 中 `papers` 表实际为 1,000,000 行，`n` 的范围为 0～999999。接口 `/capacity/catalog` 返回 HTTP 200，并明确返回 `total: 1000000`，但这些记录全部是合成数据。

答辩材料应分别写“1,000,000 条真实 DBLP 公开论文快照”和“1,000,000 条合成容量演示”，不能把合成数据写成真实采集成果。

## 3. A 组 release 对齐状态

`soff-m2-real` 已对齐 `origin/a` 的 `d4d9dcf`。成员 4 的联调服务当前目录名仍为 `m4-128438a`，它对应旧的 A 组联调版本。两者服务职责不同，当前没有把新版本直接覆盖到 `soff-m4`，避免未经联调就替换现有演示站。

若组长要求统一到最新主版本，必须先用同一套 A 组联调脚本回归，再生成新的不可变 release，健康检查通过后切换 `current`。当前不能把 `m4-128438a` 写成最新 `origin/a`。

## 4. OBS 归档

`/opt/soff-obs/archive.py` 使用 ECS 运行身份向私有桶 `soff-team15-data` 上传 A 组快照和 SQLite 备份。服务器上已生成归档提交回执，A 组和 backup 均有已提交 manifest 记录。归档 service 最近执行成功，且重复执行会根据本地 receipt 跳过已提交批次。

华为云 OBS 控制台已核验到私有桶 `soff-team15-data` 位于华北—北京四，采用多 AZ 存储，存储量约 2.73 MB，对象数量 52。桶根下存在 `dev/` 和 `backups/` 两个前缀，`backups/ecs-a0a1/sqlite/` 下可见 7 个归档批次。当前运行身份只有受控上传能力，服务器侧 `ListObjects` 和 manifest 读取返回 403，因此本机不能把“上传请求成功并写入提交回执”扩大成“运行身份具备列举和读取权限”。桶所有者侧抽查已确认归档前缀和对象批次存在，完整恢复演练仍未执行。

## 5. CES 与安全组

华为云控制台已核验到华北—北京四存在启用中的 ECS 告警规则，覆盖磁盘 I/O、发送误包率、阻塞进程、inode 使用率和文件系统读写状态等指标。用户授权后，已在 CES 创建 1 个联系人和 `SOFF告警通知组`，并将现有系统预设通知策略绑定该组。策略当前只启用邮件，短信未启用。

SMN 控制台显示邮件和短信订阅均为“未确认”。发送邮件订阅确认会按 SMN 消息条数计费，已停在费用确认弹窗，尚未发送。邮箱收件人需点击华为云发来的订阅确认邮件后，邮件告警才可实际投递。当前没有完成真实告警触发/送达测试，因此不能写成“通知已验证”。

ECS 绑定安全组为 `Sys-WebServer`。控制台当前显示 7 条启用入方向规则，包含 IPv4 TCP 22、80、443、3389、IPv4 ICMP，以及 IPv4/IPv6 安全组内全部通信，来源均为 `--`，即未限制公网源地址。服务器是 Ubuntu，SSH 22 是当前运维入口，业务服务主要经 Nginx 提供。关闭 3389 或收紧 22 都属于云侧安全变更，本轮没有修改，避免影响 SSH。安全组当前仍有不必要的公网 RDP 3389 规则，需资源所有者确认后再收紧。

## 6. 成员 5 已完成与待交接

### 已完成

- A/B 页面、API、本机 Nginx 和真实 DBLP 百万条只读接口冒烟
- 版本化 release、健康检查、人工回滚机制保留并可用
- 两个运行 SQLite 库的在线备份、隔离恢复和完整性校验
- 环境巡检、SQLite 备份、OBS A 组归档和 OBS backup 归档定时任务
- 百万条真实/模拟数据边界记录，避免答辩材料混写
- 本记录与现有成员 5 运维文档同步
- 12 月 25 日提交 PR #22，现已合并
- CES 联系人、联系组和邮件策略绑定已创建；SMN 邮件订阅确认仍待处理

### 仍需其他成员或资源所有者确认

- 成员 1/6 决定最终主版本，并确认是否把 `soff-m4` 联调 release 更新到 `origin/a@d4d9dcf`
- 成员 2/7 提供真实数据来源、清洗规则、许可证和固定数据集哈希
- 成员 3/8、4/9 完成真实后端和前端联调后，由成员 5 重新跑完整回归
- 云资源所有者确认安全组、CES 通知联系人和 OBS 对象抽查
- 成员 10 或项目负责人补齐 CodeArts 流水线的实际运行记录
- 若要完成 CES 通知，需提供经同意的接收地址并完成 SMN 联系人验证
- 需确认是否承担 SMN 订阅确认消息费用；邮箱所有者再点击确认邮件
- 12 月 25 日查看时尚未确认 ELB、RDS、CSS 和云备份状态，新增资源以 12 月 27 日交接及复核为准

## 7. 复核命令

以下命令不包含账号、密码或密钥，适合在服务器上复核：

```bash
systemctl is-active softwork-a.service soff-m4.service soff-m4-million.service soff-m2-real.service nginx.service
systemctl show -p Result --value soff-environment-check.service soff-sqlite-backup.service soff-obs@a.service soff-obs@backup.service
curl -fsS 'http://127.0.0.1/real-million/api/v1/statistics?scope=dblp-real&simulated=false'
curl -fsS 'http://127.0.0.1:17404/capacity/catalog?page=1&q=0'
nginx -t
```

## 8. 12 月 27 日复核

范围为 [SPEC-DEPLOY-ETL-001](../../../deliverables/05-implementation/etl-release-contract.md) 的连接配置复查和 [SPEC-M5-OPS-002](ops/SPEC-M5-OPS-002.md) 的同机恢复检查。以下为北京时间当日实测，部署版本及公共契约沿用现状。

| 检查 | 实测结果 | 证据范围 |
| --- | --- | --- |
| A/B 连接配置 | 两份文件均为 `root:root`、权限 `0600`；组别、CSS 索引前缀和 OBS 对象前缀符合约定 | 已核对配置命名。业务账号、数据库和索引访问权限待实测 |
| RDS | 从 ECS 按 A/B 配置分别核验，均建立 TLS 1.3 连接，CA 和主机名校验通过 | 配置模板未提供 PostgreSQL 业务库名和账号；`SELECT 1`、迁移、回退和应用读写待业务身份就绪 |
| CSS | 按 A/B 配置访问 HTTPS，证书验证均通过，匿名请求均返回 HTTP 401 | 已验证传输和匿名门禁；认证后的健康检查、索引读写及跨组权限待受限身份就绪 |
| ECS 演示入口 | Nginx 首页、真实 DBLP 演示首页及统计接口，本机和公网直连均返回 HTTP 200；A 组 API 健康检查、B 组现有演示页在 ECS 上均返回 HTTP 200 | 公网直连测试覆盖 ECS。ELB 的 HTTP 结果沿用[组长当天实测](../../../deliverables/05-implementation/cloud-resources-20261227.md)，其 HTTPS、应用就绪检查与故障切换待验收 |
| A 组候选回归 | `origin/a@d4d9dcf` 在本地临时目录运行 `python3 -m unittest discover -s service/tests -q`，10 项全部通过 | 覆盖该提交的 service 测试，云上业务联调需另行执行 |
| 定时任务 | 环境巡检、SQLite 备份、A 组 API 健康检查、OBS 的 A 组与备份归档共 5 个定时器均为 active，对应服务最近一次结果均为 success | 已验证本机调度及最近执行记录。OBS 拉取恢复仍待授权和演练 |
| SQLite 恢复 | 对当天 03:17 的最新两份备份核对 manifest 的 SHA-256，在临时数据库实际恢复；两份均通过 `integrity_check`，恢复前后逻辑导出一致 | 单库校验加恢复耗时为 12 ms、10 ms，限本次同机小库。线上切换、异机恢复与 RDS 恢复耗时均待演练 |

### 百万数据核对

- **A 组 DBLP**。现有独立只读快照的统计接口返回 1,000,000 条论文。请求包含 `simulated=false`，响应体仅返回统计字段。RDS/CSS 业务入库与索引结果仍待核对。
- **B 组 Crossref**。依据成员 7 的归档记录，直接只读查询 ECS 上的 ETL SQLite 台账。任务状态为 `SUCCEEDED`，阶段为 `published`，共 504 批、读取 1,006,819 条，隔离 282 条，活跃发布版本登记 1,006,537 条真实成果、0 条模拟成果。下一步需核对正式后端、索引与公开检索是否读取这一版本。
- 两组演示采用不同数据源。正式 A/B 对比需要同一输入清单和摘要、固定候选版本及统一环境，再测接口回归和性能。

### 仍待完成的联合验收

1. 成员 2/3、7/8 各自使用受限业务身份跑小样本，核对数据库和索引读写及同版本数据数量，再提供迁移版本和回退记录。
2. 成员 4/9 核实 ELB HTTPS 和后端就绪检查；成员 5/10 接续跑正式回归、权限边界、性能及隔离恢复。
3. PR [#22](https://github.com/Amen-ai36/soff/pull/22) 已合并。CES 已绑定邮件策略，SMN 订阅确认仍待完成，真实告警送达尚未验证。
