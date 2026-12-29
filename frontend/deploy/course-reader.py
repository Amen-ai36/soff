"""SPEC-M9-LIVE: SSH-only reader for the frozen B release on its existing ECS."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sys

BASE = Path('/opt/soff-b-m08-joint1')
RELEASE = 'dv_2271609fb58a436fa53526c11269db26'
TYPES = {'paper': 1_000_000, 'project': 25, 'award': 36, 'patent': 8}
PUBLIC_PATH = re.compile(
    r'/api/v1/b/(?:catalog-status|facets|works(?:/[^/]+)?|scholars(?:/[^/]+/portal)?|'
    r'stats/(?:types|institutions|fields|hotspots|collaborations))'
)


def restricted(app):
    def response(start, status, body, *, head=False, headers=()):
        start(status, [('Content-Type', 'application/json'), ('Cache-Control', 'no-store'),
                       ('Content-Length', str(len(body))), *headers])
        return [b'' if head else body]

    def serve(environ, start):
        method, path = environ['REQUEST_METHOD'], environ['PATH_INFO']
        head = method == 'HEAD'
        if method not in ('GET', 'HEAD'):
            return response(start, '405 Method Not Allowed', b'{"code":"METHOD_NOT_ALLOWED"}',
                            headers=(('Allow', 'GET, HEAD'),))
        if path == '/api/v1/b/session':
            return response(start, '200 OK', b'{"user_id":null}', head=head)
        if path != '/ready' and PUBLIC_PATH.fullmatch(path) is None:
            return response(start, '404 Not Found', b'{"code":"NOT_FOUND"}', head=head)
        for header in ('HTTP_COOKIE', 'HTTP_AUTHORIZATION', 'HTTP_X_CSRF_TOKEN', 'HTTP_ORIGIN'):
            environ.pop(header, None)
        return app(environ, start)

    return serve


def main():
    sys.path[:0] = [str(BASE), str(BASE / 'lib'), str(BASE / 'handoff')]
    from b_release_steps import environment
    from backend_b.app import create_app
    from backend_b.catalog import available_version
    from backend_b.cloud import database_url, search_client
    from backend_b.db import open_db
    from backend_b.joint import formal_report
    from waitress import serve

    web = json.loads((BASE / 'credentials' / 'web.json').read_bytes())
    os.environ.update(environment('web', web))
    receipt = json.loads((BASE / 'release.json').read_bytes())
    if (receipt['data_version'] != RELEASE or receipt['types'] != TYPES or
            receipt['formal'] is not True or receipt['ids_match'] is not True or
            receipt['dataset'] != 'soff-scale-1m-v1' or receipt['real'] != sum(TYPES.values()) or
            receipt['simulated'] != 0):
        raise ValueError('Frozen release receipt mismatch')
    dsn = database_url()
    css = search_client()
    source = os.environ['SOFF_ETL_DB']
    # This origin is only used by the app's write guard. The SSH proxy never forwards writes.
    app = create_app(dsn, 'https://127.0.0.1:8081', etl_path=source, search_client=css, formal=True)
    with closing(app.extensions['source_guard']) as guard:
        print('verifying frozen course release', flush=True)
        with open_db(dsn) as db:
            db.execute('SET TRANSACTION READ ONLY')
            version = available_version(db)
            if version['id'] != RELEASE or version['real_count'] != sum(TYPES.values()) or version['simulated_count']:
                raise ValueError('Frozen release is not active')
            guard.check(version['upstream_token'], serving=True)
            report = formal_report(db, source, version, os.environ['SOFF_SHARED_MANIFEST'],
                                   os.environ['SOFF_SHARED_SHA256'], os.environ['SOFF_B_SHA256'])
            if report['types'] != TYPES:
                raise ValueError('Frozen per-type counts mismatch')
            css.check(db, version)
            guard.check(version['upstream_token'], serving=True)
        app.config['FROZEN_RELEASE'] = RELEASE
        print(f'{RELEASE}: {sum(TYPES.values())} real, 0 simulated', flush=True)
        serve(restricted(app), host='127.0.0.1', port=18592, threads=4, max_request_body_size=1024)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        sys.exit(f'Course reader failed: {type(exc).__name__}')
