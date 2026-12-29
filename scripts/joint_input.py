"""SPEC-SCALE-001: deterministic A/B input candidate. No network calls."""
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from contextlib import closing

from etl.acceptance import NOBEL_LICENSE, EPO_TERMS, DBLP_LICENSE
from etl.nsf import LICENSE_URL
from etl.sources import json_text


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def save(path, data):
    path.write_bytes((json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode())


def build(snapshot, small, folder):
    folder.mkdir(parents=True)
    original = json.loads((small / "manifest.json").read_bytes())
    sources = []
    for entry in original["sources"]:
        name = entry["id"]
        if name not in ("epo", "nsf", "nobel"):
            continue
        path = small / entry["path"]
        if not entry["approved"] or entry["is_simulated"] or sha(path) != entry["sha256"]:
            raise ValueError(name)
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        for row in rows:
            row["year"] = int(row["publication_date"][:4])
            if name == "nobel":
                row["award_year"] = row["year"]
        dest = folder / (name + ".jsonl")
        dest.write_bytes(b"".join((json_text(r)+"\n").encode() for r in rows))
        entry.update(path=dest.name, original_sha256=entry["sha256"], sha256=sha(dest), records=len(rows),
                     acquired_at=original["retrieval"][name]["retrieved_at"],
                     license_url={"epo": EPO_TERMS, "nobel": NOBEL_LICENSE, "nsf": LICENSE_URL}[name])
        sources.append(entry)
    if len(sources) != 3:
        raise ValueError("missing types")
    with closing(sqlite3.connect(snapshot.resolve(strict=True).as_uri()+"?mode=ro", uri=True)) as db:
        release = json.loads(db.execute("SELECT report FROM real_release").fetchone()[0])
        if release["real"] != 1000000 or release["simulated"] or release["license_url"] != DBLP_LICENSE:
            raise ValueError("unexpected paper release")
        dest = folder / "dblp.jsonl"
        count = 0
        with dest.open("xb") as f:
            for key, title, doi, year, authors in db.execute(
                    "SELECT external_id,title,doi,year,authors FROM paper ORDER BY rowid"):
                people = [dict(name=n, orcid=o) if o else dict(name=n) for n,o,_ in json.loads(authors)]
                row = dict(id=key,title=title,doi=doi,year=year,publication_date=str(year),authors=people)
                f.write((json_text(row)+"\n").encode())
                count += 1
        fields = ["title","doi","publication_date","authors"]
        sources.append(dict(id="dblp", type="paper", records=count, url=release["source"],
            acquired_at=release["built_at"], license_ref=release["license"], license_url=DBLP_LICENSE,
            input_prefix_sha256=release["prefix_sha256"], input_prefix_bytes=release["prefix_bytes"],
            original_sha256=sha(snapshot), approved=True, is_simulated=False, format="jsonl",
            path=dest.name,sha256=sha(dest),policy=dict(access=True,collect=True,store=True,
            store_fields=fields,display_fields=fields)))
    name = "soff-scale-1m-v1"
    manifest = dict(scope=name, dataset_version=name, version=1, sources=sources,
                    input_rule="m2-joint-1", status="candidate", simulated=0,
                    real=sum(s["records"] for s in sources))
    if count != 1000000:
        raise ValueError("unexpected paper count")
    save(folder / "manifest.json", manifest)
    print(manifest["real"],sha(folder / "manifest.json"))


if __name__ == "__main__":
    build(*(Path(p) for p in sys.argv[1:]))
