"""Member-7 small-sample CSS index validation (not part of the repo).

Indexes the same 1,000-work ETL sample that was published to RDS into a B-group CSS
index (prefix soff-dev-b) using member-08's mapping candidate, then reconciles counts/IDs.
"""
import datetime
if not hasattr(datetime, "UTC"):
    datetime.UTC = datetime.timezone.utc

import base64
import hashlib
import json
import os
import sqlite3
import ssl
import sys
import unicodedata
import urllib.error
import urllib.request

BASE = "/opt/soff-m7-20261226"
CS = BASE + "/cloud-sample"
sys.path.insert(0, CS + "/code")
sys.path.insert(0, CS + "/py-lib")
sys.path.insert(0, BASE)

from backend_b.import_etl import load

ETL = os.environ.get("SOFF_ETL_SAMPLE", BASE + "/var/sample-1000/etl.sqlite3")
GENERATION = os.environ.get("SOFF_GENERATION", "dv_8e81371a120d46cfb40c959be4168066")


def read_env(path):
    out = {}
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


ENV = read_env("/etc/soff-cloud/soff-b.env")
URL = ENV["ELASTICSEARCH_URL"].rstrip("/")
CTX = ssl.create_default_context(cafile=ENV["SSL_CERT_FILE"])
AUTH = "Basic " + base64.b64encode(("admin:" + os.environ["SOFF_CSS_PASSWORD"]).encode()).decode()
PREFIX = ENV["ELASTICSEARCH_INDEX_PREFIX"]


def req(method, path, body=None, ndjson=False):
    headers = {"Authorization": AUTH}
    data = None
    if body is not None:
        if ndjson:
            data = body.encode("utf-8")
            headers["Content-Type"] = "application/x-ndjson"
        else:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
    r = urllib.request.Request(URL + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(r, context=CTX, timeout=30) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw.decode("utf-8", "replace")[:300]


def etl_state():
    con = sqlite3.connect("file:" + ETL + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    dv = con.execute("SELECT * FROM data_version WHERE status='active'").fetchone()
    ids = [r[0] for r in con.execute(
        "SELECT s.work_id FROM snapshot s JOIN work w ON w.work_id=s.work_id "
        "WHERE s.version_id=? AND w.active=1 ORDER BY s.work_id", (dv["id"],))]
    return dv, ids


def norm(value):
    text = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(text.split())


def make_doc(item, updated):
    title_norm = norm(item["title"])
    doc = {
        "work_id": item["id"], "work_type": item["type"], "title": item["title"],
        "title_norm": title_norm, "keywords_norm": [norm(k) for k in item.get("keywords") or []],
        "year": item.get("year"), "scholar_ids": [a["id"] for a in item.get("authors") or []],
        "institution_ids": [i["id"] for i in item.get("institutions") or []],
        "field_ids": [f["id"] for f in item.get("fields") or []],
        "source_refs": sorted({s["source_id"] for s in item.get("sources") or []}),
        "simulated": bool(item["simulated"]), "aggregate_version": 1,
        "generation_id": GENERATION, "policy_epoch": 0, "updated_at": updated,
        "doi": item.get("doi"),
    }
    if len(title_norm) <= 200:
        doc["title_exact"] = title_norm
    if item.get("abstract"):
        doc["abstract_norm"] = norm(item["abstract"])
    return doc


dv, expected = etl_state()
INDEX = PREFIX + "-m7-sample-real-" + hashlib.sha256(dv["code"].encode()).hexdigest()[:12]
cmd = sys.argv[1]

if cmd == "create":
    mapping = json.load(open(CS + "/es-mapping.json", encoding="utf-8"))["mappings"]
    adapted = []
    for name, spec in mapping["properties"].items():
        if spec.get("type") == "wildcard":
            spec = dict(spec, type="keyword")
            adapted.append(name)
        mapping["properties"][name] = spec
    if len(sys.argv) > 2 and sys.argv[2] == "recreate":
        print("delete", req("DELETE", "/" + INDEX)[0])
    status, body = req("PUT", "/" + INDEX, {"mappings": mapping})
    print(json.dumps({"index": INDEX, "adapted_fields": adapted, "status": status, "result": body.get("result") if isinstance(body, dict) else body,
                      "error": body.get("error", {}).get("type") if isinstance(body, dict) and isinstance(body.get("error"), dict) else None}))
elif cmd == "bulk":
    items, updated, token = load(ETL)
    items = [w for w in items if not w["simulated"]]
    chunk_errors = 0
    sent = 0
    chunks = 0
    for start in range(0, len(items), 1000):
        chunk = items[start:start + 1000]
        lines = []
        for item in chunk:
            lines.append(json.dumps({"index": {"_index": INDEX, "_id": item["id"]}}))
            lines.append(json.dumps(make_doc(item, updated), ensure_ascii=False))
        payload = "\n".join(lines) + "\n"
        status, body = req("POST", "/_bulk", payload, ndjson=True)
        chunks += 1
        if status != 200 or (isinstance(body, dict) and body.get("errors")):
            chunk_errors += 1
            print(json.dumps({"chunk": start, "status": status, "body": str(body)[:300]}))
        sent += len(chunk)
    print(json.dumps({"index": INDEX, "docs": sent, "chunks": chunks, "chunk_errors": chunk_errors}))
elif cmd == "refresh":
    print(json.dumps(req("POST", "/" + INDEX + "/_refresh")[1]))
elif cmd == "verify":
    status, count = req("GET", "/" + INDEX + "/_count")
    ids = []
    after = None
    while True:
        body = {"size": 5000, "_source": ["work_id"], "sort": [{"work_id": "asc"}]}
        if after is not None:
            body["search_after"] = [after]
        status2, res = req("POST", "/" + INDEX + "/_search", body)
        hits = res["hits"]["hits"] if isinstance(res, dict) and "hits" in res else []
        if not hits:
            break
        ids.extend(h["_source"]["work_id"] for h in hits)
        after = hits[-1]["sort"][0]
        if len(hits) < 5000:
            break
    print(json.dumps({
        "index": INDEX, "count_status": status, "count": count.get("count") if isinstance(count, dict) else count,
        "search_total": res.get("hits", {}).get("total", {}).get("value") if isinstance(res, dict) else None,
        "ids_equal": ids == expected, "missing_in_index": len(set(expected) - set(ids)),
        "extra_in_index": len(set(ids) - set(expected)), "first": ids[0] if ids else None,
        "last": ids[-1] if ids else None, "etl_active_works": len(expected)}))
elif cmd == "health":
    print(json.dumps(req("GET", "/_cluster/health")[1]))
elif cmd == "list":
    status, body = req("GET", "/_cat/indices?format=json")
    print(json.dumps([{k: row.get(k) for k in ("index", "health", "status", "docs.count")} for row in body]))
else:
    print("unknown", cmd)
    sys.exit(2)
