"""SPEC-SCALE-001: offline checks for the versioned inputs, not a service test."""

import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path


ROOT = Path(__file__).resolve().parent
FREEZE_SHA256 = 'fc10cb697a791d942b6cadade56d92c8e7dbcf5caa97d2718a4295cdca5433ec'


def check(condition, label):
    if not condition:
        raise ValueError(label)


def verify_hash(path, expected):
    with path.open('rb') as stream:
        check(hashlib.file_digest(stream, 'sha256').hexdigest() == expected, path.name)


def tokens(text):
    return unicodedata.normalize('NFKC', text).casefold().split()


def calibrate(folder, sources, queries, probes):
    # Substring AND on titles only: a reference, not a model of CSS ranking.
    terms = [tokens(q) for q in queries]
    counts = [0] * len(terms)
    filtered = [0] * len(probes['filters'])
    author_rows = {n: i for pair in probes['homonyms'] for n, i in pair}
    names = {}
    for entry in sources:
        path = folder / entry['path']
        verify_hash(path, entry['sha256'])
        targets = [(i, p) for i, p in enumerate(probes['filters']) if p['type'] == entry['type']]
        rows = 0
        with path.open('rb') as stream:
            for rows, line in enumerate(stream, 1):
                row = json.loads(line)
                title = ' '.join(tokens(row['title']))
                for i, words in enumerate(terms):
                    if words[0] in title and all(w in title for w in words[1:]):
                        counts[i] += 1
                for i, p in targets:
                    if p['year_from'] <= row['year'] <= p['year_to']:
                        filtered[i] += 1
                if entry['id'] == 'dblp' and rows in author_rows:
                    names[rows] = row['authors'][author_rows[rows] - 1]['name']
        check(rows == entry['records'], path.name + ' row count')
    for pair in probes['homonyms']:
        left, right = (names[line] for line, _ in pair)
        check(left != right and re.sub(r' [0-9]{4}$', '', left) == re.sub(r' [0-9]{4}$', '', right),
              'DBLP homonym pair')
    return {'title_hits': counts, 'filter_totals': filtered}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, help='directory containing the six original files')
    parser.add_argument('--zip', type=Path, help='original controlled archive')
    args = parser.parse_args()
    verify_hash(ROOT / 'freeze.json', FREEZE_SHA256)
    lock = json.loads((ROOT / 'freeze.json').read_bytes())
    for filename, digest in lock['sha256'].items():
        verify_hash(ROOT / filename, digest)
    common = json.loads((ROOT / 'manifest.json').read_bytes())
    derived = json.loads((ROOT / 'manifest-b.json').read_bytes())
    queries = json.loads((ROOT / 'queries.json').read_bytes())
    check(common['dataset_version'] == derived['dataset_version'] == lock['dataset_version'], 'version')
    check(derived['converted_from_manifest_sha256'] == lock['sha256']['manifest.json'], 'B origin')
    check({s['type']: s['records'] for s in common['sources']} == lock['by_type'], 'type counts')
    check(sum(lock['by_type'].values()) == common['real'] == lock['real']
          and common['simulated'] == lock['simulated'] == 0,
          'real/simulated')
    check(len(queries) == len(set(queries)) == len(lock['calibration']['title_hits']) == 100, 'query count')
    check(all(0 < len(q) <= 200 and 0 < len(' '.join(tokens(q))) <= 200 for q in queries), 'query length')
    compact = json.dumps(queries, separators=(',', ':')).encode()
    check(hashlib.sha256(compact).hexdigest() == lock['b_queries_sha256'], 'B query digest')
    print('OK: frozen metadata and 100 queries')
    if args.zip:
        verify_hash(args.zip, lock['archive_sha256'])
        print('OK: archive SHA-256')
    if args.input:
        for filename in ('manifest.json', 'manifest-b.json'):
            verify_hash(args.input / filename, lock['sha256'][filename])
        actual = calibrate(args.input, common['sources'], queries, lock['probes'])
        check(actual == lock['calibration'], 'query calibration')
        print('OK: six input files, row counts, title hits, filters and homonym pairs')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(f'FAILED: {error}') from error
