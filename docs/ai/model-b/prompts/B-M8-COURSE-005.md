# B-M8-COURSE-005 · 课程演示站与公网只读验收

2026-12-30，成员 8，Codex（GPT-6）。用户要求将 B 组公网演示接入正式数据，完成前后端联调和公网测量，将本次代码、验收材料提交到 b 并核对。共享站点需保留 A 组首页。依据 [SPEC-M8-JOINT](../../../contributions/member-08/implementation/joint-acceptance-spec.md)、[SPEC-M8-COURSE](../../../../ops/course_b/README.md) 和 [SPEC-M9-LIVE](../../../../frontend/deploy/SPEC-M9-LIVE.md)。

## 变更与证据

- 前端路由及默认 API 随构建路径挂载。只有合作图请求延长等待时间。端点变化复用同一张图，筛选变更仍更新。补充 HTTP、路由和页面回归。
- 归档 [B 组课程演示验收](../../../contributions/member-08/implementation/course-20261230/README.md)。受控转发、公网桌面、移动宽度和本机回退分别记录。使用既有正式版本，未改公共契约或原始成果。
- 整理只读网关适配器、代理配置示例、HTTPS 限速测量和浏览器演示工具。运行环境和登录材料独立保管，不入库。

## 提交前复测

`frontend` 中运行 `node node_modules/vue-tsc/bin/vue-tsc.js --noEmit`、`node node_modules/vitest/vitest.mjs run --reporter=dot` 及子路径生产构建。类型检查通过，前端测试 245 项通过。构建 25 个文件与记录匹配。

按验收文档的四条命令离线复核。15 个证据文件校验通过，网关 12 项、测量工具 19 项通过，浏览器自检零网络请求。上述回归使用整理后的仓库版本。现场公网结果单独保留。未用仓库示例替换服务器配置。人工复核、联合验收和签字由项目成员另行完成。
