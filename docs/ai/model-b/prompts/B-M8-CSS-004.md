# B-M8-CSS-004 · 限定 B 组检索别名查询

2026-12-30，成员 8，Codex（GPT-6）。任务为接续 B 组百万条联合数据发布，并核对是否成功。依据 [SPEC-M8-JOINT](../../../contributions/member-08/implementation/joint-acceptance-spec.md) 与 [SPEC-M8-CLOUD](../../../contributions/member-08/implementation/cloud-spec.md)。

## 现象和改动

网站及建索引两个身份都已通过身份认证。查询未指定物理索引范围的别名接口时，两者均收到 403。改为在本部署的索引范围内查询，两个身份均收到 200。修复没有扩大授权。

修改 `backend_b/css.py` 的 `SearchClient.targets`，只接受属于本部署的物理索引、尚未挂别名的索引，以及无筛选和路由的唯一当前别名。空槽位要求 HTTP 200 和空对象。拒绝 403、404、重复键、异常结构和多目标。保留旧部署与独立测试的前缀限制。

## 复测与边界

新增 `backend_b/tests/test_scoped_alias.py`。命令为 `python -B -m unittest backend_b.tests.test_scoped_alias`。先用旧代码复现失败，应用修复后 13 项通过。云端首次空槽检查返回 200，未发现本次部署的物理索引。限定范围的查询无法排查其他部署中被权限隐藏的同名别名，首次发布前需要维护人独立核对冲突。

本机使用独立 PostgreSQL 17.8、Elasticsearch OSS 7.10.2 和 0.3.0-joint-baseline 契约副本，执行 `python -B -m unittest discover -s backend_b/tests -p "test*.py" -v`。45 项通过，0 项失败，0 项跳过，用时 59.932 秒。测试实例已关闭。云端实际角色的检查另行记录。

[云端正式回执与复查](../../../contributions/member-08/implementation/release-20261230/README.md) 记录了同一批次的 RDS 发布、CSS 索引切换和网站业务身份读回。三个阶段的版本一致。人工复核待成员 8、10 完成。此记录不代表课程签字或网站验收。
