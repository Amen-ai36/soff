# 阶段一发布、回滚与健康巡检执行记录（成员 5）

执行日期：2026-12-18

服务器范围：已购 ECS 上的 A 组阶段一 API
执行原则：不修改公共 API、不接触运行 SQLite 数据、不披露地址或凭据；应用始终由 `softwork-a` 非 root 用户运行。

## 安装结果

| 项目 | 实际操作 | 最终结果 |
| --- | --- | --- |
| 巡检脚本 | 安装至 `/usr/local/lib/softwork-a/healthcheck.sh` | 可由 `softwork-a` 执行 |
| systemd 单元 | 安装 `softwork-a-healthcheck.service` 与 `.timer`，reload 后 enable/start | timer 为 `active`，首次服务执行 `Result=success` |
| 巡检内容 | `curl http://127.0.0.1:8080/health`，检查返回 JSON 的 `status=ok` | 通过；巡检仅走服务器本机回环，不开放新端口 |
| 日志 | `journalctl -u softwork-a-healthcheck.service` | 可查看本次成功或后续失败记录 |

首次安装时，健康脚本权限过严，`softwork-a` 得到 `Permission denied`，巡检单元明确失败而没有被误记为成功。已将**不含凭据**的健康脚本改为该服务用户可执行，重启单元后 `Result=success`。发布与回滚脚本仍保留为 root 执行。

## 发布与回滚演练

初始活动版本为 `20261217-133758`（早于 manifest 机制的 legacy release）。为避免把未验证的候选代码直接上线，本次从该已有目录复制出内容相同的新版本，只验证发布机制本身：

1. `deploy-release.sh /opt/softwork-a/current 20261218-225100`
2. `current` 切换为 `20261218-225100`；服务重启后第二次健康检查成功
3. `rollback-release.sh 20261217-133758`
4. `current` 成功切回 legacy release，健康检查成功
5. `rollback-release.sh 20261218-225100`
6. `current` 最终恢复为 `20261218-225100`，健康检查成功，`softwork-a.service` 为 `active`

脚本会等候最多 10 秒再判断健康状态。这一点是必要的：服务重启初期端口短暂未监听不等于版本损坏。最终版本的回滚脚本已用上述来回切换验证。

最终服务器保留两个 release：`20261217-133758` 与 `20261218-225100`；后者为当前版本，前者仍作为可回退版本。新 release 包含 `.release-manifest`（创建时间、来源目录、文件 SHA-256），旧 release 因历史原因没有该文件，脚本仅在其仍含 `service/api.py` 时将其作为受限的 legacy 回退目标。

## 本次没有验证的内容

- 不代表已经部署 Nginx、ELB、HTTPS、前端真实接口、RDS PostgreSQL、CSS Elasticsearch 或 OBS。
- 不代表已通过 10,000 条/百万级容量测试，也没有将模拟夹具当作真实数据。
- 未演练数据库备份恢复、云安全组、CES 告警规则或云资源故障恢复；这些需要对应云控制台权限及后续组件交付。

## 可复查命令

```bash
systemctl is-active softwork-a.service
systemctl is-active softwork-a-healthcheck.timer
systemctl list-timers softwork-a-healthcheck.timer
journalctl -u softwork-a-healthcheck.service -n 20 --no-pager
readlink -f /opt/softwork-a/current
curl --fail --silent http://127.0.0.1:8080/health
```

发布或人工回退的完整操作见[运维脚本 README](ops/README.md)。执行前必须确认候选源码、release ID 和数据库备份状态；不要把服务器地址、密码或私钥写入命令记录。
