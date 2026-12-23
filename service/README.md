# A组成员三后端候选

这是基于 `etl` SQLite 发布快照的标准库后端候选，覆盖成员三职责中的公开检索、分页排序、基础统计、会话认证、认领申请和管理员审核。

验证：

```powershell
python -m unittest discover -s service/tests -v
```

启动：`python -m service.api --db <etl数据库路径> --port 8080`。接口路径、字段和错误语义仍按公共契约评审；本实现不宣称已完成真实 ES、生产数据库并发或百万数据验收。

当前候选还提供 `GET /api/v1/works/{work_id}?simulated=true` 读取当前已发布快照中的单项成果，以及 `POST /api/v1/sessions/logout` 撤销 Bearer 会话。详情读取沿用公开投影字段，找不到成果返回 404。

使用 [ETL 运行说明](../etl/README.md) 导入基准样本后，可访问本机的 `/api/v1/works?simulated=true` 和 `/api/v1/statistics?simulated=true`，核对 6 条模拟成果。一个请求通过 ETL 的只读接口读取同一发布快照。增量任务发布后，后续请求读取新版本；尚无 ETL 库结构时返回 HTTP 503。

## 采集管理联调

```powershell
$manageDb = Join-Path $env:TEMP ("soff-admin-" + [guid]::NewGuid().ToString("N") + ".sqlite3")
python -B -c "import sys; from getpass import getpass; from service.domain import Service; service = Service(sys.argv[1]); service.seed_account('local-admin', getpass('Local admin password: '), 'admin'); service.close()" $manageDb
python -B -m service.api --db $manageDb --port 8080 --etl-manifest 'demo=etl/fixtures/manifest.json'
```

本机联调用 `POST /api/v1/sessions` 登录，后续请求带 `Authorization: Bearer <token>`。`--etl-manifest` 可重复登记。请求只提交清单标识，由服务端解析路径。运行结果保存在同一 SQLite 文件。

| 方法和路径 | 请求或结果 |
| --- | --- |
| `GET /internal/etl/manifests` | 返回清单标识、范围、版本 |
| `POST /internal/etl/tasks` | JSON 包含 `manifest_id`，可带 `idempotency_key`、`batch_size`。返回任务状态 |
| `GET /internal/etl/tasks` | 可按 `scope` 和 `status` 筛选。`limit` 为 1～100，`before` 使用上页的 `next_before` |
| `GET /internal/etl/tasks/{id}` | 返回 `status`、`checkpoint`、`attempt`、`retry_at` 和发布摘要 |
| `GET /internal/etl/tasks/{id}/report` | 返回批次数、来源和质量统计 |
| `POST /internal/etl/tasks/{id}/start` | 提交执行并返回 202，调用方随后查询实际任务状态 |
| `POST /internal/etl/tasks/{id}/stop` | 请求安全停止，运行中的任务等当前安全边界完成 |
| `POST /internal/etl/tasks/{id}/resume` | 对已停任务从已提交检查点继续处理 |

权限不足分别返回 401 或 403。同范围重复执行冲突返回 409，数据库不可用返回 503。任务已结束时启动操作返回现有状态；已停止任务需显式恢复。[任务状态与接入范围](../docs/contributions/member-02/component-design/SPEC-M2-ETL-HANDOFF-001.md)
