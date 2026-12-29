"""Serial, read-only calibration inside the authorized course host, not a load test."""
import hashlib
import http.client
import json
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlencode


def checked(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('unexpected freeze file')
    return json.loads(raw)


def main(folder, port, version):
    lock = checked(folder / 'freeze.json', 'fc10cb697a791d942b6cadade56d92c8e7dbcf5caa97d2718a4295cdca5433ec')
    queries = checked(folder / 'queries.json', lock['sha256']['queries.json'])

    def get(route, **params):
        time.sleep(1.1)  # below the anonymous 60/minute limit, including details
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=15)
        try:
            path = '/api/v1/b/' + route
            if params:
                path += '?' + urlencode(params, quote_via=quote)
            conn.request('GET', path)
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f'stopped on HTTP {response.status}')
            data = json.load(response)
            if not route.startswith('works/') and data['data_version'] != version:
                raise ValueError('version drift')
            return data
        finally:
            conn.close()

    def stats():
        result = get('stats/types')
        if (result['denominator'] != lock['real'] or result['unknown_count'] != 0
                or len(result['groups']) != 4
                or {r['type']: r['count'] for r in result['groups']} != lock['by_type']):
            raise ValueError('distribution mismatch')

    stats()
    totals, filters = [], []
    for f in lock['probes']['filters']:
        data = get('works', **f, page=1, page_size=20)
        if not all(r['type'] == f['type'] and f['year_from'] <= r['year'] <= f['year_to']
                   for r in data['items']):
            raise ValueError('invalid filter result')
        filters.append(data['total'])
    print('filter totals:', filters, flush=True)
    details = 0
    for i, q in enumerate(queries, 1):
        data = get('works', q=q, page=1, page_size=20)
        totals.append(data['total'])
        if len(data['items']) != min(20, data['total']) or any(r['simulated'] for r in data['items']):
            raise ValueError(f'invalid page Q{i:03}')
        if data['items']:
            first = data['items'][0]['id']
            item = get('works/' + quote(first, safe=''))
            if item['id'] != first or item['simulated']:
                raise ValueError(f'invalid detail Q{i:03}')
            details += 1
        if i % 10 == 0:
            print(f'Q{i:03} checked', flush=True)
    stats()
    print(json.dumps(dict(version=version, totals=totals, details=details, filters=filters,
                          different=[i for i, (x, y) in enumerate(zip(totals, lock['calibration']['title_hits']), 1)
                                     if x != y])))
    if totals[-1] or filters != lock['calibration']['filter_totals']:
        raise ValueError('Q100 or filter mismatch')


if __name__ == '__main__':
    main(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3])
