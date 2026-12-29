from urllib.parse import urlsplit

from psycopg.types.json import Jsonb

from .catalog import TYPES, meta, one, paged, public_scholar, public_work
from .claims import audit
from .db import Problem, conflict, identifier, idem, invalid, missing, only, stamp, text_field, version_field


def by_scholar(db, version, sid):
    rows = db.execute("SELECT payload FROM work WHERE release_id=%s AND payload->'author_ids' ? %s "
                      "ORDER BY (payload->>'year')::int DESC NULLS LAST,id", (version["id"], sid))
    return [row["payload"] for row in rows]


def portal_record(db, sid, owner=None):
    if owner is None:
        return db.execute("SELECT * FROM portal WHERE scholar_id=%s", (sid,)).fetchone()
    row = db.execute("SELECT * FROM portal WHERE scholar_id=%s AND owner=%s FOR UPDATE", (sid, owner)).fetchone()
    if not row:
        raise Problem(403, "FORBIDDEN", "This account does not maintain the portal.")
    return row


def display_hidden(db, sid):
    return {row["work_id"] for row in db.execute(
        "SELECT work_id FROM display_selection WHERE scholar_id=%s AND NOT visible", (sid,))}


def portal_view(db, version, sid, args, browser=False, only_category=False):
    scholar = one(db, "scholar", version, sid)
    portal = portal_record(db, sid)
    portal_version = portal["version"] if portal else 1
    hidden = display_hidden(db, sid)
    items = [w for w in by_scholar(db, version, sid) if w["id"] not in hidden]
    updated = stamp(max(version["published_at"], portal["updated_at"])) if portal else stamp(version["published_at"])
    groups = {category: [] for category in TYPES}
    for item in items:
        groups[item["type"]].append(public_work(item, stamp(version["published_at"])))
    if only_category:
        category = args.get("category")
        if category not in TYPES:
            raise invalid("category")
        return paged(groups[category], args, meta(version, args, "portal_works", sid, portal_version, category))
    metadata = meta(version, args, "portal", sid, portal_version)
    if browser:
        return {**metadata, "updated_at": updated, "scholar": scholar, "claimed": bool(portal),
                "bio": portal["biography"] if portal else None, "homepage": portal["homepage"] if portal else None,
                "works": items[:100]}
    result = {k: paged(values, args, meta(version, args, "portal_works", sid, portal_version, k, check=False),
                       forced_page=(1, 20)) for k, values in groups.items()}
    return {**result, "scholar": public_scholar(scholar), "is_claimed": bool(portal),
            "biography": portal["biography"] if portal else None, "interests": portal["interests"] if portal else [],
            "version": portal_version, "data_version": version["id"], "updated_at": updated}


def maintain(db, version, sid, owner):
    scholar = one(db, "scholar", version, sid)
    portal = portal_record(db, sid, owner)
    hidden = display_hidden(db, sid)
    return {"scholar_id": sid, "scholar_name": scholar["name"], "bio": portal["biography"],
            "homepage": portal["homepage"], "version": portal["version"],
            "works": [{"work": item, "hidden": item["id"] in hidden} for item in by_scholar(db, version, sid)]}


def assert_current(record, expected):
    if record["version"] != expected:
        raise conflict("This resource changed. Refresh the page and try again.", "VERSION_CONFLICT")


def mutation(row):
    return {"resource_id": row["scholar_id"], "version": row["version"], "saved": True,
            "projection_status": "PUBLISHED", "updated_at": stamp(row["updated_at"])}


def update_portal(db, version, aid, sid, data, browser=False):
    only(data, "bio homepage expected_version request_key" if browser else "biography interests expected_version request_key")
    bio_name = "bio" if browser else "biography"
    changes = {}
    if bio_name in data:
        changes["biography"] = None if data[bio_name] is None else text_field(data, bio_name, 1000, 0)
    if "homepage" in data:
        homepage = None if data["homepage"] is None else text_field(data, "homepage", 2048)
        try:
            if homepage:
                parsed = urlsplit(homepage)
                if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
                    raise ValueError("invalid homepage")
        except ValueError as exc:
            raise invalid("homepage") from exc
        changes["homepage"] = homepage
    if "interests" in data:
        interests = data["interests"]
        if not isinstance(interests, list) or len(interests) > 20:
            raise invalid("interests")
        changes["interests"] = [text_field({"interests": s}, "interests", 100) for s in interests]
    if not changes:
        raise invalid(bio_name)
    expected = version_field(data)

    def execute():
        one(db, "scholar", version, sid)
        portal = portal_record(db, sid, aid)
        assert_current(portal, expected)
        values = {**portal, **changes}
        row = db.execute("UPDATE portal SET biography=%s,homepage=%s,interests=%s,version=version+1,updated_at=now() "
                         "WHERE scholar_id=%s RETURNING *",
                         (values["biography"], values["homepage"], Jsonb(values["interests"]), sid)).fetchone()
        audit(db, aid, "portal.update", sid, {"fields": sorted(changes)})
        return maintain(db, version, sid, aid) if browser else mutation(row)

    return idem(db, aid, "portal.update" + (".browser" if browser else ""), {**data, "scholar_id": sid}, execute)


def display(db, version, aid, sid, data, wid=None):
    browser = wid is None
    only(data, "work_ids hidden expected_version request_key" if browser else "visible expected_version request_key")
    expected = version_field(data)
    raw_ids, visible = (data.get("work_ids"), data.get("hidden")) if browser else ([wid], data.get("visible"))
    if (type(visible) is not bool or not isinstance(raw_ids, list) or not 1 <= len(raw_ids) <= 100
            or any(not isinstance(w, str) or not 1 <= len(w) <= 128 or "\0" in w for w in raw_ids)):
        raise invalid("work_ids" if browser else "visible")
    work_ids = sorted(set(raw_ids))
    if browser:
        visible = not visible

    def execute():
        portal = portal_record(db, sid, aid)
        assert_current(portal, expected)
        hidden_ids = display_hidden(db, sid)
        for work_id in work_ids:
            if sid not in one(db, "work", version, work_id)["author_ids"]:
                raise missing()
        changes = [w for w in work_ids if (w in hidden_ids) == visible]
        with db.cursor() as cur:
            cur.executemany("INSERT INTO display_selection VALUES (%s,%s,%s) "
                            "ON CONFLICT(scholar_id,work_id) DO UPDATE SET visible=EXCLUDED.visible",
                            [(sid, w, visible) for w in changes])
        if changes:
            portal = db.execute("UPDATE portal SET version=version+1,updated_at=now() WHERE scholar_id=%s RETURNING *",
                                (sid,)).fetchone()
            audit(db, aid, "portal.display", sid, {"work_ids": changes, "visible": visible})
        return {"changed": len(changes), "version": portal["version"]} if browser else mutation(portal)

    return idem(db, aid, "portal.display", {**data, "scholar_id": sid, "target_ids": work_ids}, execute)


def governance_json(row):
    return {"request_id": row["id"], "work_id": row["work_id"], "state": "PENDING",
            "version": 1, "created_at": stamp(row["created_at"])}


def propose(db, release, aid, data):
    only(data, "work_id expected_version proposed_changes reason request_key")
    wid, expected = text_field(data, "work_id"), version_field(data)
    reason = text_field(data, "reason", 1000)
    changes = data.get("proposed_changes")
    if not isinstance(changes, dict) or not changes:
        raise invalid("proposed_changes")
    only(changes, "title year doi")
    if "title" in changes:
        text_field(changes, "title", 500)
    if changes.get("doi") is not None:
        text_field(changes, "doi", 300)
    year = changes.get("year")
    if year is not None and (type(year) is not int or not 1000 <= year <= 9999):
        raise invalid("year")

    def execute():
        work = one(db, "work", release, wid)
        assert_current(work, expected)
        valid = db.execute("SELECT 1 FROM portal WHERE owner=%s AND scholar_id=ANY(%s)", (aid, work["author_ids"])).fetchone()
        if not valid:
            raise Problem(403, "FORBIDDEN", "Maintainer access is required.")
        row = db.execute("INSERT INTO governance(id,author,work_id,work_version,proposed_changes,reason) "
                         "VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
                         (identifier("gov_"), aid, wid, expected, Jsonb(changes), reason)).fetchone()
        audit(db, aid, "governance.propose", row["id"], {"work_id": wid})
        return governance_json(row)

    return idem(db, aid, "governance.create", data, execute)


def governance(db, aid, rid):
    row = db.execute("SELECT * FROM governance WHERE id=%s AND author=%s", (rid, aid)).fetchone()
    if not row:
        raise missing()
    return governance_json(row)
