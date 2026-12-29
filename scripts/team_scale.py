"""Loopback-only, synthetic B integration run. Requires an empty disposable PostgreSQL instance and ES."""
import concurrent.futures as cf
import json, math, os, secrets, sys, tempfile, threading, time
from pathlib import Path
from http.client import HTTPConnection

from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg import sql
from waitress import create_server
from backend_b.db import open_db
from backend_b.tests.benchmark_cloud import generate, measure
from backend_b.tests.read_load import local_run


def burst(port, rid, count, out):
    gate = threading.Barrier(30, timeout=12)

    def read(i):
        op, url, key = ('search', '/api/v1/works?q=Graph&page_size=20', 'total') if i < 24 else (
            'stats', '/api/v1/statistics/distributions?dimension=type', 'denominator')
        con = HTTPConnection('127.0.0.1', port, timeout=15)
        gate.wait()
        begin = time.perf_counter()
        ok, code = False, 0
        try:
            con.request('GET', url)
            res = con.getresponse()
            code = res.status
            data = json.loads(res.read())
            ok = (code == 200 and data.get('data_version') == rid and data.get(key) == count
                  and (len(data['items']) == 20 if op == 'search' else
                       sum(item['count'] for item in data['groups']) == count))
        except (OSError, ValueError, KeyError, TypeError):
            pass
        finally:
            con.close()
        return dict(op=op, ok=ok, status=code, ms=round(1000 * (time.perf_counter() - begin), 2))
    with cf.ThreadPoolExecutor(30) as exe:
        samples = list(exe.map(read, range(30)))
    result = dict(scope='loopback, synthetic, one synchronized burst', real=0,
                  simulated=count, samples=samples, failures=sum(not r['ok'] for r in samples))
    for kind in ('search', 'stats'):
        latency = sorted(r['ms'] for r in samples if r['op'] == kind and r['ok'])
        result[kind] = dict(success=len(latency), p95_ms=latency[math.ceil(.95*len(latency))-1] if latency else None)
    (out/'burst.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    return not result['failures']


def run(out):
    base = os.environ['SOFF_TEST_DATABASE_URL']
    conn = conninfo_to_dict(base)
    if (conn.get('host') != '127.0.0.1' or conn.get('hostaddr') or conn.get('service')
            or os.environ.get('PGHOSTADDR') or os.environ.get('PGSERVICE')
            or os.environ.get('SOFF_DISPOSABLE') != 'yes' or not os.environ.get('SOFF_TEST_ES_PORT')):
        raise SystemExit('Only on a disposable loopback test stack with SOFF_DISPOSABLE=yes.')
    out.mkdir(parents=True, exist_ok=False)
    count = 1000000
    def workload(app, rid):
        server = create_server(app, host='127.0.0.1', port=0, threads=8)
        th = threading.Thread(target=server.run, daemon=True)
        th.start()
        try:
            ok = burst(server.effective_port, rid, count, out)
            result = local_run(f'http://127.0.0.1:{server.effective_port}', rid, count, out/'steady')
            if not ok or not result['within_limits']:
                raise SystemExit('One or more local checks failed.')
        finally:
            server.close()
    schema = 'team_local_' + secrets.token_hex(8)
    with open_db(base) as db:
        db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    try:
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp)/'sample.sqlite3'
            generate(file, count)
            measure(file, make_conninfo(base, options='-csearch_path='+schema), count, True, workload)
    finally:
        with open_db(base) as db:
            db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

if __name__ == '__main__':
    run(Path(sys.argv[1]))
