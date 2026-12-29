"""Build the internal calibration input without extracting archive-controlled paths."""
import hashlib
import json
import sys
import zipfile
from itertools import islice
from pathlib import Path

# main, freeze-v1/freeze.json
ARCHIVE = '58424431ef9a146a32ed9d11a8956dc82f88e32f7f7876895f97a106d3eb64fd'
MANIFEST = 'a77a811388a3db272d31b287abce06470247069e29785edc5abd0e3bed5bee28'
SUBSET = '4b0e5965a06055d817c768c4df1c46e08bbd4d8deb85eeae9dcd76b139aaad7b'


def prepare(archive, dest):
    digest = hashlib.sha256()
    with archive.open('rb') as raw:
        for block in iter(lambda: raw.read(1024 * 1024), b''):
            digest.update(block)
        if digest.hexdigest() != ARCHIVE:
            raise ValueError('archive mismatch')
        with zipfile.ZipFile(raw) as z:
            spec = z.read('manifest.json')
            if hashlib.sha256(spec).hexdigest() != MANIFEST:
                raise ValueError('manifest mismatch')
            data = json.loads(spec)
            dest.mkdir(mode=0o700)
            remaining = 10000
            for src in data['sources']:
                name = src['path']
                if Path(name).name != name:
                    raise ValueError('unexpected path')
                with z.open(name) as f:
                    lines = list(islice(f, remaining))
                content = b''.join(lines)
                (dest / name).write_bytes(content)
                src.update(records=len(lines), sha256=hashlib.sha256(content).hexdigest())
                remaining -= len(lines)
    data.update(real=10000, scope=data['scope']+'-10000', parent_sha256=MANIFEST)
    result = (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)+'\n').encode()
    if remaining or hashlib.sha256(result).hexdigest() != SUBSET:
        raise ValueError('calibration mismatch')
    (dest / 'manifest.json').write_bytes(result)
    print('Verified calibration batch', SUBSET)


if __name__ == '__main__':
    prepare(*map(Path, sys.argv[1:]))
