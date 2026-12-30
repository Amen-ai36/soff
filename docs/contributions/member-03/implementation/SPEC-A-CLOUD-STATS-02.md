# SPEC-A-CLOUD-STATS-02 · A 组 DBLP 云端类型分布

2026-12-30，候选实现。依据 [SPEC-A-STATS-01](../../member-04/implementation/integration/course/SPEC-A-STATS-01.md)、[SPEC-M3-CLOUD-001](SPEC-M3-CLOUD-001.md)、[统计规则](../requirements/specs/SPEC-M3-STATS.md) 和 [OpenAPI 0.3.0](../../../deliverables/04-component-design/models/openapi.json)。

## 边界与输出

仅在指定 DBLP 数据目录和署名索引且启用 `SOFF_DBLP_CLOUD=1` 时，用现有云读取身份响应 `GET /api/v1/statistics/distributions?dimension=type`。保留原有其他接口和本地模式。启用云模式但缺少目录或云依赖时返回 503，不转向本地数据。

只读取既有 DBLP 论文发布。允许重复的 `type` 键选择多个不同类型、闭区间 `year_from` 和 `year_to`，以及版本或上下文校验。兼容显式的 `scope=dblp-real` 和 `simulated=false`。拒绝额外维度、机构或领域筛选、其他范围、模拟数据、无效年份、重复值和未知参数。无效请求返回 400，过期客户端版本或上下文返回 409。

## 计算与检查

1. 核对论文与署名发布报告、时区、真实和模拟数。通过原有 cloud_reader 校验 RDS 指针、版本、报告、总数和只读事务，并核对同版 CSS 的计数。
2. 无年份限制时复用已对账的物理总数。指定年份时使用同一 RDS 批次版本、年份范围及现有索引精确计数。以批次内唯一 work_id 计数，未选论文时分母为零。读完复查发布指针，任何依赖失败、错版或非法计数均返回 503。
3. 输出四类分组、同分跳位名次、占比、分母、未知数、计数规则、真实版本与该版生成时间。分母为零时占比为空。上下文绑定版本、发布时间和完整筛选条件。该结果只覆盖真实 DBLP 批次，四类课程冻结版单独验收。

## 验证

单测覆盖年月边界、默认值、筛选、空集、上下文冲突、错误分类、断开依赖及模式隔离。先用本机模拟依赖验证读路径，再由部署负责人独立确认版本、实际 RDS/CSS 对账、云端时延和回退。不得改动数据、批次指针、证书、公共协议或非统计接口。
