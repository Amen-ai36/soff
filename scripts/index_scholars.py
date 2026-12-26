"""SPEC-M3-DBLP-001. Build a separate, immutable DBLP relationship index."""
import argparse
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from itertools import combinations
from pathlib import Path

from etl.real import SCOPE, RULE
from service.domain import norm


def build(source, target):
    source = Path(source).resolve(strict=True)
    target = Path(target)
    if target.exists():
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        tmp = Path(folder) / "index.sqlite"
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, \
                closing(sqlite3.connect(tmp)) as db:
            raw, = src.execute("SELECT report FROM real_release").fetchone()
            report = json.loads(raw)
            if report["scope"] != SCOPE or report["rule"] != RULE or report["simulated"] or not report["real"]:
                raise ValueError("unexpected DBLP release")
            db.execute("PRAGMA cache_size=-196608")
            db.executescript((Path(__file__).resolve().parents[1] / "service/005_dblp_index.sql").read_text())
            people = {}
            counts = dict(papers=0, signatures=0, participations=0, pairs=0)
            for pid, year, data in src.execute("SELECT rowid,year,authors FROM paper ORDER BY rowid"):
                ids = set()
                for name, _, sid in json.loads(data):
                    if not name or not sid:
                        raise ValueError("invalid signature")
                    if sid not in people:
                        people[sid] = db.execute("INSERT INTO identity VALUES(?,?)", (sid, name)).lastrowid
                    person = people[sid]
                    db.execute("INSERT OR IGNORE INTO spelling VALUES(?,?,?)", (person, name, norm(name)))
                    ids.add(person)
                    counts["signatures"] += 1
                if not ids:
                    raise ValueError("missing signature")
                db.executemany("INSERT INTO signature VALUES(?,?)", ((i, pid) for i in ids))
                db.executemany("INSERT INTO pair VALUES(?,?,?,?)",
                               ((a, b, year, pid) for a, b in combinations(sorted(ids), 2)))
                counts["papers"] += 1
                counts["participations"] += len(ids)
                counts["pairs"] += len(ids) * (len(ids) - 1) // 2
                if counts["papers"] % 100000 == 0:
                    db.commit()
                    print(counts["papers"], flush=True)
            if counts["papers"] != report["real"] or counts["signatures"] != report["counts"]["signatures"]:
                raise ValueError("source count mismatch")
            counts["people"] = len(people)
            people.clear()
            db.executescript("""
                CREATE UNIQUE INDEX works_by_person ON signature(person,paper_id);
                CREATE UNIQUE INDEX supports ON pair(a,b,year,paper_id);
                CREATE VIRTUAL TABLE names USING fts5(folded,person UNINDEXED,tokenize='trigram');
                INSERT INTO names(folded,person) SELECT folded,person FROM spelling;
                INSERT INTO names(names) VALUES('integrity-check');
            """)
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("index failed quick_check")
            db.execute("INSERT INTO release_info VALUES(?,?)", (raw, counts["people"]))
            db.commit()
        os.link(tmp, target)
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.target)))
