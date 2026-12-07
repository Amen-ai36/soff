"""Freeze one bounded, four-type dataset for the A-group ETL acceptance run."""

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from . import nsf, openalex
from .public_sample import check_sample, request_body, request_json, write_sample
from .sources import SourceError


DBLP = "https://sparql.dblp.org/sparql"
DBLP_LICENSE = "https://dblp.org/faq/Under%2Bwhat%2Blicense%2Bis%2Bthe%2Bdata%2Bfrom%2Bdblp%2Breleased.html"
DBLP_QUERY = """PREFIX dblp: <https://dblp.org/rdf/schema#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT ?pub ?title ?year (MIN(STR(?doi)) AS ?doiValue) WHERE {
 ?pub dblp:publishedInStream <https://dblp.org/streams/journals/pvldb>;
      dblp:title ?title; dblp:yearOfPublication ?year.
 FILTER (?year = "2024"^^xsd:gYear)
 OPTIONAL { ?pub dblp:doi ?doi }
} GROUP BY ?pub ?title ?year ORDER BY ?pub LIMIT 50"""

NOBEL = "https://api.nobelprize.org/2.1/nobelPrizes"
NOBEL_LICENSE = "https://www.nobelprize.org/about/terms-of-use-for-api-nobelprize-org-and-data-nobelprize-org/"
EPO = "https://data.epo.org/publication-server/rest/v1.2/patents"
EPO_TERMS = "https://www.epo.org/en/terms-of-use/terms-and-conditions-use-website-european-patent-office"
EPO_IDS = tuple(f"EP{number}NWA1" for number in range(4842200, 4842208))


def _strings(*values):
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError("empty or invalid metadata field")


def dblp_rows(payload):
    try:
        entries = payload["results"]["bindings"]
        if not isinstance(entries, list) or len(entries) > 50:
            raise ValueError
        rows = []
        for item in entries:
            key, title, year = (item[field]["value"] for field in ("pub", "title", "year"))
            _strings(key, title, year)
            if not key.startswith("https://dblp.org/rec/journals/pvldb/") or year != "2024":
                raise ValueError
            doi = item.get("doiValue", {}).get("value")
            rows.append({"id": key, "title": title, "publication_date": int(year), "doi": doi})
        return rows
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", "DBLP 返回的论文样本字段无效") from exc


def nobel_rows(payload):
    try:
        entries = payload["nobelPrizes"]
        if not isinstance(entries, list) or len(entries) > 36:
            raise ValueError
        rows = []
        for item in entries:
            year, category, title = item["awardYear"], item["category"]["en"], item["categoryFullName"]["en"]
            _strings(year, category, title)
            if not year.isdigit() or not 2020 <= int(year) <= 2025:
                raise ValueError
            notice_id = f"nobel-{year}"
            award_no = re.sub(r"[^a-z0-9]+", "-", category.lower()).strip("-")
            _strings(award_no)
            rows.append({"id": f"{notice_id}-{award_no}", "notice_id": notice_id, "award_no": award_no,
                         "category": category, "title": title, "publication_date": year})
        return rows
    except (KeyError, TypeError, ValueError) as exc:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", "Nobel Prize API 返回的奖项样本字段无效") from exc


def epo_row(xml, document_id):
    try:
        root = ElementTree.fromstring(xml)
        office, number, kind = (root.attrib[field] for field in ("country", "doc-number", "kind"))
        if root.tag != "ep-patent-document" or f"{office}{number}NW{kind}" != document_id:
            raise ValueError
        names = {}
        for language, label in zip(root.findall(".//B540/B541"), root.findall(".//B540/B542"), strict=True):
            names[(language.text or "").strip()] = "".join(label.itertext()).strip()
        title = names["en"]
        _strings(title)
        publication_date = datetime.strptime(root.attrib["date-publ"], "%Y%m%d").date().isoformat()
        return {"id": document_id, "patent_office": office, "publication_number": f"{office}{number}{kind}",
                "publication_date": publication_date, "title": title}
    except (ElementTree.ParseError, KeyError, TypeError, ValueError) as exc:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", f"EPO 专利 {document_id} 的书目信息无效") from exc


def _freeze(output, scope, version, approved, *, rows, source_id, kind, endpoint, license_ref, license_url, params):
    if not rows or len({row["id"] for row in rows}) != len(rows):
        raise SourceError("SOURCE_CONTRACT_MISMATCH", f"{source_id} 样本为空或来源标识重复")
    fields = sorted(set(rows[0]) - {"id"})
    source = {"id": source_id, "type": kind, "url": endpoint, "license_ref": license_ref, "approved": approved,
              "policy": {"access": True, "collect": True, "store": True,
                         "store_fields": fields, "display_fields": fields}}
    return write_sample(output, scope, version, rows, source=source, params=params, license_url=license_url)


def capture(output, scope, version, approved):
    target = Path(output).resolve()
    check_sample(target, scope, version, 1, 1)
    dblp_query = {"query": DBLP_QUERY}
    try:
        dblp_payload = request_json(DBLP, dblp_query, "DBLP SPARQL", "application/sparql-results+json")
    except SourceError as exc:
        if not exc.retryable:
            raise
        time.sleep(2)
        dblp_payload = request_json(DBLP, dblp_query, "DBLP SPARQL", "application/sparql-results+json")
    papers = dblp_rows(dblp_payload)
    with TemporaryDirectory(dir=target.parent, prefix="soff-acceptance-") as folder:
        bundle = Path(folder) / "bundle"
        bundle.mkdir()
        sources = {
            "openalex": openalex.freeze(bundle / "openalex", scope, version, 100, approved),
            "nsf": nsf.freeze(bundle / "nsf", scope, version, 25, approved),
        }
        sources["dblp"] = _freeze(bundle / "dblp", scope, version, approved, rows=papers, source_id="dblp",
                                  kind="paper", endpoint=DBLP, license_ref="DBLP-CC0-1.0",
                                  license_url=DBLP_LICENSE, params=dblp_query)
        award_query = {"limit": 36, "nobelPrizeYear": 2020, "yearTo": 2025}
        prizes = nobel_rows(request_json(NOBEL, award_query, "Nobel Prize API"))
        sources["nobel"] = _freeze(bundle / "nobel", scope, version, approved, rows=prizes, source_id="nobel",
                                   kind="award", endpoint=NOBEL, license_ref="Nobel-Prize-API-CC0-1.0",
                                   license_url=NOBEL_LICENSE, params=award_query)
        patents = []
        requested = []
        for document_id in EPO_IDS:
            if requested:
                time.sleep(1)
            endpoint = f"{EPO}/{document_id}/document.xml"
            patents.append(epo_row(request_body(endpoint, {}, "EPO EPS", ("application/xml", "text/xml")), document_id))
            requested.append(endpoint)
        sources["epo"] = _freeze(bundle / "epo", scope, version, approved, rows=patents, source_id="epo",
                                 kind="patent", endpoint=EPO, license_ref="EPO-EPS-Official-Publication-Course",
                                 license_url=EPO_TERMS, params={"documents": requested})
        manifest = {"scope": scope, "version": version, "retrieval": {}, "sources": []}
        counts = {}
        for key, frozen in sources.items():
            counts[key] = frozen["records"]
            if not counts[key]:
                raise SourceError("SOURCE_CONTRACT_MISMATCH", f"{key} 未返回任何验收记录")
            source_manifest = json.loads(Path(frozen["manifest"]).read_text(encoding="utf-8"))
            source = source_manifest["sources"][0]
            source["path"] = f"{key}/{source['path']}"
            manifest["sources"].append(source)
            manifest["retrieval"][key] = source_manifest["retrieval"]
        (bundle / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        bundle.rename(target)
    return {"manifest": str(target / "manifest.json"), "records_by_source": counts, "approved": approved}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--scope", default="real-acceptance")
    parser.add_argument("--version", type=int, default=1)
    parser.add_argument("--approve-display", action="store_true", help="Approve the documented course field set")
    args = parser.parse_args()
    try:
        result = capture(args.output, args.scope, args.version, args.approve_display)
    except (SourceError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
