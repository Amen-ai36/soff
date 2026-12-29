# A/B 统一测试预检与合并闸门

本文件对应 `SPEC-SCALE-001`、`SPEC-CAP-1000` 和 `soff-scale-1m-v1` 冻结单。它只规定测试执行和证据汇总，不改变公共 API、数据语义或验收阈值。

## 当前交付状态

- 已提供只读统一预检：`scripts/unified_acceptance.mjs`。
- 已提供 A/B 统一负载工具：`scripts/unified_load.mjs`。
- 已提供合并前证据闸门：`scripts/check_merge_readiness.mjs`。
- 已通过冻结文件校验和本地合成回环自测；真实 A/B 云端服务尚未由本工具执行，因此不能写成联合验收通过。

## 证据目录

在仓库外的受控目录保存本轮报告，不提交凭据、连接串、原始成果或个人信息：

```text
<run-dir>/
  release-a.json
  release-b.json
  preflight-a.json
  preflight-b.json
  baseline-a.json
  baseline-b.json
  capacity-a/stage-10.json
  capacity-a/stage-50.json
  capacity-a/stage-100.json
  capacity-a/stage-250.json
  capacity-a/stage-500.json
  capacity-a/stage-750.json
  capacity-a/stage-1000.json
  capacity-b/stage-10.json
  capacity-b/stage-50.json
  capacity-b/stage-100.json
  capacity-b/stage-250.json
  capacity-b/stage-500.json
  capacity-b/stage-750.json
  capacity-b/stage-1000.json
```

`release-a.json` 和 `release-b.json` 必须是统一字段的脱敏回执，至少包含：

```json
{
  "formal": true,
  "ids_match": true,
  "dataset": "soff-scale-1m-v1",
  "manifest_sha256": "a77a811388a3db272d31b287abce06470247069e29785edc5abd0e3bed5bee28",
  "real": 1000069,
  "simulated": 0,
  "types": {"paper": 1000000, "project": 25, "award": 36, "patent": 8},
  "data_version": "group-specific-version"
}
```

`ids_match=true` 必须来自该组自己的 RDS 与 CSS 公开 `work_id` 双向差集为空的实际读回，不能用总数相等替代。A 组私有 SQLite/FTS5 课程通道和 B 组离线合成测试都不能生成这份回执。

## 执行顺序

以下命令必须在各自服务所在的隔离测试机执行。地址必须是 `127.0.0.1`，工具拒绝公网、ELB 和重定向。

### 1. 预检

```powershell
$env:SOFF_A_COURSE_TOKEN = '<受控短期令牌>'
node scripts/unified_acceptance.mjs a http://127.0.0.1:<A端口>/ <run-dir>/preflight-a.json
node scripts/unified_acceptance.mjs b http://127.0.0.1:<B端口>/ <run-dir>/preflight-b.json
Remove-Item Env:SOFF_A_COURSE_TOKEN
```

预检必须同时通过：统计总数和四类计数、100 条查询、90 条详情、4 个类型/年份过滤器、版本、真实/模拟标记和冻结摘要。

### 2. 正式基线性能

10 并发仍是一期正式联合验收口径：预热 30 秒，连续测量 300 秒。

```powershell
$env:SOFF_A_COURSE_TOKEN = '<受控短期令牌>'
node scripts/unified_load.mjs a http://127.0.0.1:<A端口>/ 10 <run-dir>/baseline-a.json
node scripts/unified_load.mjs b http://127.0.0.1:<B端口>/ 10 <run-dir>/baseline-b.json
Remove-Item Env:SOFF_A_COURSE_TOKEN
```

检索和详情 P95 必须不高于 2 秒，统计 P95 必须不高于 3 秒，错误率必须低于 1%，且 100 条查询均被覆盖。工具会记录 P50/P95/P99、吞吐、状态码、内容错误、跳过详情和失败原因。

### 3. 1000 并发容量目标

1000 并发是独立容量目标，不替代 10 并发基线。必须按低到高逐档执行，上一档失败时停止：

```powershell
foreach ($users in 10, 50, 100, 250, 500, 750, 1000) {
  node scripts/unified_load.mjs a http://127.0.0.1:<A端口>/ $users <run-dir>/capacity-a/stage-$users.json
  node scripts/unified_load.mjs b http://127.0.0.1:<B端口>/ $users <run-dir>/capacity-b/stage-$users.json
}
```

每档都要求预热 30 秒、测量 300 秒、实际活动用户数和在途峰值达到档位，并通过同样的 P95 和错误率门槛。出现 429、版本漂移、服务错误、内容错误或超时必须停止该档，不能把失败响应按空结果计算。

### 4. 合并前检查

```powershell
node scripts/check_merge_readiness.mjs `
  --release-a <run-dir>/release-a.json `
  --release-b <run-dir>/release-b.json `
  --preflight-a <run-dir>/preflight-a.json `
  --preflight-b <run-dir>/preflight-b.json `
  --baseline-a <run-dir>/baseline-a.json `
  --baseline-b <run-dir>/baseline-b.json `
  --capacity-a-dir <run-dir>/capacity-a `
  --capacity-b-dir <run-dir>/capacity-b `
  --output <run-dir>/merge-readiness.json
```

只有输出 `"status": "ready"`，并且成员 1、6 完成主版本选择记录后，才允许按“选择主版本、逐模块迁移”的方式进入 `main`。不得直接合并 `a` 和 `b` 两套完整实现。

## 变更和复核要求

每份报告必须写入提交号、冻结摘要、实际命令、环境摘要、测量时间、限流设置、失败/跳过数、资源采样和恢复记录。数据版本、清单摘要或权限边界变化时，整轮测试作废并重新预检；不得拼接不同版本的 A/B 结果。
