# 成员 3 云端真实后端切换记录

本记录承接 `SPEC-M3-CLOUD-001`，仅记录已在 A 组 ECS 上实际完成的切换和验证，不代表 ELB HTTPS 或故障切换已验收。

## 已完成

- 拉取远端后，将已核验的 A 组发布版本 `903d250` 安装到 `/opt/softwork-a/releases/903d250`。
- 为服务建立 `/etc/softwork-a/m3-read.env`，服务以 `softwork-a` 用户运行，使用 RDS/CSS 受限读取身份。
- `softwork-a.service` 已启用 `SOFF_DBLP_CLOUD=1` 和 `PYTHONPATH=/opt/softwork-a/pg-lib`，并重启成功。
- `/ready` 返回 `{"status":"ok","data_version":"dblp-real-8eb60dc02b60a315"}`。
- 真实接口复核通过。`works`、`works/{id}`、`statistics` 均读取同一版本，统计总量为 1,000,000，详情 ID 与检索结果一致。
- RDS 表、CSS 索引和 DBLP 源快照已逐批核对，读账号无法写入，完整复核日志为 `reader recheck OK ... 1000000`。

## 回退

切换前的服务覆盖文件保存在 `/etc/systemd/system/softwork-a.service.d/30-dblp.conf.pre-m3`，旧代码发布目录仍保留。回退时恢复该覆盖文件、将 `current` 指向原发行目录，执行 `systemctl daemon-reload && systemctl restart softwork-a`，再核对 `/ready` 和统计版本。

## 未宣称完成

- 本次没有获取到 ELB 公网入口，未验证 ELB HTTPS、应用就绪检查和故障切换。
- 未执行跨 ECS 的 RDS/CSS 恢复演练。
- IAM 登录页已确认可打开，但没有在仓库记录或保存 IAM 密码。
