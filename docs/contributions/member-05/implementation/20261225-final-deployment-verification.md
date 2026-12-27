# 成员 5 最终部署核验记录

核验日期：2026-12-25  
核验人：成员 5（王悠然）  
核验对象：华北—北京四 `ecs-a0a1` 及 SOFF A 组演示环境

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
simulated = false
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
- PR #22 已创建，等待组长审阅合并
- CES 联系人、联系组和邮件策略绑定已创建；SMN 邮件订阅确认仍待处理

### 仍需其他成员或资源所有者确认

- 成员 1/6 决定最终主版本，并确认是否把 `soff-m4` 联调 release 更新到 `origin/a@d4d9dcf`
- 成员 2/7 提供真实数据来源、清洗规则、许可证和固定数据集哈希
- 成员 3/8、4/9 完成真实后端和前端联调后，由成员 5 重新跑完整回归
- 云资源所有者确认安全组、CES 通知联系人和 OBS 对象抽查
- 成员 10 或项目负责人补齐 CodeArts 流水线的实际运行记录
- 若要完成 CES 通知，需提供经同意的接收地址并完成 SMN 联系人验证
- 需确认是否承担 SMN 订阅确认消息费用；邮箱所有者再点击确认邮件
- ECS 当前没有关联 ELB，控制台显示暂无云备份，RDS/CSS 资源也未在本账号环境中发现

## 7. 复核命令

以下命令不包含账号、密码或密钥，适合在服务器上复核：

```bash
systemctl is-active softwork-a.service soff-m4.service soff-m4-million.service soff-m2-real.service nginx.service
systemctl show -p Result --value soff-environment-check.service soff-sqlite-backup.service soff-obs@a.service soff-obs@backup.service
curl -fsS 'http://127.0.0.1/real-million/api/v1/statistics?scope=dblp-real&simulated=false'
curl -fsS 'http://127.0.0.1:17404/capacity/catalog?page=1&q=0'
nginx -t
```
