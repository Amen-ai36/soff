# B 组答辩后端

本目录提供 PostgreSQL 后端、正向及回退迁移、启动命令和集成测试。遵循 main 中的公共 OpenAPI `0.3.0-joint-baseline`。成员 9 的 Vue 页面通过 `/api/v1/b` 使用同一服务，保留原有模拟模式入口。

云端部署请先读 [B 组部署步骤与权限](CLOUD.md) 和 [成员 8 容量验证记录](../docs/contributions/member-08/implementation/cloud-validation.md)。命令从项目根目录运行，云端配置由部署环境注入。

## 本机答辩演示

在仓库根目录打开 PowerShell。准备 Python 3.11+、Node 22.12+、npm 和一个空的 PostgreSQL 数据库，例如 `soff_b`。请使用你刚创建的数据库账号和连接地址。

```powershell
python -m venv backend_b/.venv
.\backend_b\.venv\Scripts\python.exe -m pip install -r backend_b/requirements.txt
$env:SOFF_DATABASE_URL = 'postgresql://账号:密码@127.0.0.1:5432/soff_b'
.\backend_b\.venv\Scripts\python.exe -m backend_b migrate
.\backend_b\.venv\Scripts\python.exe -m backend_b seed-demo
.\backend_b\.venv\Scripts\python.exe -m backend_b create-user demo-user
.\backend_b\.venv\Scripts\python.exe -m backend_b create-user demo-admin --role admin
.\backend_b\.venv\Scripts\python.exe -m backend_b serve --demo
```

创建用户时会分两次输入自设密码，终端不会回显。服务默认监听 `127.0.0.1:8088`，在 `/ready` 可查看数据版本及真实和模拟条数。

在另一个 PowerShell 中进入仓库根目录，由前端启动本机页面。

```powershell
Set-Location frontend
npm ci
$env:VITE_API_MODE = 'http'
npm run dev -- --strictPort
```

打开 [本机前端](http://127.0.0.1:5173/)。用关键词 `Graph` 检索，查看成果与统计页的数据版本。用普通账号在学者 A01 的门户申请认领，提交一张为演示准备的 PNG。打开另一个浏览器窗口使用管理员账号，在“认领审核”下载材料、填写理由并通过。回到普通账号，重新打开 A01 门户，修改简介并隐藏一条成果，再从全站搜索确认这条成果仍可检索。

如默认端口被占用，可用 `serve --demo --port 55088`，并设置 `SOFF_API_TARGET=http://127.0.0.1:55088` 再启动 Vite。如更改 Vite 端口，后端启动前同时设置 `SOFF_WEB_ORIGIN` 为实际浏览器地址。模拟数据和模拟账号只用于本机，材料使用自制样例。

## 成员 7 数据交接与成员 10 部署

1. 把成员 7 验收后的活动版 SQLite 数据库放到后端实例可读的位置，设置 `SOFF_ETL_DB`。如需网页发起采集任务，另设 `SOFF_ETL_SOURCES` 指向配置文件。格式示例为 `{"approved-papers":"manifests/papers.json"}`，路径相对于配置文件。每个来源配置声明一组成果类型，创建任务时须选完整组。任务实际执行沿用成员 7 的 worker，命令为 `python -m etl_b --db <SQLite路径> run <任务ID>`。网页受理任务后，worker 领取可运行任务。
2. 云库先迁移并核对权限，再由发布角色执行 `python -m backend_b publish-etl --real-only`。索引角色运行 `python -m backend_b sync-css`。最后由 Web 角色执行 `python -m backend_b check-cloud`。仅当真实成果至少 10,000 条、模拟为零且索引与上游一致时接入流量。具体配置和停机窗口见 [部署步骤](CLOUD.md)。
3. `SOFF_WEB_ORIGIN` 使用前端实际 HTTPS 源，`SOFF_EVIDENCE_SCANNER` 指向具备更新签名库的 ClamAV。通过同源反向代理转发 `/api/v1/`，前端用 `VITE_API_MODE=http` 构建。由成员 10 配置守护、日志、边缘限流并定期执行 `python -m backend_b cleanup`。应用按直接来源地址计数，代理后须实测共享限流影响。
4. 证明材料保存在 PostgreSQL 内并经鉴权下载。成员 7 负责 OBS 数据交接。云端成果检索使用 CSS，详情、学者与统计使用该发布版的 PostgreSQL 数据。无云环境变量时保留本机演示检索。

材料上限 10 MiB。服务使用实际读取文件的方式核对 PDF、PNG、JPEG。演示模式可在未配置扫描程序时验证上传流程，正式模式会拒绝无扫描配置的上传。管理员审核和门户授权用同一个数据库事务。删除迁移会移除后端表和其中的数据，回退前备份并确认。

## 测试

使用可供测试创建和删除独立 schema 的临时 PostgreSQL 账号。测试从成员 8 原有模拟数据和测试临时采集清单取值。

```powershell
$env:SOFF_TEST_DATABASE_URL = 'postgresql://账号:密码@127.0.0.1:5432/soff_b_test'
python -m unittest discover -s backend_b/tests -v
python -m unittest discover -s etl_b/tests -t . -q
Set-Location frontend
npm test
npm run build
```

[早期本机演示记录](../docs/contributions/member-08/implementation/final-backend-validation.md)
