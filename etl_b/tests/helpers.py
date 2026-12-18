"""测试夹具：在临时目录生成 JSONL 来源、清单（哈希现算）和数据库。全部是合成数据。"""
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from etl_b.tasks import Scheduler

RULE_CASES = Path(__file__).resolve().parents[2] / "docs/contributions/member-07/requirements/fixtures/rule-cases.json"
ALL_FIELDS = ["title", "year", "publication_date", "citation_count", "venue", "abstract", "authors", "domain",
              "doi", "patent", "application_number", "funder", "funder_award_id", "start_date", "end_date",
              "amount", "currency", "notice_id", "category", "award_no", "award_year"]
DISPLAY = ["title", "year", "publication_date", "citation_count", "venue", "authors", "doi"]


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def paper(rid, title, doi=None, year=2020, **extra):
    row = {"id": rid, "title": title, "year": year, "publication_date": f"{year}-05-01"}
    if doi:
        row["doi"] = doi
    row.update(extra)
    return row


def write_source(directory, name, rows, *, approved=True, simulated=True, work_type="paper",
                 store_fields=None, display_fields=None, fmt="jsonl"):
    path = directory / f"{name}.{fmt}"
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return {
        "id": name, "type": work_type, "path": path.name, "format": fmt,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "url": f"https://example.invalid/{name}", "license_ref": "TEST-LICENSE",
        "is_simulated": simulated, "approved": approved, "acquired_at": "2026-12-13T00:00:00Z",
        "policy": {"access": True, "collect": True, "store": True,
                   "store_fields": store_fields or ALL_FIELDS, "display_fields": display_fields or DISPLAY},
    }


def write_csv_source(directory, name, header, lines, *, work_type="paper", bom=False):
    """lines 是已经拼好的 CSV 文本行，便于构造畸形行。"""
    path = directory / f"{name}.csv"
    text = ",".join(header) + "\n" + "".join(line + "\n" for line in lines)
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
    src = write_source(directory, name + "_tmp", [], work_type=work_type)
    src.update(id=name, path=path.name, format="csv", sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
               url=f"https://example.invalid/{name}")
    (directory / f"{name}_tmp.jsonl").unlink()
    return src


def write_manifest(directory, sources, *, scope="demo", version=1, aliases=None, name="manifest.json"):
    path = directory / name
    path.write_text(json.dumps({"scope": scope, "version": version, "sources": sources,
                                "organization_aliases": aliases or {}, "domain_map": {"T:1": "cs"}},
                               ensure_ascii=False), encoding="utf-8")
    return path


class EtlTestCase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="etl-b-test-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.db = str(self.dir / "etl.sqlite3")
        self.clock = Clock()
        self.sched = Scheduler(self.db, clock=self.clock, owner="A")
        self.addCleanup(self.sched.close)

    def scheduler(self, owner):
        other = Scheduler(self.db, clock=self.clock, owner=owner)
        self.addCleanup(other.close)
        return other

    def run_all(self, manifest_path, key="k1", **create):
        task_id = self.sched.create("admin", str(manifest_path), request_key=key, **create)
        result = self.sched.work_once()
        return task_id, result

    def rows(self, sql, *args):
        return [dict(r) for r in self.sched.conn.execute(sql, args)]
