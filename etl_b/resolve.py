"""SPEC-M7-RESOLVE：成果去重、簇冲突检测、作者与机构消歧（纯函数）。

原则：证据不足时少合并。不同类型永不自动合并；仅同标题只生成提议；
共享一个强标识、另一个强标识互斥时，整簇进入 review，不用无约束并查集吞并。
"""
from .clean import text_key


def compare_ids(a_ids, b_ids):
    """比较两组强标识。返回 (shared, mutual)：同命名空间同值 / 同命名空间异值。"""
    shared = sorted(ns for ns, v in a_ids.items() if ns in b_ids and b_ids[ns] == v)
    mutual = sorted(ns for ns, v in a_ids.items() if ns in b_ids and b_ids[ns] != v)
    return shared, mutual


def compare_pair(a, b):
    """返回 merge / separate / review。a、b 含 type、title、ids。"""
    if a.get("type") != b.get("type"):
        return "separate"
    shared, mutual = compare_ids(a.get("ids", {}), b.get("ids", {}))
    same_title = text_key(a.get("title")) == text_key(b.get("title"))
    if shared:
        return "merge" if not mutual and same_title else "review"
    if mutual:
        return "separate"
    # 无任何共同强键：仅同标题只提议，不自动合并
    return "review" if same_title else "separate"


def cluster_records(records):
    """按共享强标识连通，再检查簇内同一命名空间是否出现多个互斥值。

    返回列表，每项 {"members": [下标...], "conflict": bool, "conflicts": {ns: [值...]}}。
    有矛盾的簇整体 review，不把其中一部分静默吸入另一部分。
    """
    parent = list(range(len(records)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner = {}
    for i, rec in enumerate(records):
        for ns, value in rec.get("ids", {}).items():
            root = find(owner.setdefault((ns, value), i))
            parent[find(i)] = root
    groups = {}
    for i in range(len(records)):
        groups.setdefault(find(i), []).append(i)
    result = []
    for members in groups.values():
        values = {}
        for i in members:
            for ns, value in records[i].get("ids", {}).items():
                values.setdefault(ns, set()).add(value)
        conflicts = {ns: sorted(v) for ns, v in values.items() if len(v) > 1}
        result.append({"members": sorted(members), "conflict": bool(conflicts), "conflicts": conflicts})
    return sorted(result, key=lambda c: c["members"][0])


def compare_authors(a, b):
    """返回 link / separate / review。a、b 含 name、ids（已校验的强身份 ID）。

    同名、同机构等只作辅助，不单独赋予同一身份；强 ID 互斥且无共享时不合并。
    """
    shared, mutual = compare_ids(a.get("ids", {}), b.get("ids", {}))
    if shared:
        return "review" if mutual else "link"
    return "separate"


def resolve_institution(name, aliases, ror=None):
    """可信 ROR 精确匹配优先；其次已批准别名表（比较键全等）；否则未解析。

    不据名称相近跨机构合并，父子机构、附属医院不等于母体。
    返回机构 ID 或 None。
    """
    if ror:
        return ror
    return aliases.get(text_key(name)) if name else None


def institution_alias_table(raw_aliases):
    """别名表键统一为比较键，便于精确匹配。"""
    return {text_key(k): v for k, v in raw_aliases.items()}


_ORCID_RANK = ("orcid", "src")


def author_identity(author, source):
    """作者的强身份命名空间。无强证据返回 {}，调用方保持独立学者 ID。"""
    ids = {}
    if author.get("orcid"):
        ids["orcid"] = author["orcid"]
    if author.get("source_author_id"):
        ids[f"src:{source}"] = author["source_author_id"]
    return ids
