# 成员 9 第一阶段部署记录

日期：2026-12-19。分支：`b`。部署对象：成员 9 的 B 组前端候选。状态：已部署为仅经 SSH 隧道访问的演示环境。

## 部署范围

本阶段将前端构建产物部署到租用 ECS，供团队通过 SSH 隧道验收。前端以 `VITE_API_MODE=mock` 构建，所有业务数据均为合成数据，页面明确显示模拟模式。此环境用于演示，不作为生产系统。

服务器为 Ubuntu 22.04.5，主机名 `ecs-a0a1`。部署版本对应 `b` 分支提交 `f609431`，Nginx 静态文件目录为 `/var/www/soff-member09-demo/releases/f609431`，`current` 指向该版本。Nginx 只监听 `127.0.0.1:8081`，没有新增公网 Web 端口，也没有改动服务器上已有的 `softwork-a` 服务（其 API 继续监听 `127.0.0.1:8080`）。

## SSH 配置

本机别名 `soff-deploy` 连接 `ecs-a0a1` 的 root 账户，使用本机 Ed25519 私钥进行认证。对应公钥指纹为 `SHA256:BXRuVszu8Rx9sEraeplIr/CQ6RcZOlQ61O5gIVQuwM8`，已加入服务器 `/root/.ssh/authorized_keys`。服务器 `.ssh` 目录权限为 700，`authorized_keys` 权限为 600。私钥和服务器密码均未复制到服务器或写入仓库。

通过本地隧道访问演示站点：

```bash
ssh -N -L 127.0.0.1:8081:127.0.0.1:8081 soff-deploy
```

隧道保持连接时，在本机浏览器打开 `http://127.0.0.1:8081/`。Nginx 的 SPA 回退使检索等前端路由刷新后仍返回 `index.html`。

## 构建与验收

部署前在 `frontend/` 执行了以下验证：

| 命令 | 结果 |
| --- | --- |
| `npm run typecheck` | 通过，0 错误 |
| `npm test` | 22 个测试文件、239 个测试全部通过 |
| `$env:VITE_API_MODE='mock'; npm run build` | 通过，Vite 转换 98 个模块 |

本机通过 SSH 隧道实测首页、`/works?q=graph` 路由和入口 JavaScript 均返回 HTTP 200。服务器本机也验证 `/` 和 `/works` 返回 HTTP 200，`nginx -t` 通过。Nginx 配置见 [`frontend/deploy/nginx-soff-member09-demo.conf`](../../../../frontend/deploy/nginx-soff-member09-demo.conf)。

部署包 SHA-256：`6A271B890BCBBCF4B125D66C6B5DE4F6A6856A0C17E195889039516BFA95F4DD`。

## 回滚

若需停止本演示站点，先移除 `/etc/nginx/sites-enabled/soff-member09-demo` 链接并执行 `nginx -t`，通过后 reload Nginx。确认不再需要该版本后，再单独归档或删除 `/var/www/soff-member09-demo/releases/f609431`。回滚不涉及已有 `softwork-a` API 服务。

## 后续门禁

前端尚未与真实后端联调，18 项 HTTP 契约假设仍待成员 3、8 确认。当前服务器没有为本阶段配置域名、TLS 或公网 Web 入口。正式生产部署仍需确定主版本、后端契约、数据来源、流水线和回滚方案，并完成端到端验收。
