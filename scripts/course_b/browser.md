# B 组课程站可见浏览器验收

依据 [SPEC-M8-JOINT](../../docs/contributions/member-08/implementation/joint-acceptance-spec.md) 和 [SPEC-M9-FINAL-INTEGRATION](../../docs/contributions/member-09/component-design/specs/SPEC-M9-FINAL-INTEGRATION.md)。本工具只检查访客可读页面。输出不代表数据库逐 ID 对账、登录写入、合作路径计算或持续压测的结果。

## 离线检查

在仓库根目录用 Node.js 运行。下列三条命令均不会读取口令、加载 Playwright、启动 Edge 或请求网络。

```sh
node --check scripts/course_b/browser.cjs
node scripts/course_b/browser.cjs
node scripts/course_b/browser.cjs --self-test
```

无参数时输出 `offline`。自检使用保留域名和合成计数，在内存中检查源、路径、请求方法、翻页上下文、版本及计数的校验逻辑。成功时输出 `self_test`、`passed: true` 和 `requests: 0`。

## 授权演示前的配置

先独立核实被授权的站点、测试时段和正式发布回执。准备有图形桌面的受控计算机、Node.js、Microsoft Edge 和操作者自行安装的可信 `playwright-core`（需支持 `browserContext.routeWebSocket`）。可在仓库外单独安装，无须修改项目依赖。仅在本次子进程中提供下列环境变量。

| 变量 | 必填内容 |
| --- | --- |
| `SOFF_COURSE_ORIGIN` | 获准的完整 HTTPS 源，仅含协议和域名或公网 IPv4 地址。省略端口和末尾斜线，禁止附带用户名、路径、查询和片段。固定使用 443。 |
| `SOFF_COURSE_USER` | 课程站 Basic 用户名，1 至 64 个 ASCII 字母、数字、下划线、点或连字符。 |
| `SOFF_COURSE_VERSION` | 已批准回执的版本号，`dv_` 后跟 32 个小写十六进制字符。 |
| `SOFF_COURSE_COUNTS` | 回执的四类计数，JSON 对象仅含 `paper`、`patent`、`project`、`award`。值为非负整数，合计至少一百万。 |
| `SOFF_EDGE_EXE` | 可信 Edge 可执行文件的本机绝对路径。 |
| `SOFF_PLAYWRIGHT_CORE` | 可信 `playwright-core` 安装目录的本机绝对路径，目录内应有该包的 `package.json`。 |

由受控调用程序启动 Node，将脚本路径和唯一开关 `--allow-network` 作为两个独立参数，使用匿名管道向子进程标准输入写入一行口令后关闭管道。口令允许 1 至 256 个可打印 ASCII 字符，不得全为空格。禁止使用交互终端、命令行参数、环境变量或文件传入口令。关闭调试输出和 TLS 密钥记录。脚本不会保存账号或口令，调用程序也应避免记录输入。建议为整个进程预留至少五分钟。

## 运行范围及判定

1. 脚本检查配置，将域名固定到本次解析出的一个公网 IPv4 地址，用 Node 的 HTTPS 客户端验证证书和主机名，要求 TLS 1.2 或以上。匿名访问 `/b-course/` 必须得到 401 和 Basic 认证质询，否则停止。
2. 通过后打开临时的可见 Edge 无痕窗口。Node 只对同源课程首页、指定构建资源和 `/b-course/api/v1/b/` 下列明的读接口发送授权 GET，并将真实响应正文交给页面。Edge 不接收 Basic 口令。脚本不转发 Cookie、不跟随重定向、不重试，也不截图或录制。上限为 40 次请求，包含匿名检查。该方式验证页面与服务响应，不能单独证明 Edge 原生认证弹窗流程。
3. 从首页输入 `analysis`，核对前两页、详情、作者门户和五块统计。要求每页 20 条的检索能翻页，第二页有带作者的成果，正式版本一致，模拟数为零，统计分母及四类计数符合回执。领域热点另计未知年份。合作关系面板允许前端等待 40 秒。
4. 验收期间避免手动刷新或跳转。终端输出逐行 JSON，仅含阶段、计数、版本、耗时和固定错误码。出现 `statistics_verified` 后禁止新请求，页面停留 120 秒再自动关闭。以最终 `finished` 中的 `passed: true` 且进程退出码为 0 判定通过。提前关闭、超时、异常响应及越界请求均可能导致失败。

若构建更改了路由、资源命名、分页规则或页面结构，应先核对当前前端及白名单，再复测。不要放开跨站访问或关闭证书校验来处理失败。
