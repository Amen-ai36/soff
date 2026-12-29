"""SPEC-M7-CLEAN §2.9 / 设计稿 02 §3：权限闸门。

获取、存储、展示、导出四类许可对字段分别判断：
- 记录许可不是 approved（pending/restricted/denied/未知）→ ``filtered``，不进公开候选；
- 无存储依据的字段不落库，依赖它的强标识只留摘要；
- 公开字段只取 display_fields 的交集；
- 模拟标记原样保留。
"""
import hashlib

APPROVED = "approved"

# 字段白名单。强标识依赖的字段不在 store_fields 时，强标识值只保存摘要。
FIELDS = frozenset({
    "title", "year", "publication_date", "citation_count", "venue", "abstract", "authors", "domain",
    "doi", "patent", "application_number", "funder", "funder_award_id", "start_date", "end_date",
    "amount", "currency", "notice_id", "category", "award_no", "award_year",
})
_ALWAYS = frozenset({"title_key", "date_precision"})
_STRONG_BACKING = {"doi": "doi", "patent": "patent", "award": "award_no"}


def is_public(record_approval, field_approval, public=True):
    """记录层和字段层都必须 approved，且来源允许公开。"""
    return bool(public) and record_approval == APPROVED and field_approval == APPROVED


def _digest(value):
    return "h:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def apply_gate(cleaned, *, approval, store_fields, display_fields):
    """返回 (处置, 落库字段, 公开字段名, 强标识)。处置为 pass 或 filtered。"""
    store_fields, display_fields = frozenset(store_fields), frozenset(display_fields)
    stored = {k: v for k, v in cleaned.fields.items() if k in store_fields or k in _ALWAYS}
    strong = {}
    for ns, value in cleaned.strong_ids.items():
        backing = ns.split(":")[0] if ns.startswith("project") else ns
        field_name = _STRONG_BACKING.get(backing, "funder_award_id" if backing == "project" else None)
        keep = field_name is None or field_name in store_fields
        strong[ns] = value if keep else _digest(value)
    public = sorted(f for f in display_fields & store_fields if cleaned.fields.get(f) is not None)
    disposition = "pass" if approval == APPROVED else "filtered"
    return disposition, stored, public, strong
