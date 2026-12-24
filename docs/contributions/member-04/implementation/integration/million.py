"""SPEC-M4-005. Read-only local presentation of the A synthetic bench snapshot."""
import argparse
import json
import re
import sqlite3
import webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
FRONT = HERE.parent / "frontend"
TOTAL = 1_000_000
SIZE = 5


def read_only(path):
    db = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    return db


def entries(source, snapshot):
    rows = source.execute("""
        SELECT work_id, work_type, simulated, projection
        FROM etl_snapshot_entry WHERE snapshot_id=?
    """, (snapshot,))
    for key, kind, simulated, raw in rows:
        work = json.loads(raw)
        n = int(work["external_id"])
        if not (0 <= n < TOTAL and key == work["work_id"] and key
                and kind == work["type"] == "paper" and simulated == 1
                and work["is_simulated"] is True and work["source_id"] == "synthetic"
                and work["license_ref"] == "course-synthetic"
                and work["title"] == f"Simulated work {n}"
                and work["doi"] == f"10.9999/bench-{n}"):
            raise ValueError("Expected the unmodified synthetic bench fixture")
        yield n, key, work["title"], work["doi"]


def build(source_file, output):
    with closing(read_only(source_file)) as source:
        source.execute("BEGIN")
        meta = source.execute("""
            SELECT s.id, s.version, s.manifest_hash, s.published_at
            FROM etl_published p JOIN etl_snapshot s ON s.id=p.snapshot_id
            JOIN etl_task t ON t.id=s.id
            WHERE p.scope='bench' AND s.scope=p.scope AND t.status='SUCCEEDED'
        """).fetchone()
        if not meta:
            raise ValueError("No published bench snapshot")
        # Never replace an existing database, including a previous successful build.
        output.touch(exist_ok=False)
        try:
            with closing(sqlite3.connect(output)) as db, db:
                db.execute("PRAGMA cache_size=-262144")
                db.execute("CREATE TABLE origin(snapshot, version, manifest, published)")
                db.execute("INSERT INTO origin VALUES (?,?,?,?)", meta)
                db.execute("""CREATE TABLE papers(
                    n INTEGER PRIMARY KEY, work_id TEXT NOT NULL, title TEXT NOT NULL, doi TEXT NOT NULL)""")
                db.executemany("INSERT INTO papers VALUES (?,?,?,?)", entries(source, meta[0]))
                db.execute("CREATE UNIQUE INDEX canonical ON papers(work_id)")
                summarize(db)
        except BaseException:
            output.unlink()
            raise


def summarize(db):
    total, low, high = db.execute("SELECT count(*), min(n), max(n) FROM papers").fetchone()
    if (total, low, high) != (TOTAL, 0, TOTAL - 1):
        raise ValueError("Incomplete million-row snapshot")
    snapshot, version, manifest, published = db.execute("SELECT * FROM origin").fetchone()
    return dict(total=total, snapshot=snapshot, version=version, manifest=manifest, published=published)


def search(db, query, page, total):
    term = query.strip().lower()
    if len(term) > 100 or not 1 <= page <= (total + SIZE - 1) // SIZE:
        raise ValueError
    exact = re.fullmatch(r"(?:10\.9999/bench-|simulated work )?([0-9]{1,7})", term)
    if exact:
        where, args = "n=?", (int(exact[1]),)
    elif term:
        where, args = "instr(lower(title),?) OR instr(doi,?)", (term, term)
    else:
        where, args = "", ()
    if where:
        total = db.execute("SELECT count(*) FROM papers WHERE " + where, args).fetchone()[0]
    if page > max(1, (total + SIZE - 1) // SIZE):
        raise ValueError
    start = (page - 1) * SIZE
    fields = "SELECT n, work_id, title, doi FROM papers WHERE "
    if where:
        rows = db.execute(fields + where + " ORDER BY n LIMIT ? OFFSET ?", (*args, SIZE, start))
    else:
        rows = db.execute(fields + "n>=? ORDER BY n LIMIT ?", (start, SIZE))
    items = [dict(n=n, work_id=key, title=title, doi=doi) for n, key, title, doi in rows]
    return dict(total=total, page=page, pageSize=SIZE, items=items)


FILES = {
    "/": (HERE / "million.html", "text/html"),
    "/million.js": (HERE / "million.js", "text/javascript"),
    "/million.css": (HERE / "million.css", "text/css"),
    "/views.js": (FRONT / "src/views.js", "text/javascript"),
    "/styles.css": (FRONT / "styles.css", "text/css"),
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        if self.headers.get("Host") not in {f"{h}:{self.server.server_port}" for h in ("127.0.0.1", "localhost")}:
            return self.send_error(403)
        if url.path in FILES:
            path, mime = FILES[url.path]
            data = path.read_bytes()
        elif url.path == "/catalog":
            try:
                args = parse_qs(url.query, max_num_fields=2)
                with closing(read_only(self.server.database)) as db:
                    page = search(db, args.get("q", [""])[0], int(args.get("page", ["1"])[0]),
                                  self.server.meta["total"])
                data = json.dumps(dict(source=self.server.meta, **page)).encode()
                mime = "application/json"
            except ValueError:
                return self.send_error(400)
            except (sqlite3.Error, OSError):
                return self.send_error(503)
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)


def serve(database, port, launch):
    with closing(read_only(database)) as db:
        meta = summarize(db)
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.database, server.meta = database, meta
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if launch:
            webbrowser.open(url)
        server.serve_forever()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("database", type=Path)
    cli.add_argument("--build-from", type=Path)
    cli.add_argument("--port", type=int, default=17406)
    cli.add_argument("--open", action="store_true")
    options = cli.parse_args()
    if options.build_from:
        build(options.build_from, options.database)
    else:
        serve(options.database, options.port, options.open)
