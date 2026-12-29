# 成员 4 · A 组前端联调

[HTTPS 注册、个人中心、认领审核及运维](integration/accounts/README.md) · 旧版只读验收记录保留当时的部署状态。

[公网 HTTPS 5 分钟与 30 并发实测、页面恢复验证](integration/public-1229.md)

[12 月 29 日公网 HTTPS 验收与续期](integration/https-1229.md) · [12 月 28 日云端并发实测](integration/https-load-1228.md) · [验收规范](integration/SPEC-M4-008.md)

[12 月 28 日云端验收复核](integration/cloud-1228.md) · 答辩入口新增 DBLP 百万真实论文与合作证据。以下 12 月 24 日的记录保留当时的样本范围。

[最终答辩四分钟流程、创新候选和复核结果](integration/defense-1224.md) · SSH 转发后访问 http://localhost:17404/defense.html

[静态规范](SPEC-M4-FRONTEND-001.md) · [联调规范](integration/SPEC-M4-FRONTEND-002.md) · [实测和交接](integration/verification.md)

[12 月 22 日恢复演练和测试结果](integration/recovery-1222.md) · [本次规范](integration/SPEC-M4-003.md)

## 百万条答辩演示

[百万条入库、检索和复核步骤](integration/million-1224.md) · [演示规范](integration/SPEC-M4-005.md)

## 运行方式

| 方式 | 配置 | 数据与用途 |
|---|---|---|
| 百万条容量演示 | 独立运行 `integration/million.py` | 成员 2 的 ETL 发布快照，100 万条模拟论文，只读检索，单独统计。 |
| A 组真实样本 | 仓库默认 `mode: 'real'` | 需要同源 A 组后端，使用 openalex-sample 范围。 |
| 静态演示 | 测试使用 `mode: 'mock'` | 浏览器内存中的合成样例，可展示有共同署名的合作关系。刷新会清空修改。 |
| A 组私有联调 | 发布包生成 `mode: 'http', base: '/api/v1', sandbox: true` | 读取已经运行的 A 组服务。隔离库复用 Service 和 TaskManager，限定合成证明和课程清单。 |
| 公共接口客户端 | `mode: 'http', base: '/api/v1', sandbox: false` | 对接 main@039dd9e 的同源 API。要求后端已支持会话 Cookie、CSRF 和公开契约，当前未完成全量验收。 |

仓库保留静态模式以兼容成员 5 的制品。发布包只写公开配置，网站不包含账号文件和私钥。HTTP 失败不会自动切换到本地夹具。

## 本地复现

在本目录运行 `node --test frontend/test/*.test.mjs`。仅提供静态文件时默认的真实接口不可用。下方静态回归脚本仅在临时测试站指定模拟模式，不修改线上配置。

使用 Chrome 与仅测试用的 playwright-core 1.66.1，确保 Node 从本目录上级可解析该包。`python integration/check_static.py` 自动启动临时站点，执行 5 项交互回归。联调站通过 SSH 转发到本机 17404 后，执行 `node integration/online.mjs` 做只读走查。脚本的写入路径仅在显式设置 M4_CHECK=yes 并从标准输入提供专用测试账号 JSON 时运行，应使用全新测试库。不要在共享演示库或公共接口上运行写入测试。

联调契约抽查使用 Python jsonschema。执行 `python integration/contract.py <从主分支取得的openapi.json路径>`。脚本校验响应结构和检索统计版本，不替代全部公共验收。

## 部署、隔离和回退

`python integration/pack.py <输出文件.tgz>` 从本次 A 分支构建发布包，包含浏览器文件、A 服务和 ETL 模块、SQL、冻结夹具及联调适配器。运行依赖为 Linux、Python 3.10+、systemd、Nginx 和本机 8080 的 A 组后端。部署目录为 `/opt/soff-m4/releases/<版本>`，`/opt/soff-m4/current` 指向生效版本。

1. 将包解压到新版本目录，检查公开夹具清单和 SQL 完整后切换 current。systemd 服务采用独立动态用户和私有状态目录，首启生成两个随机口令。只有本机授权维护者可读取。不要使用服务器登录信息登录网站。
2. 服务配置见 [soff-m4.service](integration/soff-m4.service)，站点配置见 [nginx.conf](integration/nginx.conf)。适配器只监听回环 18084，Nginx 只监听回环 17404、17443。HTTPS 使用单独的 localhost 证书和私钥，位置见配置。变更 Nginx 前执行语法检查，通过后再平滑重载。
3. 管理员经 SSH 本地端口转发从 http://localhost:17404/ 访问。仅本地浏览器到本地转发端用 HTTP，跨机器传输由 SSH 加密。Chrome 将 localhost 视为本地可信来源。另在回环 17443 用受指定证书校验的 HTTPS 检查。未开放公网端口。
4. 在新版写入业务数据之前可切回已验证的上一版 current，重启 soff-m4，核验检索、统计与原 8080、8081 服务。写入后回退到旧 JSON 版本须先停止写入并按恢复说明导出最新状态，禁止用旧文件覆盖新数据。首次上线如需停用，仅停用 soff-m4 及它自己的站点链接，检查 Nginx 再重载，保留私有状态目录。不要覆盖团队数据库或成员 9 站点。

## 技术边界

- “真实成果”只读入口以 simulated=false 分页向 8080 请求已公开数据，不混入模拟结果。原课程样例的只读适配使用 /api/v1/works 与 /api/v1/statistics 的 simulated=true 数据，限定同批小样本，超过 100 条拒绝聚合。读取时间用于本次联调观察，不能替代来源发表时间。正式部署应直接接入公共分页、详情、学者和统计服务。
- 私有联调在 /demo/ 下补充机构名称、审核列表和任务列表。公共模式按编号查审核与任务，审核采用版本控制。演示服务器只收 demo-proof 证明引用。正式模式可选择私有证明、上传并复核 valid 后再认领。服务端的上传、扫描、授权下载和删除需成员 3 及私有 OBS 配合，尚未完成线上验收。演示反馈仅登记，不直接改权威成果。
- 任务使用成员 2 的同一套 ETL 实现但只写独立库。它不会发布到团队 8080 的共享快照。合作关系按规范 ID 和共同成果聚合，属于创新候选。完整生产部署、负载均衡和大规模 API 验收另行核验。
