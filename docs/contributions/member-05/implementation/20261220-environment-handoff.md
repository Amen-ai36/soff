# 12 月 20 日环境交付：完成范围与云账号阻塞

此页更新 12 月 18 日记录，仅记录真实执行结果。当前是 ECS 上的课程联调环境；不能用“成员 5 已全部完成”概括仍需云账号和各组件负责人的事项。

## 团队现在可以使用什么

| 环境 | 当前部署 | 本机监听 | 12 月 20 日核验 |
| --- | --- | --- | --- |
| A 组原后端 | `softwork-a`，release `20261218-225100` | `127.0.0.1:8080` | `/health` 200，active/enabled |
| A 组前后端联调 | 成员 4 已部署 `soff-m4`，release `m4-03` | 站点 17404、回环 TLS 17443、适配层 18084 | 首页、代理成果接口均 200，active/enabled |
| B 组静态演示 | 成员 9 已部署 `f609431` | `127.0.0.1:8081` | 首页 200；仍为模拟模式，不是完整后端 |
| Web 运行时 | Nginx + Python 3.10.12 + systemd | Web 端口均为回环地址 | Nginx active/enabled |
| 主机资源 | 4 vCPU、约 7.4 GiB 内存 | 不适用 | 巡检时可用约 6.7 GiB、磁盘剩余约 32.7 GiB |

A/B 前端部署由成员 4/9 完成，成员 5 本轮只补运行保障并核验共存，没有覆盖他们的代码、数据库或站点配置。A 联调使用课程模拟数据和独立演示库；它不代表公共 API 全量适配、真实数据完整链路或最终生产验收。

## 怎么访问

有服务器 SSH 权限的组员，在自己的电脑设置好 SSH 主机别名后运行：

```bash
ssh -N -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:17404:127.0.0.1:17404 \
  -L 127.0.0.1:18081:127.0.0.1:8081 soff-deploy
```

保持该终端打开，浏览器访问 A：`http://localhost:17404/`；B：`http://localhost:18081/`。`soff-deploy` 是操作者自己的 SSH 别名，不是 DNS 域名；没有此别名的组员需用自己获准的 SSH 主机配置。访问 A 站使用 localhost，匹配该站的 Host 校验。

当前没有公网 Web 入口。不能直接把服务器公网地址发给老师当作网站地址，也不能把服务器 root 账号当网站账号。A 演示账号由有权限的服务器维护者私下交接，仓库不收录账号文件。

## 成员 5 本轮已落地的工作

1. 拉取并阅读 `main@039dd9e` 的环境变量与数据版本契约，同步到成员分支；确认这些模板不会自动赋予旧后端新的配置能力。
2. 保留 12 月 18 日已安装的 API 健康巡检、release 发布与人工回滚机制。
3. 新装 `soff-environment-check.timer`：每五分钟检查三个服务、四个 HTTP 入口、磁盘、可用内存并记录 load，结果进入 journald。以既有非 root 用户 `softwork-a` 运行，首次 `Result=success`。
4. 新装 `soff-sqlite-backup.timer`：北京时间每日 03:15 左右备份运行库，`Persistent=true` 补执行错过的任务。首次手工执行 `Result=success`。
5. 对两个实际运行数据库采用 SQLite 在线 backup API，生成一致性副本；在临时库中恢复并检查 integrity、完整逻辑导出一致。运行数据库不被恢复操作覆盖。

| 已备份运行库 | 首次备份大小 | integrity / 隔离恢复 |
| --- | --- | --- |
| `/var/lib/softwork-a/soff.sqlite3` | 212,992 bytes | ok / ok |
| `/var/lib/soff-m4/demo.db` | 180,224 bytes | ok / ok |

备份位于 `/var/backups/soff/<UTC时间与随机后缀>/`，仅 root 可读；manifest 记录 SHA-256 和校验结果。未备份成员 4 的 check/check2 临时测试库。备份目前仍在同一 ECS，不能防止整台主机或磁盘丢失；异机/OBS 备份尚未配置。

本机还验证了备份脚本的缺文件、损坏数据库两条失败路径，均明确报错。环境巡检首版 DynamicUser 无法查询 systemd 状态，已改用既有 `softwork-a` 服务账号后重新实际执行成功；失败记录保留，没有掩盖。

## 服务器复查与停用命令

```bash
systemctl status soff-environment-check.timer soff-sqlite-backup.timer --no-pager
journalctl -u soff-environment-check.service -n 5 --no-pager
journalctl -u soff-sqlite-backup.service -n 5 --no-pager
systemctl start soff-environment-check.service

# 如需撤销本轮新增的自动任务，只停这两个 timer；保留历史备份和日志。
systemctl disable --now soff-environment-check.timer soff-sqlite-backup.timer
```

本机服务失败会在 systemd/journald 中显示；尚未接到群消息、邮件或 CES 通知，不能把本机巡检写成已配置云告警。脚本、SPEC 和服务文件在 [ops](ops/README.md)。

## 需要服务器所有者协助的云侧事项

SSH root 权限只管理操作系统，不等于华为云 IAM/控制台权限。用户目前仅持有 SSH 登录信息，未提供云账号授权；不能据此创建或确认以下云资源，也没有采购新资源。

| 所需协助 | 验收结果 | 下一步操作 |
| --- | --- | --- |
| 确认 ECS 所属账号、区域、VPC/子网和安全组 | 有权限者在控制台核验规则 | SSH 22 限授权来源；业务端口继续回环，不开放数据库/检索端口 |
| 创建或提供私有 OBS 桶及受限运行身份 | 非公开桶，A/B 前缀和权限隔离 | 提供 endpoint/bucket/prefix 等非秘密配置，凭据通过受控运行身份注入，不贴群或进 Git |
| CES/日志控制台权限与通知对象 | CPU、内存、磁盘、进程规则和一次通知测试 | 已运行 CES agent 不能替代告警规则与收件人确认 |
| CodeArts 项目/流水线权限 | 真实构建和部署运行记录 | 现有本地验证脚本不等于已配置 CodeArts |

RDS/CSS 接入仍须成员 2/3、7/8 提供可运行版本和迁移记录；ELB、可信公网 HTTPS 和域名仍须成员 4/9 及云资源负责人交付。成员 5 不会把 SQLite 本机演示称为 RDS，也不会把 loopback Nginx 称为 ELB。

## 给组长的简短交接

> 我这边 ECS 上的 API、发布回滚和周期巡检已运行，本轮又补了 A/B 站点与资源巡检、两个运行数据库的每日备份，首次隔离恢复校验通过。A/B 页面可经 SSH 隧道访问。现在只有服务器 SSH 权限，还缺华为云侧安全组核验、私有 OBS 桶、CES 告警及 CodeArts 权限；麻烦给受限协作权限，或由持有云账号的同学配好后把非秘密资源配置交接给我，我继续接备份和部署。

这段话是供用户自行转发的草稿，本轮没有向组长或群聊发送任何消息。
