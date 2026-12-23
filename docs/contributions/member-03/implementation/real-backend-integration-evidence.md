# 成员三真实后端联调证据

日期：2026-12-23  
分支：`a`  
代码提交：`01a7490`

## ECS 部署

部署目标为项目已授权的 Ubuntu ECS。当前生效目录为 `/opt/softwork-a/current`，systemd 单元为 `softwork-a.service`，进程使用 `softwork-a` 专用系统用户运行，API 监听 `127.0.0.1:8080`。

远端检查结果如下。

| 检查 | 结果 |
| --- | --- |
| `systemctl is-active softwork-a.service` | `active` |
| `GET /health` | `{"status":"ok"}` |
| `GET /api/v1/works?scope=openalex-sample&simulated=false&page_size=3` | `total=3`，3 条均为真实记录 |
| `GET /api/v1/works/{work_id}?scope=openalex-sample&simulated=false` | 返回真实成果详情 |
| `GET /api/v1/statistics?scope=openalex-sample&simulated=false` | `total=3`，`paper=3` |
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

真实快照包含 3 条 `paper`，来源字段为 `https://api.openalex.org/works`，许可标记为 `OpenAlex-CC0-1.0`。真实导入任务已经写入 ECS 正在服务的 `/var/lib/softwork-a/soff.sqlite3`，使用独立的 `openalex-sample` 范围，原有 `demo` 模拟快照仍保持独立。

## 边界

前端核心成果目录和统计页面已切换到 `mode: 'real'`，通过 ECS Nginx 同源入口 `127.0.0.1:18080` 请求 `/api/v1`。远端同源检查返回 3 条真实记录，并确认页面配置加载 `real.js`。认领、学者门户维护、采集任务管理和合作图谱仍会明确提示接口未接入，这些页面没有伪装成完成。
