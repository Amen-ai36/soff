"""Build a standalone A-group DBLP catalog from a gzip prefix, without full text."""
import argparse
import gzip
import hashlib
import html.entities
import json
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .acceptance import DBLP_LICENSE
from .normalize import doi, orcid, text
from .sources import digest, json_text

SCOPE = "dblp-real"
URL = "https://dblp.uni-trier.de/xml/dblp.xml.gz"
LICENSE = "DBLP-CC0-1.0"
RULE = "dblp-paper-1"


def records(stream):
    # Resolve only the ISO Latin-1 named entities. Never load a remote DTD.
    parser = ET.XMLPullParser(events=("start", "end"))
    root = None
    carry = ""
    while block := stream.read1(262144):
        chunk = carry + block.decode("latin1")
        cut = chunk.rfind(">")
        if cut < 0:
            if len(chunk) > 2_000_000:
                raise ValueError("oversized XML token")
            carry = chunk
            continue
        carry = chunk[cut + 1:]
        chunk = chunk[:cut + 1]
        chunk = re.sub(r"&([a-zA-Z][A-Za-z0-9]+);",
                       lambda m: m[0] if m[1] in ("amp", "quot", "apos", "lt", "gt")
                       else f"&#{html.entities.name2codepoint[m[1]]};", chunk)
        parser.feed(chunk)
        for event, node in parser.read_events():
            if root is None:
                if node.tag != "dblp":
                    raise ValueError("expected DBLP XML")
                root = node
            elif event == "end" and "key" in node.attrib:
                if node.tag in ("article", "inproceedings"):
                    yield node
                root.clear()


def extract(node, counts):
    counts["examined"] += 1
    key = node.get("key", "")
    title = text("".join(node.find("title").itertext())) if node.find("title") is not None else ""
    year = node.findtext("year", "")
    ids = {d for link in node.findall("ee") if (d := doi(link.text))}
    if not title or not key or not re.fullmatch("[1-9][0-9]{3}", year):
        counts["invalid"] += 1
        return
    if len(ids) != 1:
        counts["ambiguous_doi" if ids else "no_doi"] += 1
        return
    authors = []
    for pos, a in enumerate(node.findall("author"), 1):
        name = text(a.text)
        if not name:
            continue
        oid = orcid(a.get("orcid"))
        identity = oid or ["dblp", key, pos]
        authors.append([name, oid, digest(identity)])
    if not authors:
        counts["no_author"] += 1
        return
    identifier = ids.pop()
    work = digest([SCOPE, False, "paper", ["doi", identifier]])
    return (work, key, identifier, title, title.casefold(), int(year), json_text(authors))


def build(source, output, target):
    if target < 1 or output.exists():
        raise ValueError("positive target and a new output path required")
    tmp = output.with_suffix(output.suffix + ".building")
    tmp.touch(exist_ok=False)
    started = time.monotonic()
    counts = Counter()
    with closing(sqlite3.connect(tmp)) as db, source.open("rb") as raw:
        db.execute("PRAGMA cache_size=-262144")
        db.executescript(Path(__file__).with_name("004_real.sql").read_text(encoding="utf-8"))
        with gzip.GzipFile(fileobj=raw) as xml:
            for node in records(xml):
                row = extract(node, counts)
                if not row:
                    continue
                inserted = db.execute("INSERT OR IGNORE INTO paper VALUES(?,?,?,?,?,?,?)", row)
                if not inserted.rowcount:
                    other = db.execute("SELECT folded FROM paper WHERE doi=?", (row[2],)).fetchone()
                    category = "duplicate" if other and other[0] == row[4] else "conflict"
                    counts[category] += 1
                    continue
                counts["accepted"] += 1
                authors = json.loads(row[-1])
                counts["signatures"] += len(authors)
                counts["orcid_signatures"] += sum(bool(a[1]) for a in authors)
                if counts["accepted"] % 50000 == 0:
                    db.commit()
                    print(counts["accepted"], raw.tell(), flush=True)
                if counts["accepted"] == target:
                    break
        if counts["accepted"] != target:
            raise ValueError("insufficient eligible papers")
        size = raw.tell()
        raw.seek(0)
        sha = hashlib.sha256()
        remaining = size
        while remaining:
            block = raw.read(min(remaining, 1048576))
            if not block:
                raise EOFError
            sha.update(block)
            remaining -= len(block)
        db.executescript("""
            CREATE INDEX paper_desc ON paper(year DESC,work_id);
            CREATE INDEX paper_asc ON paper(year,work_id);
            CREATE VIRTUAL TABLE titles USING fts5(folded,content='paper',content_rowid='rowid',tokenize='trigram');
            INSERT INTO titles(titles) VALUES('rebuild');
            INSERT INTO titles(titles,rank) VALUES('integrity-check',1);
        """)
        total, distinct_ids, lo, hi = db.execute(
            "SELECT count(*),count(DISTINCT doi),min(year),max(year) FROM paper").fetchone()
        if total != target or distinct_ids != target or db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("catalog verification failed")
        report = dict(scope=SCOPE, rule=RULE, source=URL, license=LICENSE, license_url=DBLP_LICENSE,
                      built_at=datetime.now(timezone.utc).isoformat(), prefix_bytes=size,
                      prefix_sha256=sha.hexdigest(), counts=dict(counts), year_range=[lo, hi],
                      unique_doi=distinct_ids, real=total, simulated=0, seconds=round(time.monotonic()-started, 3))
        db.execute("INSERT INTO real_release VALUES(?)", (json_text(report),))
        db.commit()
    tmp.rename(output)
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--target", type=int, default=1000000)
    args = cli.parse_args()
    print(json_text(build(args.source, args.output, args.target)))
