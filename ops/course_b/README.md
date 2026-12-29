# SPEC-M8-COURSE · B 组课程只读站

沿用 [SPEC-M8-JOINT](../../docs/contributions/member-08/implementation/joint-acceptance-spec.md) 与 [SPEC-M9-LIVE](../../frontend/deploy/SPEC-M9-LIVE.md)。目标是在已有 HTTPS 站点的 `/b-course/` 展示已对账的一版成果。只开放检索、详情、门户、统计与合作探索。保留原站的登录、根路由和公共接口。这里的适配器和 Nginx 模板从当次现场的同类规则整理而来，**未以此模板部署**。

## 接入条件

- 按 [后端发布说明](../../backend_b/CLOUD.md)完成正式版本对账。维护进程向 `CourseReader(app, version=version, total=total, guard=guard, proxy_token=proxy_token)` 注入已启动检查通过的正式 B 应用、回执中的版本与真实总数。应用须关闭演示模式、设置 `app.config["FROZEN_RELEASE"]`、保留原有来源检查和 CSS 检查。不要从网络请求加载配置。
- `guard(version)` 在接收请求和发送响应前各执行一次。它需要在当前请求时刻确认原始来源及授权仍有效、撤回已同步、活动版本与索引一致且演示未过期。必须明确返回 `True`。**仅凭副本或历史回执无法证明原始来源未撤回。** 任一检查异常时阻断响应，复核来源和版本后再恢复服务。
- WSGI 服务器仅监听本机回环地址，禁止信任客户端的转发头。Nginx 端启用 TLS 和独立的课程访问认证。另由部署环境注入独立、随机的 32 字节代理凭据，以 64 位小写十六进制表示。限制两端配置文件的读取权限。严禁提交密码文件、代理凭据、真实地址和原始数据。
- [Nginx 示例](nginx-b-course.inc.example)仅放入负责人核准的 HTTPS 虚拟主机。替换静态目录、回环端口及两个私有文件路径。认证文件采用独立的 htpasswd 格式，代理配置文件仅设置 `X-Soff-Check` 上游请求头。两者都放在网站目录之外。前端以 HTTP 接口、只读模式、合作探索功能及 `/b-course/` 构建基址发布。站点根目录的 `b-course/` 下仅允许放置构建产物。
- 请求仅允许 GET。课程会话固定返回匿名状态，不创建业务会话。转发时移除 Cookie、认证与代理身份，响应不转发上游头。仅保留已经校验的限流等待秒数。业务数据只读，原有后端仍可记录匿名限流计数。代理汇聚匿名来源时需复核限流，禁止信任用户提交的来源地址。

## 复验

在仓库根目录运行 `python -B -m unittest discover -s ops/course_b -p "test_gateway.py" -v`。离线测试覆盖身份、路径、会话、撤回、版本错配、响应异常与配置约束。上线前另做 Nginx 配置检查和受控 HTTPS 联调，确认未认证读取返回 401，已认证读取的目录数量及接口版本与本轮回执一致，私有路径与写入被拒，原站首页和既有 API 不变。若出现异常，只停用新增入口并撤回本次 include，检查和重载后复核原站。
