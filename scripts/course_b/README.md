# B 组课程站只读测量

依据 [SPEC-M8-JOINT](../../docs/contributions/member-08/implementation/joint-acceptance-spec.md) 第 3、5 项。使用 Python 3.11 以上版本的标准库。默认不联网，不自动读取云配置、账号或口令。工具只测受控 HTTPS 读接口。

## 离线回归

在仓库根目录运行以下命令。测试使用临时生成的合成清单、模拟 HTTPS 连接和虚拟时钟，无须实际数据或服务。

```sh
python -B -m unittest -v scripts.course_b.test_bench scripts.course_b.test_https_bench
```

## 授权复测

1. 在仓库外的受控目录放置原始字节不变的 `freeze.json`、`queries.json` 和 `release.json`。后者为通过正式对账的 B 组回执。分别从已批准的记录取得冻结单和回执的 SHA-256 小写十六进制值。程序会用冻结单复查 100 个查询与固定负载、四类成果数量、正式版本和两份清单摘要。它不重新连接数据库逐条对账。
2. 由操作方独立核实授权站点和时间窗口。仅接受不带路径、端口、用户信息或查询的 HTTPS 源，程序固定访问 443 端口的 `/b-course/api/v1/` 读接口。保留系统证书与主机名校验。禁止跨站跳转、代理、自动重试和 Cookie。先检查匿名请求返回 401 和 Basic 质询，再发送身份信息。
3. 通过受控调用程序在内存里传入账号和可打印 ASCII 口令。不要放入命令行、仓库或报告。以下为函数签名示例，省略网络开关或保持 `False` 会在读取输入和发请求前停止。获准实际运行时才改为 `True`。

```python
from scripts.course_b.https_bench import run

result = run(input_dir=private_directory, freeze_sha256=approved_freeze_sha256,
             receipt_sha256=approved_release_sha256, output=new_output_directory,
             origin=approved_origin, username=runtime_user, password=runtime_password,
             allow_network=False, include_wave=False)
```

输入、输出使用绝对路径，输出目录必须尚不存在。预检和复检核对总量、页首、正式版本及类型分布。10 个线程错峰，每线程上限每秒 0.095 次，预热 30 秒后计时 300 秒。按线程轮换检索、首条详情和类型统计，零命中沿用本线程上一次有效详情。无可用详情时跳过并记录。每次运行仅安排一次，先留出至少 60 秒同来源无其他请求的窗口。遇到 429、错版、超时或其他异常立即停止安排新请求，在途请求可能仍会完成。

输出 `summary.json` 与 `samples.jsonl`，匿名检查失败时只有汇总。样本只记录查询序号、线程、操作类型、计时与结果标记。分位数按成功请求的最近秩计算。通过要求覆盖 100 个查询、无失败，检索及详情 P95 各不超过 2 秒、类型统计 P95 不超过 3 秒。错峰测量只能说明低负载表现。

仅在另获同一站点的单波测试授权时使用 `include_wave=True`。五分钟测量通过后额外静默 65 秒，再同时调度最多 30 个类型统计 GET，结果单独写入 `wave/`。实际请求重叠数应从样本核对。该轮不代表持续并发能力、其他统计接口性能或两组同条件对比。
