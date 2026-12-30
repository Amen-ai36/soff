"""SPEC-A-STATS-01. Same frozen read model as preview, private REST on loopback only."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import sqlite3
import threading
from urllib.parse import parse_qsl, urlsplit

import frozen
from frozen import LOCK, require, sha


def stamp(path):
    if path.is_symlink():
        raise OSError('unexpected symbolic link')
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


class Release:
    """One server lifetime, one authorized immutable file; never cache an authorization."""

    def __init__(self, root):
        self.root = Path(root)
        self.path = self.root / 'frozen.sqlite'
        self.marker = self.root / 'enabled'
        self.freeze = self.root / 'freeze-v1'
        self.files = [self.path, self.marker, self.freeze/'freeze.json',
                      self.freeze/'manifest.json', self.freeze/'queries.json']
        self.identity = [stamp(f) for f in self.files]
        self.guard()
        require(sha(self.freeze/'freeze.json') == LOCK, 'freeze')
        lock = json.loads((self.freeze/'freeze.json').read_bytes())
        for name in ('manifest.json', 'queries.json'):
            require(sha(self.freeze/name) == lock['sha256'][name], 'metadata')
        spec = json.loads((self.freeze/'manifest.json').read_bytes())
        self.dates = {s['id']:s['acquired_at'] for s in spec['sources']}
        require(spec['dataset_version'] == frozen.VERSION and
                all(s['approved'] and not s['is_simulated'] for s in spec['sources']), 'scope')
        self.updated = datetime.fromtimestamp(self.path.stat().st_mtime, timezone.utc).isoformat()
        self.guard()

    def guard(self):
        if (self.marker.read_text('ascii').strip() != LOCK or
                [stamp(f) for f in self.files] != self.identity or
                any(Path(str(self.path) + ext).exists() for ext in ('-wal', '-journal'))):
            raise OSError('withdrawn or changed')

    def work(self, item):
        require(item['is_simulated'] is False and item['data_version'] == frozen.VERSION, 'version')
        source = item['source_id']
        # The M4 projection has no verified entity links. Do not guess people or affiliations.
        return dict(work_id=item['work_id'], type=item['type'], title=item['title'],
                    year=item['year'], doi=item.get('doi') or None,
                    scholar_ids=[], institution_ids=[], field_ids=[],
                    sources=[dict(source_id=source, source_url=None,
                                  observed_at=self.dates[source], simulation=False)],
                    version=1, updated_at=self.updated, simulation=False)

    def lookup(self, db, uri):
        path = urlsplit(uri)
        if not uri.startswith(frozen.PREFIX) or path.fragment or len(uri)>4096:
            return 404, {}
        # A detail URI has no query string. Do not hand an empty field to a
        # strict parser (older urllib versions can reject it as malformed).
        pairs = (parse_qsl(path.query, strict_parsing=True, keep_blank_values=True, max_num_fields=12)
                 if path.query else [])
        route = path.path[len(frozen.PREFIX):]
        if route == 'statistics/distributions':
            kinds = [v for k,v in pairs if k == 'type']
            other = [(k,v) for k,v in pairs if k != 'type']
            params = dict(other)
            if len(other)!=len(params) or params.keys()-{'dimension','query_context','year_from','year_to'}:
                return 400, {}
            status, obj = frozen.distribution(db, params, kinds)
            if status == 200:
                obj['updated_at'] = self.updated
            return status, obj
        params = dict(pairs)
        if len(params)!=len(pairs):
            return 400, {}
        if route == 'works':
            if params.keys()-{'page','page_size','q','sort','year_from','year_to','type','query_context'}:
                return 400, {}
            expected = params.pop('query_context', None)
            key = frozen.context('works', {k:v for k,v in params.items() if k != 'page'})
            if expected is not None and key!=expected:
                return 409, {}
            result = frozen.search(db, params)
            result.update(query_context=key, updated_at=self.updated,
                          items=[self.work(row) for row in result['items']])
            return 200, result
        if re.fullmatch('works/[0-9a-f]{64}',route) and not params:
            # Use the same version-bound detail lookup as the existing SSH reader.
            code, record = frozen.dispatch(db, path.path+'?scope='+frozen.VERSION+
                                           '&simulated=false&data_version='+frozen.VERSION)
            return code, self.work(record) if code==200 else {}
        return 404, {}


class PrivateHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    disable_nagle_algorithm = True
    timeout = 15

    def log_message(self, *args):
        pass

    def do_GET(self):
        srv = self.server
        try:
            if (self.headers.get_all('Host') != ['127.0.0.1:'+str(srv.server_port)] or
                    len(self.headers.get_all('X-Course', [])) != 1 or
                    not secrets.compare_digest(self.headers.get('X-Course','').encode(),srv.token.encode())):
                return self.reply(403, {})
            if self.headers.get('Content-Length') or self.headers.get('Transfer-Encoding'):
                self.close_connection=True
                return self.reply(400,{})
            srv.release.guard()
            try:
                connection = frozen.connect(srv.release.path)
            except ValueError as exc:
                raise RuntimeError('invalid database receipt') from exc
            with closing(connection) as db:
                status, obj = srv.release.lookup(db, self.path)
            srv.release.guard()
        except (OSError,sqlite3.Error,RuntimeError,KeyError,json.JSONDecodeError):
            status, obj = 503, {}
        except ValueError:
            status, obj = 400, {}
        self.reply(status,obj)

    def reply(self, status, obj):
        if status != 200:
            obj = dict(code={400:'INVALID_INPUT',403:'FORBIDDEN',404:'NOT_FOUND',
                             409:'CONFLICT',503:'DEPENDENCY_UNAVAILABLE'}[status],
                       message='无法完成本次读取',trace_id=secrets.token_hex(8))
        body = json.dumps(obj,ensure_ascii=False,separators=(',',':')).encode()
        self.send_response(status)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Cache-Control','private, no-store')
        self.end_headers()
        self.wfile.write(body)


class LocalServer(ThreadingHTTPServer):
    request_queue_size = 32
    allow_reuse_address = False


@contextmanager
def serve(release):
    with LocalServer(('127.0.0.1',0),PrivateHandler) as server:
        server.release = release
        server.token = secrets.token_urlsafe(32)
        thread = threading.Thread(target=server.serve_forever,args=(0.1,),daemon=True)
        thread.start()
        try:
            yield server.server_port,server.token
        finally:
            server.shutdown()
            thread.join()
