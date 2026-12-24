# 成员 4 · 百万条成果容量演示

2026-12-24，基于 A 组 6b87805。对应 [SPEC-M4-005](SPEC-M4-005.md)。答辩容量目标为至少 1,000,000 条规范成果。一万条保留为历史基线。本次实测对象为 1,000,000 条合成论文，真实成果 0 条。另行核对的 openalex-sample 为 3 条真实论文，不合并计数。

## 演示顺序

1. 查看快照和来源，核对总量 1,000,000。每页 5 条，输入 100001 跳到第 500001 条。
2. 点击「直达末页」，确认第 200000 页仅显示最后 5 条且下一页不可用。编号从 0 起，最后一个标题为 Simulated work 999999。
3. 点击标题查看模拟 DOI、规范成果编号，返回后搜索 10.9999/bench-500001。输入 1000000 看空结果，点击「全部论文」恢复。
4. 说明该库只做容量演示。合作图谱、真实来源和认领审核仍使用各自的演示入口。

[桌面末页截图](evidence/million-1224.png)

## 可复查结果

| 环节 | 结果 |
|---|---|
| 成员 2 的 ETL | Windows、Python 3.13.7、SQLite 3.50.4。每批 1000 条，500 批后停止，重新打开检查点并确认尚无发布结果，恢复后合计 1000 批。导入和发布活动时间 180.394 秒，含停点前 14.262 秒和恢复后约 166.133 秒。 |
| 数据核对 | 原库 3,361,112,064 字节。只读提取已发布 bench 快照，逐条核对来源、标题、DOI 和模拟标记。序号主键、规范 ID 唯一索引、数量和边界检查通过。答辩库 209,653,760 字节，SQLite quick_check 为 ok。 |
| 部署 | 只上传合成投影及只读程序，文件 SHA-256 本机与服务器一致。独立回环 17406，借助 SSH 转发访问。原业务库、账号、服务和公网入口未修改。 |
| 页面 | 本机与服务器均通过 Chrome 1366 和 360 像素宽度检查，覆盖首末页、跨页、详情、检索、空结果和越界。 |
| 浏览器模拟接口 | Chrome 159，10 个页面预热后测 300 秒，检索和统计各 1490 次，失败 0 次，合计 9.93 次操作/秒。P50 / P95 / P99 分别为检索 38 / 43 / 49 毫秒、统计 41 / 46 / 51 毫秒。脚本控制请求频率。 |

浏览器计时使用 performance.mjs 的内存夹具。SQLite 实库测试验证了内容、翻页和读取正确性。尚未测量生产 API、云端并发上限、数据库与 Elasticsearch 数量差异或百万真实数据质量。答辩库只保存本批模拟论文的必要字段，模糊检索会扫描文本，不能据此推断正式搜索服务的吞吐量。

- 合成输入 SHA-256 为 `649c7e3bbe30ecadabb9241eeb825bb840323c3726242c65e3695c59a9df9043`。
- 本次答辩库 SHA-256 为 `c2095181f3486a17f43c21a345761091f74976e52c33e27c84315d017c9862f2`。重建时发布标识和时间会变化，校验应对照同一批文件。

## 复现与回退

成员 2 的 `etl/tests/benchmark.py` 默认在结束时删除临时目录。本次仅在仓库外的副本中将 `with tempfile.TemporaryDirectory() as directory:` 替换成 `with __import__('contextlib').nullcontext('../million-1224') as directory:`。在仓库同级新建空目录 million-1224，副本名为 retain.py。在仓库根目录使用 PowerShell 运行下列命令，确保有足够空间保存数据库和中间文件。生成的库、输入和日志不入库。

```powershell
$env:PYTHONPATH=(Get-Location).Path
python -B ../million-1224/retain.py --rows 1000000 --stop-after-batches 500
$m='docs/contributions/member-04/implementation'
python -B "$m/integration/million.py" ../million-1224/catalog.db --build-from ../million-1224/measure.sqlite3
python -B "$m/integration/million.py" ../million-1224/catalog.db
```

浏览器打开 http://127.0.0.1:17406/ 。另一个终端进入成员 4 的 implementation 目录，在本机已有 Chrome 和 playwright-core 的环境下执行以下检查。

```text
python -B integration/test_million.py
node integration/check_million.mjs
node integration/performance.mjs 300
```

服务器独立单元见 [soff-m4-million.service](soff-m4-million.service)。运行目录包含 catalog.db、integration/million.py 及同名 html、js、css，还有 frontend/styles.css 和 frontend/src/views.js。只允许回环连接。回退时仅停用该单元即可，原有站点无须重启。
