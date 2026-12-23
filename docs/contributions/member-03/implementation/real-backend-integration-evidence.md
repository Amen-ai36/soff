# 成员三真实后端联调证据

日期：2026-12-23  
分支：`a`  
代码提交：`539d111`

## ECS 部署

部署目标为项目已授权的 Ubuntu ECS。当前生效目录为 `/opt/softwork-a/current`，systemd 单元为 `softwork-a.service`，进程使用 `softwork-a` 专用系统用户运行，API 监听 `127.0.0.1:8080`。

远端检查结果如下。

| 检查 | 结果 |
| --- | --- |
| `systemctl is-active softwork-a.service` | `active` |
| `GET /health` | `{"status":"ok"}` |
| `GET /api/v1/works?simulated=true&page_size=2` | `total=6`，返回 2 条 |
| `GET /api/v1/works/{work_id}?simulated=true` | 返回对应成果详情 |
| `GET /api/v1/statistics?simulated=true` | `total=6` |
| 未带 Bearer 的 `POST /api/v1/claims` | HTTP 401 |
| 监听地址 | `127.0.0.1:8080` |

## 真实公开数据导入

在 ECS 上直接调用 OpenAlex 公共 API，使用仓库的 `etl.openalex` 采集器，限制 3 条并显式批准公开展示字段。

```text
python3 -B -m etl.openalex /tmp/m3-real-openalex --limit 3 --approve-display
python3 -B -m etl --db /tmp/m3-real-openalex/openalex.sqlite3 create /tmp/m3-real-openalex/manifest.json
python3 -B -m etl --db /tmp/m3-real-openalex/openalex.sqlite3 run <task_id>
python3 -B -m etl --db /tmp/m3-real-openalex/openalex.sqlite3 preview openalex-sample --limit 3
```

任务结果为 `SUCCEEDED`，`real_public_count=3`，`simulated_count=0`，`FAILED=0`。导入快照 ID 为 `7c015630472e477fb2a6bac77b8943e8`。来源清单和数据文件哈希如下，文件保存在 ECS 临时验收目录 `/tmp/m3-real-openalex`。

```text
manifest.json  358ebe89f52d2cd204acf750ea4bf4d62da1e1bb904f8db652cc1bf07128017e
works.jsonl    a7369cae8441d170fb8809cb1a39bea7335b0d1434b986a32e5ba2f369d0a753
```

真实快照包含 3 条 `paper`，来源字段为 `https://api.openalex.org/works`，许可标记为 `OpenAlex-CC0-1.0`。本次没有把真实数据写入共享模拟数据库，避免污染课程演示快照。

## 边界

本记录证明成员三真实后端已部署、真实公开来源已采集入库、HTTP 检索/详情/统计/认证边界已通过远端验收。前端成员四当前默认客户端仍使用另一套公共 Cookie/CSRF 接口契约，尚未切换到成员三的 Bearer 候选接口，因此前端页面到该后端的完整联调不在本记录中宣称通过。
