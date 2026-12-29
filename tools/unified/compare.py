"""Compare public HTTP responses on the same smoke input. Run from the A checkout."""
import hashlib
import http.client
import json
import os
import sys
import tempfile
from contextlib import ExitStack, closing
from pathlib import Path
from threading import Thread
from urllib.parse import quote

from jsonschema import Draft7Validator
from psycopg.conninfo import conninfo_to_dict
from werkzeug.serving import make_server


def schema_for_tests():
    root = Path(__file__).resolve().parents[2]
    path = root / 'docs/deliverables/04-component-design/models/openapi.json'
    raw = path.read_bytes().replace(b'\r\n', b'\n')
    if hashlib.sha256(raw).hexdigest() != 'ef30981b05bd6b9e58bcb372fab269d65b7b8ed438afabb7d5cf45f7c2477a48':
        raise ValueError('unexpected public contract')

    def nullable(obj):
        if obj.pop('nullable', False) and 'type' in obj:
            obj['type'] = [obj['type'], 'null']
        return obj

    return json.loads(raw, object_hook=nullable)


def probe(server, spec, public):
    report = {}

    def check(name, route, status=200, template=None):
        with closing(http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)) as conn:
            conn.request('GET', '/api/v1' + route)
            response = conn.getresponse()
            data = json.load(response)
        if response.status == 429:
            raise RuntimeError('rate limited')
        operation = spec['paths'][template or route.split('?')[0]]['get']
        target = operation['responses'][str(status)]
        if '$ref' in target:
            target = spec['components']['responses'][target['$ref'].split('/')[-1]]
        schema = target['content']['application/json']['schema']
        validator = Draft7Validator({'components': spec['components'], **schema})
        report[name] = dict(status=response.status, ok=response.status == status and validator.is_valid(data))
        return data

    check('session', '/auth/session')
    page = check('works', '/works?page=1&page_size=20')
    report['works']['ok'] &= page.get('total') == public and len(page.get('items', [])) == public
    if page.get('items'):
        wid = page['items'][0]['work_id']
        item = check('detail', '/works/' + quote(wid, safe=''), template='/works/{work_id}')
        report['detail']['ok'] &= item.get('work_id') == wid
    else:
        report['detail'] = dict(status=None, ok=False)
    check('scholars', '/scholars')
    stats = check('distribution', '/statistics/distributions?dimension=type')
    report['distribution']['ok'] &= stats.get('denominator') == public
    check('hotspots', '/statistics/hotspots')
    check('cooperations', '/statistics/cooperations')
    check('anonymous_claims', '/me/claims', 401)
    check('overlong', '/works?q=' + 'x' * 201, 400)
    check('unknown_query', '/works?unexpected=1', 400)
    check('invalid_years', '/works?year_from=2025&year_to=2020', 400)
    return report


def run(b_root):
    cfg = conninfo_to_dict(os.environ['SOFF_TEST_DATABASE_URL'])
    if (os.getenv('SOFF_DISPOSABLE') != 'yes' or cfg.get('host') != '127.0.0.1'
            or set(cfg) - {'host', 'port', 'dbname', 'user'} or not cfg.get('port')
            or any(os.getenv(k) for k in ('PGHOSTADDR', 'PGSERVICE', 'SOFF_DATABASE_URL'))):
        raise ValueError('disposable loopback database required')
    spec = schema_for_tests()
    sys.path[:0] = [str(Path.cwd()), str(b_root.resolve())]
    from scripts.joint_audit import fixture
    from etl.pipeline import Pipeline
    from service.api import create_server
    from backend_b.app import create_app
    from backend_b.catalog import SourceGuard
    from backend_b.db import open_db
    from backend_b.joint import consume, install_gate
    from backend_b.tests.test_cloud import CloudTests, local_search, clean_local

    with ExitStack() as stack:
        out = Path(stack.enter_context(tempfile.TemporaryDirectory())) / 'smoke'
        smoke = fixture(out)
        # A's check mode stages but does not publish. Publish separately to a local SQLite snapshot.
        with closing(Pipeline(out / 'api.sqlite')) as pipe:
            pipe.run(pipe.create(Path('etl/fixtures/manifest.json')))
        a = create_server(out / 'api.sqlite', port=0)
        stack.callback(a.server_close)
        case = CloudTests()
        stack.callback(case.doCleanups)
        case.setUp()
        src = out / 'b.sqlite'
        install_gate(src)
        with open_db(case.dsn) as db:
            consume(db, src, real_only=False)
        css = local_search()
        stack.callback(clean_local, css)
        with closing(SourceGuard(src)) as guard, open_db(case.dsn) as db:
            css.sync(db, guard, min_real=0)
        app = create_app(case.dsn, 'http://localhost', demo=True, etl_path=src, search_client=css)
        stack.callback(app.extensions['source_guard'].close)
        b = make_server('127.0.0.1', 0, app)
        stack.callback(b.server_close)
        result = {'smoke': smoke}
        for name, server in [('a', a), ('b', b)]:
            thread = Thread(target=server.serve_forever)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)
            result[name] = probe(server, spec, smoke['public_' + name])
        return result


if __name__ == '__main__':
    result = run(Path(sys.argv[1]))
    print(json.dumps(result, indent=2))
    failures = [k for k in 'ab' if not all(v['ok'] for v in result[k].values())]
    sys.exit(1 if failures else 0)
