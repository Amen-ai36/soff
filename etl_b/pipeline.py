"""逐行处理：清洗 → 权限闸门 → 去重/消歧 → 观测与规范成果（SPEC-M7-CLEAN / RESOLVE / INGEST §5–6）。

一行只落入一个账目类别：valid（new/updated/unchanged/duplicate）、quarantine、filtered、review、withdrawn。
``read = valid + quarantine + filtered + review + withdrawn``，``valid = new + updated + unchanged + duplicate``。
review 和 withdrawn 单列，是对 SPEC 提案账目的扩展（SPEC 只列了前三类），需成员 1/6 确认。
"""
import json

from .clean import _source_record_id, clean_record, text_key
from .gate import APPROVED, apply_gate
from .resolve import cluster_records, resolve_institution
from .sources import digest
from .store import dumps, meta_get, meta_set

COUNT_KEYS = ("read", "valid", "quarantine", "filtered", "review", "withdrawn",
              "new", "updated", "unchanged", "duplicate")


class Ctx:
    def __init__(self, task_id, manifest, rule_version):
        self.task_id = task_id
        self.manifest = manifest
        self.rule_version = rule_version


def ledger_errors(counts):
    errors = []
    if counts["read"] != (counts["valid"] + counts["quarantine"] + counts["filtered"]
                          + counts["review"] + counts["withdrawn"]):
        errors.append("read != valid+quarantine+filtered+review+withdrawn")
    if counts["valid"] != counts["new"] + counts["updated"] + counts["unchanged"] + counts["duplicate"]:
        errors.append("valid != new+updated+unchanged+duplicate")
    return errors


def _raw_record(row, source):
    raw = dict(row)
    raw.update(type=source.work_type, source=source.id, source_record_id=row.get("id"),
               acquired_at=source.acquired_at, basis=source.license_ref)
    return raw


def _enrich(stored, source_id, rid, aliases):
    """作者学者 ID 和机构 ID。无强证据的同名作者保持独立（按来源+记录+位置），不凭姓名合并。"""
    authors = stored.get("authors")
    if not isinstance(authors, list):
        return stored
    out = []
    for author in authors:
        author = dict(author)
        if author.get("orcid"):
            key, strong = ["orcid", author["orcid"]], True
        elif author.get("source_author_id"):
            key, strong = ["src", source_id, author["source_author_id"]], True
        else:
            key, strong = ["anon", source_id, rid, author["position"]], False
        author["scholar_id"] = "S" + digest(key)[:16]
        author["identity"] = "strong" if strong else "none"
        institutions = []
        for inst in author["institutions"]:
            inst = dict(inst)
            inst["institution_id"] = resolve_institution(inst["name"], aliases, inst.get("ror"))
            inst["resolved"] = inst["institution_id"] is not None
            institutions.append(inst)
        author["institutions"] = institutions
        out.append(author)
    stored = dict(stored)
    stored["authors"] = out
    return stored


def _get_obs(conn, source_id, rid):
    return conn.execute("SELECT * FROM observation WHERE source=? AND source_record_id=?",
                        (source_id, rid)).fetchone()


def _put_obs(conn, ctx, source, rid, *, chash, disposition, work_id, payload, reasons, title_key, year,
             withdrawn=0):
    conn.execute(
        "INSERT INTO observation (source,source_record_id,work_type,content_hash,disposition,work_id,"
        "simulated,withdrawn,payload,reasons,task_id,rule_version,title_key,year,acquired_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(source,source_record_id) DO UPDATE SET content_hash=excluded.content_hash,"
        "disposition=excluded.disposition,work_id=excluded.work_id,simulated=excluded.simulated,"
        "withdrawn=excluded.withdrawn,payload=excluded.payload,reasons=excluded.reasons,"
        "task_id=excluded.task_id,rule_version=excluded.rule_version,title_key=excluded.title_key,"
        "year=excluded.year,acquired_at=excluded.acquired_at",
        (source.id, rid, source.work_type, chash, disposition, work_id, int(source.is_simulated), withdrawn,
         dumps(payload), dumps(reasons), ctx.task_id, ctx.rule_version, title_key, year, source.acquired_at))


def _review(conn, ctx, kind, source_id, rid, work_ids, detail):
    conn.execute("INSERT OR IGNORE INTO review (kind,source,source_record_id,work_ids,detail,task_id) "
                 "VALUES (?,?,?,?,?,?)", (kind, source_id, rid, dumps(sorted(work_ids)), dumps(detail), ctx.task_id))


def _alloc_work_id(conn):
    number = int(meta_get(conn, "next_work", 1))
    meta_set(conn, "next_work", number + 1)
    return f"W{number:08d}"


def _registered_ids(conn, wid):
    """成果已登记的强标识，按命名空间分组；``src:`` 命名空间不参与跨记录匹配。"""
    ids = {}
    for row in conn.execute("SELECT ns,value FROM id_registry WHERE work_id=? ORDER BY ns,value", (wid,)):
        if not row["ns"].startswith("src:"):
            ids.setdefault(row["ns"], []).append(row["value"])
    return ids


def _cluster_works(conn, strong, work_type):
    """从入站强标识出发沿共享强标识做传递闭包，返回同类型受影响成果的 work_id 列表。"""
    def owners(ns, value):
        return [r["work_id"] for r in conn.execute(
            "SELECT r.work_id FROM id_registry r JOIN work w ON w.work_id=r.work_id "
            "WHERE r.ns=? AND r.value=? AND w.work_type=?", (ns, value, work_type))]

    seen, frontier = set(), set()
    for ns, value in strong.items():
        frontier.update(owners(ns, value))
    while frontier:
        wid = frontier.pop()
        if wid in seen:
            continue
        seen.add(wid)
        for row in conn.execute("SELECT ns,value FROM id_registry WHERE work_id=?", (wid,)):
            if not row["ns"].startswith("src:"):
                frontier.update(w for w in owners(row["ns"], row["value"]) if w not in seen)
    return sorted(seen)


def _cluster_conflicts(strong, registered):
    """把入站记录与簇内既有成果的已登记强标识交给 cluster_records 做整簇检查。

    返回 (conflicts, members)：conflicts 为 {命名空间: [互斥值...]}，members 为簇内成果 work_id。
    """
    records, owners = [{"ids": dict(strong)}], [None]
    for wid in sorted(registered):
        records.append({"ids": {ns: values[0] for ns, values in registered[wid].items()}})
        owners.append(wid)
    cluster = next(c for c in cluster_records(records) if 0 in c["members"])
    conflicts = dict(cluster["conflicts"])
    for i in cluster["members"]:
        if i:                                    # 防御：同一成果同一命名空间多个值（正常写入不会产生）
            for ns, values in registered[owners[i]].items():
                if len(values) > 1 and ns not in conflicts:
                    conflicts[ns] = sorted(values)
    return conflicts, sorted({owners[i] for i in cluster["members"] if i})


def _resolve(conn, source, rid, strong, title_key):
    """返回 ('new',) / ('merge', wid) / ('review', [wid...], 原因, 明细)。

    候选簇 = 入站记录 + 沿共享强标识可达的同类型既有成果；整簇交给 cluster_records 检查。
    任一命名空间出现多个互斥值（含传递冲突）时整簇复核；簇内多于一个成果时即使没有显式矛盾
    也不自动做传递合并（SPEC-M7-RESOLVE §2.1）。
    """
    strong = {ns: v for ns, v in strong.items() if not ns.startswith("src:")}
    works = _cluster_works(conn, strong, source.work_type)
    if not works:
        return ("new",)
    conflicts, members = _cluster_conflicts(strong, {wid: _registered_ids(conn, wid) for wid in works})
    if conflicts:
        reason = "STRONG_ID_CONFLICT" if len(members) == 1 else "CLUSTER_CONFLICT"
        return ("review", members, reason, {"conflicts": conflicts})
    if len(members) > 1:
        return ("review", members, "CLUSTER_CONFLICT", {"conflicts": {}})
    wid = members[0]
    others = conn.execute(
        "SELECT DISTINCT title_key FROM observation WHERE work_id=? AND disposition='valid' AND withdrawn=0 "
        "AND NOT (source=? AND source_record_id=?)", (wid, source.id, rid)).fetchall()
    if any(o["title_key"] != title_key for o in others):
        return ("review", [wid], "TITLE_CONFLICT", {"conflicts": {}})
    return ("merge", wid)


def rebuild_work(conn, wid, task_id):
    """由该成果当前所有有效观测重算规范字段、候选值和公开字段。"""
    rows = conn.execute("SELECT * FROM observation WHERE work_id=? AND disposition='valid' AND withdrawn=0 "
                        "ORDER BY source, source_record_id", (wid,)).fetchall()
    if not rows:
        conn.execute("UPDATE work SET active=0 WHERE work_id=?", (wid,))
        return
    fields, chosen, candidates, public, sims = {}, {}, {}, set(), []
    for row in rows:
        payload = json.loads(row["payload"])
        public.update(payload["public"])
        sims.append(row["simulated"])
        for key, value in payload["fields"].items():
            if value is None:
                continue
            if key not in fields:
                fields[key], chosen[key] = value, row["source"]
            elif fields[key] != value:
                entries = candidates.setdefault(key, [{"source": chosen[key], "value": fields[key]}])
                if {"source": row["source"], "value": value} not in entries:
                    entries.append({"source": row["source"], "value": value})
    manual = conn.execute("SELECT * FROM manual_title WHERE work_id=?", (wid,)).fetchone()
    if manual:
        if manual["source_title_key"] != fields.get("title_key"):
            _review(conn, type("C", (), {"task_id": task_id})(), "manual_title_conflict",
                    rows[0]["source"], rows[0]["source_record_id"], [wid],
                    {"manual_title": manual["title"], "source_title": fields.get("title")})
        fields["title"], fields["title_key"] = manual["title"], text_key(manual["title"])
        public.add("title")
    conn.execute(
        "INSERT INTO work (work_id,work_type,simulated,active,title_key,year,fields,public_fields,candidates) "
        "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(work_id) DO UPDATE SET simulated=excluded.simulated,active=1,"
        "title_key=excluded.title_key,year=excluded.year,fields=excluded.fields,"
        "public_fields=excluded.public_fields,candidates=excluded.candidates",
        (wid, rows[0]["work_type"], int(all(sims)), 1, fields.get("title_key"), fields.get("year"),
         dumps(fields), dumps(sorted(public)), dumps(candidates)))


def _weak_match(conn, ctx, wid):
    """无共同强键时，同类型+同标题键+同年份+至少一位同名作者的成果只生成复核提议，不自动合并。"""
    work = conn.execute("SELECT * FROM work WHERE work_id=?", (wid,)).fetchone()
    if not work or not work["title_key"]:
        return
    names = {a["name_key"] for a in (json.loads(work["fields"]).get("authors") or [])}
    if not names:
        return
    for other in conn.execute("SELECT work_id,fields FROM work WHERE work_type=? AND title_key=? AND year IS ? "
                              "AND active=1 AND work_id!=?", (work["work_type"], work["title_key"],
                                                              work["year"], wid)):
        other_names = {a["name_key"] for a in (json.loads(other["fields"]).get("authors") or [])}
        if names & other_names:
            _review(conn, ctx, "weak_match", "-", min(wid, other["work_id"]) + "|" + max(wid, other["work_id"]),
                    [wid, other["work_id"]], {"basis": "title+year+author"})


def _quarantine(conn, ctx, source, locator, reasons, row, counts):
    kept = {k: v for k, v in (row or {}).items() if k == "id" or k in source.store_fields}
    conn.execute("INSERT OR REPLACE INTO quarantine (task_id,source,locator,reasons,payload) VALUES (?,?,?,?,?)",
                 (ctx.task_id, source.id, locator, dumps(reasons), dumps(kept)))
    counts["quarantine"] += 1


def process_row(conn, ctx, source, local_no, row, counts):
    counts["read"] += 1
    locator = f"{source.id}#{local_no}"
    if row is None:
        return _quarantine(conn, ctx, source, locator, ["BAD_ROW"], None, counts)
    raw = _raw_record(row, source)
    rid = _source_record_id(raw)

    if row.get("deleted") in (True, "true", "1"):          # 只有来源明确撤回才撤回；缺行不当作删除
        counts["withdrawn"] += 1
        existing = _get_obs(conn, source.id, rid) if rid else None
        if existing and not existing["withdrawn"]:
            conn.execute("UPDATE observation SET withdrawn=1, task_id=? WHERE source=? AND source_record_id=?",
                         (ctx.task_id, source.id, rid))
            if existing["work_id"]:
                rebuild_work(conn, existing["work_id"], ctx.task_id)
        return

    cleaned = clean_record(raw, domain_map=ctx.manifest.domain_map, date_format=source.date_format)
    if cleaned.disposition == "quarantine":
        return _quarantine(conn, ctx, source, locator, cleaned.reasons, row, counts)

    existing = _get_obs(conn, source.id, rid)
    old_work = existing["work_id"] if existing else None
    approval = APPROVED if source.approved else "pending"
    disposition, stored, public, strong = apply_gate(cleaned, approval=approval,
                                                     store_fields=source.store_fields,
                                                     display_fields=source.display_fields)
    title_key, year = cleaned.fields.get("title_key"), cleaned.fields.get("year")
    if disposition == "filtered":
        _put_obs(conn, ctx, source, rid, chash="", disposition="filtered", work_id=None, payload={},
                 reasons=["NOT_APPROVED"], title_key=None, year=None)
        counts["filtered"] += 1
        if old_work:
            rebuild_work(conn, old_work, ctx.task_id)
        return

    stored = _enrich(stored, source.id, rid, ctx.manifest.organization_aliases)
    payload = {"fields": stored, "strong": strong, "public": public}
    chash = digest(payload)
    if (existing and existing["disposition"] == "valid" and not existing["withdrawn"]
            and existing["content_hash"] == chash and existing["rule_version"] == ctx.rule_version):
        counts["valid"] += 1
        counts["unchanged"] += 1
        return

    outcome = _resolve(conn, source, rid, strong, title_key)
    if outcome[0] == "review":
        _put_obs(conn, ctx, source, rid, chash=chash, disposition="review", work_id=None, payload=payload,
                 reasons=[outcome[2]], title_key=title_key, year=year)
        detail = {"strong": strong, "cluster": outcome[1]}
        detail.update(outcome[3])
        _review(conn, ctx, outcome[2].lower(), source.id, rid, outcome[1], detail)
        counts["review"] += 1
        if old_work:
            rebuild_work(conn, old_work, ctx.task_id)
        return

    created = outcome[0] == "new"
    wid = _alloc_work_id(conn) if created else outcome[1]
    for ns, value in strong.items():
        conn.execute("INSERT OR IGNORE INTO id_registry (ns,value,work_id) VALUES (?,?,?)", (ns, value, wid))
    _put_obs(conn, ctx, source, rid, chash=chash, disposition="valid", work_id=wid, payload=payload,
             reasons=[], title_key=title_key, year=year)
    counts["valid"] += 1
    if existing and existing["disposition"] == "valid":
        counts["updated"] += 1
    else:
        counts["new" if created else "duplicate"] += 1
    rebuild_work(conn, wid, ctx.task_id)
    if old_work and old_work != wid:
        rebuild_work(conn, old_work, ctx.task_id)
    if created:
        _weak_match(conn, ctx, wid)


def approve_title(conn, work_id, title, operator, reason):
    """人工批准标题（审计信息必填）。来源之后改标题时保留人工值并记录治理问题。"""
    if not (title or "").strip() or not operator or not reason:
        raise ValueError("标题、操作人和原因均不能为空")
    work = conn.execute("SELECT fields FROM work WHERE work_id=?", (work_id,)).fetchone()
    if not work:
        raise KeyError(work_id)
    source_key = json.loads(work["fields"]).get("title_key")
    conn.execute("INSERT OR REPLACE INTO manual_title (work_id,title,source_title_key,operator,reason) "
                 "VALUES (?,?,?,?,?)", (work_id, " ".join(title.split()), source_key, operator, reason))
    rebuild_work(conn, work_id, "manual")


def public_works(conn, version_id=None, limit=None):
    """公开视图。不带版本时读权威表：撤回即时生效，不等待新版本构建。

    limit 不为 None 时只按 work_id 顺序取前 limit 条，避免大库上把全量结果读进内存。
    """
    if version_id is not None:
        sql, args = "SELECT public FROM snapshot WHERE version_id=? ORDER BY work_id", (version_id,)
        if limit is not None:
            sql, args = sql + " LIMIT ?", (version_id, limit)
        return [json.loads(r["public"]) for r in conn.execute(sql, args)]
    out = []
    sql, args = "SELECT * FROM work WHERE active=1 ORDER BY work_id", ()
    if limit is not None:
        sql, args = sql + " LIMIT ?", (limit,)
    for row in conn.execute(sql, args):
        fields = json.loads(row["fields"])
        item = {"work_id": row["work_id"], "type": row["work_type"], "simulated": bool(row["simulated"])}
        item.update({k: fields[k] for k in json.loads(row["public_fields"]) if k in fields})
        out.append(item)
    return out
