# A组成员三后端候选

这是基于 `etl` SQLite 发布快照的标准库后端候选，覆盖成员三职责中的公开检索、分页排序、基础统计、会话认证、认领申请和管理员审核。

验证：

```powershell
python -m unittest discover -s service/tests -v
```

启动：`python -m service.api --db <etl数据库路径> --port 8080`。接口路径、字段和错误语义仍按公共契约评审；本实现不宣称已完成真实 ES、生产数据库并发或百万数据验收。
