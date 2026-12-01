# 成员 4：A 组前端实现候选

本目录落实 `SPEC-M4-FRONTEND-001`，承接成员 4 的 UI4 页面、状态和异常设计。实现是 A 组候选，使用浏览器原生 HTML、CSS 和 ES modules，数据全部为明确标记的合成夹具。

## 目录

- `SPEC-M4-FRONTEND-001.md`：实现范围、约束和验收条件。
- `frontend/index.html`：应用入口和页面语义骨架。
- `frontend/src/data.js`：合成夹具和内存模拟数据提供者。
- `frontend/src/domain.js`：查询、分页、认领校验、隐私过滤和合作关系纯函数。
- `frontend/src/app.js`：路由、页面渲染、状态迁移和操作处理。
- `frontend/src/styles.css`：候选视觉令牌、响应式布局和焦点样式。
- `frontend/test/domain.test.mjs`：无第三方依赖的行为测试。

## 运行

```powershell
cd docs/contributions/member-04/implementation/frontend
npm test
python -m http.server 4174
```

打开 `http://localhost:4174/`。页面顶部会持续显示模拟模式提示。可以使用 `#works`、`#scholar/scholar-01`、`#stats`、`#claims`、`#admin/review` 和 `#admin/tasks` 直接进入主要页面。

## 事实边界

认领、门户维护、反馈、审核和采集任务只更新当前浏览器会话内的模拟状态。实现没有新增公共 API、数据库字段、业务状态枚举或依赖版本，也没有把候选创新功能写成已批准功能。
