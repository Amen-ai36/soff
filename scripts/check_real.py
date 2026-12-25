"""Run as python -m scripts.check_real DB. Opens a loopback HTTP server for the test."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Thread
from time import perf_counter
from urllib.parse import urlencode
from urllib.request import urlopen

from service.api import create_server


def require(ok, check):
    if not ok:
        raise ValueError(check)


def check(path, minimum):
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as db:
        report = json.loads(db.execute("SELECT report FROM real_release").fetchone()[0])
        n = db.execute("SELECT count(*) FROM paper").fetchone()[0]
        require(n >= minimum and n == report["real"] == report["unique_doi"], "count")
        require(not db.execute("""SELECT 1 FROM paper WHERE title IS NULL OR title=''
            OR doi IS NULL OR year IS NULL OR external_id IS NULL OR json_array_length(authors)<1 LIMIT 1
        """).fetchone(), "required fields")
        counts = report["counts"]
        require(counts["examined"] == sum(counts.get(k, 0) for k in (
            "accepted", "invalid", "no_author", "no_doi", "ambiguous_doi", "duplicate", "conflict")), "accounting")
        keyword = db.execute("SELECT count(*) FROM paper WHERE instr(folded,'learning')").fetchone()[0]
        top_year = db.execute("SELECT max(year) FROM paper").fetchone()[0]
        year_n = db.execute("SELECT count(*) FROM paper WHERE year=?", (top_year,)).fetchone()[0]
    elapsed = {}
    with create_server(path, port=0) as server:
        runner = Thread(target=server.serve_forever, daemon=True)
        runner.start()

        def read(label, route="works", **params):
            query = urlencode({"scope": "dblp-real", "simulated": "false", **params})
            start = perf_counter()
            with urlopen(f"http://127.0.0.1:{server.server_port}/api/v1/{route}?{query}", timeout=60) as response:
                result = json.load(response)
            elapsed[label] = round(1000 * (perf_counter()-start), 2)
            return result

        try:
            first = read("first")
            require(first["total"] == n and len(first["items"]) == min(n, 20), "first page")
            item = first["items"][0]
            require(item["is_simulated"] is False and item["source_id"] == "dblp", "origin")
            last = read("last", page=first["total_pages"])
            require(len(last["items"]) == (n-1) % 20 + 1, "last page")
            require(not read("past_end", page=first["total_pages"]+1)["items"], "page overflow")
            require(read("detail", "works/"+item["work_id"]) == item, "detail")
            require(read("doi", q=item["doi"])["items"] == [item], "doi")
            require(read("keyword", q="learning")["total"] == keyword and keyword > 0, "keyword")
            require(read("year", year_from=top_year, year_to=top_year)["total"] == year_n, "year")
            require(read("isolated", simulated="true")["total"] == 0, "simulated isolation")
            stats = read("stats", "statistics")
            require(stats["total"] == stats["by_type"]["paper"] == n, "statistics")
        finally:
            server.shutdown()
            runner.join()
    return dict(report=report, pages=first["total_pages"], statistics=stats, learning=keyword,
                last_year=top_year, last_year_count=year_n, sample_doi=item["doi"], local_http_ms=elapsed)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("db", type=Path)
    cli.add_argument("--minimum", type=int, default=1000000)
    args = cli.parse_args()
    print(json.dumps(check(args.db, args.minimum), indent=2))
