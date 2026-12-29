"""Versioned public works projection for CSS / Elasticsearch 7.10.2."""
import base64
import http.client
import json
import re
import ssl
from contextlib import closing
from pathlib import Path

from .catalog import batches, normalized
from .db import Problem, identifier, stamp

MAPPING = (Path(__file__).resolve().parents[1] /
           "docs/contributions/member-08/component-design/data/elasticsearch-mapping.json")


def unavailable():
    return Problem(503, "DEPENDENCY_UNAVAILABLE", "The search index is unavailable or out of sync.")


def chunks(value):
    # UTF-8 terms stay below the Lucene byte limit. Even a 200-codepoint token
    # crossing a boundary is present in at least one chunk.
    return [value[i:i + 8000] for i in range(0, len(value), 7800)]


def projection(item, version):
    title = normalized(item["title"])
    doc = {"work_id": item["id"], "work_type": item["type"], "year": item.get("year"),
           "title_norm": chunks(title),
           "keywords_norm": chunks(normalized(" ".join(item.get("keywords") or []))),
           "abstract_norm": chunks(normalized(item.get("abstract") or "")),
           "field_ids": [field["id"] for field in item["fields"]],
           "institution_ids": [inst["id"] for inst in item["institutions"]],
           "scholar_ids": item["author_ids"], "aggregate_version": item["version"],
           "generation_id": version["id"], "simulated": item["simulated"],
           "updated_at": stamp(version["published_at"])}
    if len(title) <= 200:
        doc["title_exact"] = title
    return doc


def query_body(version, criteria, query, order):
    filters = [{"term": {"generation_id": version["id"]}}]
    for key in ("type", "institution_ids", "field_ids"):
        if criteria[key]:
            filters.append({"terms": {"work_type" if key == "type" else key: criteria[key]}})
    years = {op: criteria[k] for k, op in (("year_from", "gte"), ("year_to", "lte")) if criteria[k]}
    if years:
        filters.append({"range": {"year": years}})
    must = []
    for token in sorted(set(query.split())):
        pattern = "*" + re.sub(r"([\\*?])", r"\\\1", token) + "*"
        matches = [{"constant_score": {"filter": {"wildcard": {field: {"value": pattern}}},
                                       "boost": weight}}
                   for field, weight in (("title_norm", 5), ("keywords_norm", 3), ("abstract_norm", 1))]
        must.append({"bool": {"should": matches, "minimum_should_match": 1}})
    boolean = {"filter": filters, "must": must}
    sort = []
    if query and order == "relevance":
        # Strictly greater than the maximum possible non-exact score.
        boolean["should"] = [{"constant_score": {"filter": {"term": {"title_exact": query}},
                                                 "boost": 9 * len(must) + 1}}]
        sort.append({"_score": "desc"})
    sort.extend([{"year": {"order": "asc" if order == "year_asc" else "desc", "missing": "_last"}},
                 {"work_id": "asc"}])
    return {"query": {"bool": boolean}, "sort": sort, "track_total_hits": True, "_source": False}


def checked_hits(result):
    hits = result.get("hits", {})
    total = hits.get("total", {})
    if (result.get("timed_out") is not False or result.get("_shards", {}).get("failed") != 0
            or total.get("relation") != "eq" or not isinstance(total.get("value"), int)
            or not isinstance(hits.get("hits"), list)):
        raise unavailable()
    return total["value"], hits["hits"]


def _unique_alias_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise unavailable()
    return result


class SearchClient:
    def __init__(self, host, port, ca, prefix, user, password):
        self.host, self.port = host, port
        self.context = ssl.create_default_context(cafile=ca)
        self.prefix = prefix + "-m8-"
        self.alias = self.prefix + "current"
        auth = base64.b64encode(f"{user}:{password}".encode()).decode()
        self.headers = {"Authorization": "Basic " + auth}

    def connect(self):
        return http.client.HTTPSConnection(self.host, self.port, timeout=25, context=self.context)

    def request(self, method, path, body=None, *, absent=False, alias_metadata=False):
        binary = isinstance(body, bytes)
        if body is not None and not binary:
            body = json.dumps(body, ensure_ascii=False).encode()
        headers = {**self.headers, "Content-Type": "application/x-ndjson" if binary else "application/json"}
        try:
            with closing(self.connect()) as conn:
                conn.request(method, "/" + path, body, headers)
                response = conn.getresponse()
                if alias_metadata:
                    # Never interpret a denied, missing, partial or ambiguous reply as an empty slot.
                    if response.status != 200:
                        raise unavailable()
                    raw = response.read(1048577)
                    if len(raw) > 1048576:
                        raise unavailable()
                    return json.loads(raw, object_pairs_hook=_unique_alias_object)
                if absent and response.status == 404:
                    return {}
                if not 200 <= response.status < 300:
                    raise unavailable()
                result = json.load(response)
                if not isinstance(result, dict) or result.get("_shards", {}).get("failed", 0):
                    raise unavailable()
                return result
        except (http.client.HTTPException, OSError, ValueError, RecursionError) as exc:
            raise unavailable() from exc

    def targets(self):
        # SPEC-M8-JOINT: only ask for metadata in this deployment. Never retry globally.
        # The legacy prefix must not expand into slots owned by other deployments.
        if self.alias != self.prefix + "current":
            raise unavailable()
        if self.prefix == "soff-dev-b-m8-":
            pattern = self.prefix + "idx_*"
        elif re.fullmatch(r"soff-dev-b-m8-[a-z][a-z0-9-]{0,23}-", self.prefix):
            pattern = self.prefix + "*"
        elif not hasattr(self, "host") and re.fullmatch(r"m8-test-[0-9a-f]{16}-", self.prefix):
            # Existing isolated loopback test adapter.
            pattern = self.prefix + "*"
        else:
            raise unavailable()
        path = pattern + "/_alias?expand_wildcards=all&allow_no_indices=true&ignore_unavailable=false"
        names = self.request("GET", path, alias_metadata=True)
        if not isinstance(names, dict):
            raise unavailable()
        targets = []
        for name, metadata in names.items():
            if (not re.fullmatch(re.escape(self.prefix) + r"idx_[0-9a-f]{32}", name)
                    or not isinstance(metadata, dict) or set(metadata) != {"aliases"}):
                raise unavailable()
            # The new index is unaliased until sync() switches over. Older ones remain unaliased.
            aliases = metadata["aliases"]
            if aliases == {}:
                continue
            if aliases != {self.alias: {}} or targets:
                raise unavailable()
            targets.append(name)
        return targets

    def check(self, db, version, *, serving=False):
        row = db.execute("SELECT index_name FROM b_search_job WHERE release_id=%s AND indexed_at IS NOT NULL",
                         (version["id"],)).fetchone()
        # During an alias swap the DB still pins the previous verified index.
        if (not row or not re.fullmatch(re.escape(self.prefix) + r"idx_[0-9a-f]{32}", row["index_name"] or "")
                or (not serving and self.targets() != [row["index_name"]])):
            raise unavailable()
        version["css_index"] = row["index_name"]
        count = self.request("POST", version["css_index"] + "/_count",
                             {"query": {"term": {"generation_id": version["id"]}}})
        if count.get("count") != version["real_count"] + version["simulated_count"]:
            raise unavailable()

    def search(self, version, criteria, query, order, page, size):
        # Pin the verified concrete index even if the alias changes mid-request.
        path = version["css_index"] + "/_search"
        body = query_body(version, criteria, query, order)
        skip = (page - 1) * size
        if skip + size <= 10000:
            body["from"] = skip
            skip = 0
        while True:
            body["size"] = min(2000, skip) if skip else size
            total, hits = checked_hits(self.request("POST", path, body))
            if total > version["real_count"] + version["simulated_count"]:
                raise unavailable()
            if (page - 1) * size >= total:
                return [], total
            if not skip:
                if len(hits) != min(size, total - (page - 1) * size):
                    raise unavailable()
                return [h["_id"] for h in hits], total
            if len(hits) != body["size"] or not hits[-1].get("sort"):
                raise unavailable()
            skip -= len(hits)
            body["search_after"] = hits[-1]["sort"]

    def bulk(self, index, rows, version):
        lines = bytearray()
        count = 0
        for row in rows:
            item = row["payload"]
            for obj in ({"index": {"_id": item["id"]}}, projection(item, version)):
                lines.extend(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode() + b"\n")
            count += 1
            if len(lines) >= 4 * 1024 * 1024:
                self.send_batch(index, lines, count)
                lines.clear()
                count = 0
        if count:
            self.send_batch(index, lines, count)

    def send_batch(self, index, lines, count):
        result = self.request("POST", index + "/_bulk", bytes(lines))
        if (result.get("errors") is not False or len(result.get("items", [])) != count
                or any(x.get("index", {}).get("status") not in (200, 201) for x in result["items"])):
            raise unavailable()

    def reconcile(self, db, index, version):
        counts = [0, 0]
        body = {"sort": [{"work_id": "asc"}], "track_total_hits": True,
                "_source": ["work_id", "generation_id", "simulated", "work_type", "aggregate_version"], "size": 2000}
        expected = version["real_count"] + version["simulated_count"]
        with db.cursor(name="b_reconcile") as rows:
            rows.execute("""SELECT id, (payload->>'simulated')::boolean AS simulated,
                                   payload->>'type' AS kind, (payload->>'version')::int AS revision
                            FROM work WHERE release_id=%s ORDER BY id COLLATE "C" """, (version["id"],))
            rows.itersize = 2000
            expected_rows = iter(rows)
            while True:
                total, hits = checked_hits(self.request("POST", index + "/_search", body))
                if total != expected:
                    raise unavailable()
                for hit in hits:
                    row = next(expected_rows, None)
                    doc = hit["_source"]
                    if (not row or row["id"] != doc.get("work_id") or row["id"] != hit["_id"]
                            or version["id"] != doc.get("generation_id")
                            or row["kind"] != doc.get("work_type") or row["revision"] != doc.get("aggregate_version")
                            or row["simulated"] is not doc.get("simulated")):
                        raise unavailable()
                    counts[int(row["simulated"])] += 1
                if len(hits) < body["size"]:
                    break
                body["search_after"] = hits[-1]["sort"]
            if next(expected_rows, None) or counts != [version["real_count"], version["simulated_count"]]:
                raise unavailable()

    def sync(self, db, guard, *, rebuild=False, batch_size=500, min_real=10000):
        from .catalog import available_version

        db.execute("SELECT pg_advisory_xact_lock(8203)")
        db.execute("SELECT pg_advisory_xact_lock_shared(8202)")
        candidate = db.execute("SELECT r.* FROM release r JOIN b_search_job j ON j.release_id=r.id "
                               "WHERE j.pending").fetchone()
        version = candidate or available_version(db)
        rid = version["id"]
        if candidate and not guard:
            raise unavailable()
        if guard:
            if (not version["upstream_token"] or version["real_count"] < min_real
                    or (min_real and version["simulated_count"])):
                raise ValueError("A validated real release is required.")
            guard.check(version["upstream_token"])
        job = db.execute("SELECT * FROM b_search_job WHERE release_id=%s FOR UPDATE", (rid,)).fetchone()
        if not job:
            raise unavailable()
        if job["indexed_at"] and not rebuild:
            self.check(db, version)
            return rid
        index = self.prefix + identifier("idx_")
        mapping = json.loads(MAPPING.read_text(encoding="utf8"))
        if not self.request("PUT", index, mapping).get("acknowledged"):
            raise unavailable()
        with db.cursor(name="b_css_export") as rows:
            rows.itersize = batch_size
            rows.execute("SELECT payload FROM work WHERE release_id=%s ORDER BY id", (rid,))
            for batch in batches(rows, batch_size):
                self.bulk(index, batch, version)
        self.request("POST", index + "/_refresh")
        if not self.request("PUT", index + "/_settings", {"index.blocks.write": True}).get("acknowledged"):
            raise unavailable()
        self.reconcile(db, index, version)
        if guard:
            guard.check(version["upstream_token"])
        actions = [{"remove": {"index": name, "alias": self.alias}} for name in self.targets()]
        actions.append({"add": {"index": index, "alias": self.alias}})
        if not self.request("POST", "_aliases", {"actions": actions}).get("acknowledged"):
            raise unavailable()
        db.execute("UPDATE b_search_job SET indexed_at=now(),index_name=%s,pending=false WHERE release_id=%s",
                   (index, rid))
        self.check(db, version)
        if candidate:
            guard.check(version["upstream_token"])
            db.execute("UPDATE release SET active=false WHERE active")
            db.execute("UPDATE release SET active=true WHERE id=%s", (rid,))
        return rid
