"""SPEC-M2-REAL-001: archive the exact approved A release, then verify reconstruction."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from contextlib import closing

SOURCE = "8eb60dc02b60a3150627234664fc5bf57a9b15b89d5c5aef6ccbabaa90ef9adc"
DATABASE = "d4df77f177ab40c944a285dff12d950f10e8ae2d4bb51599a4c816e2e25e83b5"
ROOT = "dev/a/datasets/member-02/dblp-real-" + SOURCE[:16] + "/" + DATABASE + "/"
BLOCK = 16 * 1024 * 1024
FILES = {"dblp-source.prefix": SOURCE, "million.sqlite": DATABASE}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def hash_bytes(data):
    return hashlib.sha256(data).hexdigest()


def blocks(path):
    with path.open("rb") as stream:
        while part := stream.read(BLOCK):
            yield part


def freeze(folder, source, database):
    entries = {}
    for name, path in zip(FILES, (source, database)):
        digest = hashlib.sha256()
        parts = []
        for part in blocks(path):
            digest.update(part)
            key = hash_bytes(part)
            (folder / key).write_bytes(part)
            parts.append(key)
        check(digest.hexdigest() == FILES[name], "unexpected release bytes")
        entries[name] = parts
    return json.dumps(entries, sort_keys=True).encode()


def restore(manifest, read, target):
    entries = json.loads(manifest)
    check(entries.keys() == FILES.keys(), "file set differs")
    target.mkdir()
    for name, expected in FILES.items():
        digest = hashlib.sha256()
        check(0 < len(entries[name]) <= 100, "invalid part count")
        with (target / name).open("xb") as stream:
            for key in entries[name]:
                check(len(key) == 64 and all(c in "0123456789abcdef" for c in key), "invalid key")
                data = read(key)
                check(hash_bytes(data) == key, "part mismatch")
                digest.update(data)
                stream.write(data)
        check(digest.hexdigest() == expected, "file mismatch")
    with closing(sqlite3.connect((target / "million.sqlite").resolve().as_uri() + "?mode=ro", uri=True)) as db:
        check(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "integrity")
        check(db.execute("SELECT count(*),count(distinct doi) FROM paper").fetchone() == (1000000, 1000000),
              "count")
        check(db.execute("SELECT count(*) FROM titles WHERE titles MATCH 'learning'").fetchone()[0] == 59670,
              "index")


def archive(folder, manifest, put):
    for name, keys in json.loads(manifest).items():
        for key in keys:
            part = (folder / key).read_bytes()
            check(hash_bytes(part) == key, "changed local block")
            put(key, part)
        print(name, len(keys), flush=True)
    put("manifest.json", manifest)


def main():
    from obs import ObsClient, PutObjectHeader
    cli = argparse.ArgumentParser()
    cli.add_argument("folder", type=Path)
    cli.add_argument("--upload", type=Path, nargs=2, metavar=("PREFIX", "DB"))
    args = cli.parse_args()
    folder = args.folder
    folder.mkdir(exist_ok=True)
    endpoint = os.environ["OBS_ENDPOINT"]
    bucket = os.environ["OBS_BUCKET"]
    check((os.environ["APP_GROUP"], os.environ["OBS_PREFIX"], endpoint, bucket) ==
          ("a", "dev/a/", "https://obs.cn-north-4.myhuaweicloud.com", "soff-team15-data"), "A only")
    client = ObsClient(server=endpoint, security_provider_policy="ECS", timeout=60,
                       ssl_verify="/etc/ssl/certs/ca-certificates.crt", max_redirect_count=0)

    def put(key, data):
        md5 = base64.b64encode(hashlib.md5(data).digest()).decode()
        for attempt in range(3):
            response = client.putContent(bucket, ROOT + key, data, headers=PutObjectHeader(md5=md5))
            if response.status == 200:
                return
            if response.status not in (429, 500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f"PUT failed {response.status}")
            time.sleep(2 ** attempt)

    def read(key):
        response = client.getObject(bucket, ROOT + key, loadStreamInMemory=True)
        check(response.status == 200, f"GET failed {response.status}")
        return response.body.buffer

    try:
        if args.upload:
            manifest = freeze(folder, *args.upload)
            restore(manifest, lambda key: (folder / key).read_bytes(), folder / "local")
            print("local restore OK", flush=True)
            archive(folder, manifest, put)
            (folder / "manifest.json").write_bytes(manifest)
            print("archive OK", hash_bytes(manifest), flush=True)
        else:
            restore(read("manifest.json"), read, folder / "download")
            print("OBS restore OK")
    finally:
        client.close()


if __name__ == "__main__":
    main()
