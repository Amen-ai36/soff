# 成员 5 运维脚本：阶段一可回滚发布与健康巡检

这套脚本服务于已存在的 A 组阶段一 API：应用进程仍由 `softwork-a` 用户运行，数据仍位于 `/var/lib/softwork-a/`。它不是容器化、HTTPS、RDS/CSS 或完整前后端部署方案。OBS 归档由服务器上的独立 `soff-obs@*.service` 负责，当前状态见[最终部署核验](../20261225-final-deployment-verification.md)。

12 月 20 日新增的 A/B 环境巡检和在线备份见 [SPEC-M5-OPS-002](SPEC-M5-OPS-002.md)，实际运行结果与团队访问方法见[环境交付记录](../20261220-environment-handoff.md)。

## A/B 巡检与备份安装（12 月 20 日新增）

在 ECS 以 root 执行；下列文件均取自本目录。安装步骤会先把备份保存到本机，当前服务器另有独立 OBS 归档定时任务，不能把这段安装命令单独理解成 OBS 配置。

```bash
install -m 0644 environment_check.py sqlite_backup.py /usr/local/lib/softwork-a/
install -d -m 0700 /var/backups/soff
install -m 0644 soff-environment-check.service soff-environment-check.timer \
  soff-sqlite-backup.service soff-sqlite-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now soff-environment-check.timer soff-sqlite-backup.timer
systemctl start soff-environment-check.service soff-sqlite-backup.service
systemctl show soff-environment-check.service soff-sqlite-backup.service -p Result -p ExecMainStatus
```

三个应用均应已部署，两个运行数据库均须存在；缺失时明确失败。环境巡检默认磁盘剩余至少 2 GiB、可用内存至少 512 MiB。备份目录不自动删除；当前是小型演示库，接 OBS 或数据扩容前需设置容量、保留和异机恢复策略。

## 本次脚本解决的边界

- `deploy-release.sh`：将一个已准备好的源码目录复制为新的版本目录；切换 `current` 软链接、重启服务、调用本机 `/health`。若新版本不健康，自动恢复旧软链接并再次检查。
- `rollback-release.sh`：人工明确指定要恢复的 release ID；若目标不健康，自动恢复切换前版本。
- `healthcheck.sh` + systemd timer：每五分钟从服务器回环地址检查 API；失败可通过 journald 查询，不向外暴露端口。
- 每次发布生成 `.release-manifest`（时间、源路径和文件 SHA-256 清单），最多保留三版 release；不会触碰 SQLite 数据库。

## 首次安装（ECS，root 执行）

不要把仓库中的脚本直接在本机以 root 身份运行。把本目录的五个文件安全复制到服务器后，执行：

```bash
install -d -m 0755 /usr/local/lib/softwork-a
install -m 0750 deploy-release.sh rollback-release.sh /usr/local/lib/softwork-a/
# healthcheck 由非 root 的 softwork-a systemd 服务执行；脚本不含凭据，故可公开读取/执行。
install -m 0755 healthcheck.sh /usr/local/lib/softwork-a/
install -m 0644 softwork-a-healthcheck.service /etc/systemd/system/
install -m 0644 softwork-a-healthcheck.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now softwork-a-healthcheck.timer
systemctl start softwork-a-healthcheck.service
```

核验：

```bash
systemctl is-active softwork-a.service
systemctl is-active softwork-a-healthcheck.timer
systemctl list-timers softwork-a-healthcheck.timer
journalctl -u softwork-a-healthcheck.service -n 20 --no-pager
```

## 一次发布与回滚

发布前应先在候选源码目录做模块导入/单元测试；`SOURCE_DIR` 必须含有 `service/api.py`，且不含凭据。

```bash
/usr/local/lib/softwork-a/deploy-release.sh SOURCE_DIR 20261218-210000
readlink -f /opt/softwork-a/current
curl --fail --silent http://127.0.0.1:8080/health

# 只在确认需要回退时执行；先列出可选版本，再明确写 release ID。
# 服务器既有的首个历史版本可能没有 .release-manifest；脚本只会在它仍含 service/api.py 时允许作为 legacy 回退目标。
find /opt/softwork-a/releases -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | sort
/usr/local/lib/softwork-a/rollback-release.sh 20261218-210000
```

禁止做法：修改 `/opt/softwork-a/current` 内文件后直接上线、让服务以 root 运行、把数据库放在 release 目录、发布时删除唯一可回滚版本、把服务器地址/密码/私钥提交到仓库。

## 仍需云控制台或其他岗位完成的事

- 华为云安全组、VPC、RDS、CSS、ELB、HTTPS 以及 CES 通知联系人仍需由有权限者在控制台核验。OBS 私有桶和服务器归档任务已经存在，但桶所有者仍需抽查对象可读性与恢复链路。
- ETL/RDS/CSS/OBS 实现、真实 API 前端联调分别等待成员 2/3/4、7/8/9 交付。
- 后续统一性能测试需要固定数据集哈希、脚本、并发、环境和 A/B 双方结果；当前模拟 API 冒烟不等于容量测试通过。
