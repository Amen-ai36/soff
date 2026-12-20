#!/usr/bin/env python3
"""SPEC-M5-OPS-002：一致性备份和隔离恢复校验，不覆盖运行数据库。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from datetime import datetime, timezone
from urllib.parse import quote


DEFAULT_DATABASES = (
    Path("/var/lib/softwork-a/soff.sqlite3"),
    Path("/var/lib/soff-m4/demo.db"),
)


def integrity(connection):
    result = connection.execute("PRAGMA integrity_check").fetchall()
    if result != [("ok",)]:
        raise RuntimeError("SQLite integrity check failed")


def readonly(path):
    return sqlite3.connect("file:" + quote(str(path.resolve()), safe="/") + "?mode=ro", uri=True, timeout=30)


def backup_one(source, destination):
    # SQLite backup API 生成一致性快照，不能用 cp 直接复制正在写入的数据库。
    with readonly(source) as live, sqlite3.connect(destination) as snapshot:
        live.backup(snapshot, pages=256, sleep=0.1)
        integrity(snapshot)
    os.chmod(destination, 0o600)
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    # 恢复演练在临时目录中新建数据库；绝不把备份写回服务使用的路径。
    with tempfile.TemporaryDirectory(prefix="soff-restore-check-") as temporary:
        restored = Path(temporary) / "restored.sqlite3"
        with readonly(destination) as snapshot, sqlite3.connect(restored) as target:
            snapshot.backup(target)
            integrity(target)
            original_dump = list(snapshot.iterdump())
            restored_dump = list(target.iterdump())
            if original_dump != restored_dump:
                raise RuntimeError("restored database differs from backup")
    return {"file": destination.name, "sha256": digest, "bytes": destination.stat().st_size,
            "integrity": "ok", "isolated_restore": "ok"}


def create_backup(sources, output_root):
    output_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    # mkdtemp 不覆盖旧目录，也不会跟随攻击者预先建立的同名路径。
    folder = Path(tempfile.mkdtemp(prefix=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-"),
                                  dir=output_root))
    results = []
    for index, source in enumerate(sources):
        if not source.is_file():
            raise FileNotFoundError("required database missing: " + str(source))
        results.append(backup_one(source, folder / (str(index) + "-" + source.name)))
    report = {"created_utc": datetime.now(timezone.utc).isoformat(), "ok": True,
              "databases": results, "scope": "same-host SQLite backup and isolated restore only"}
    (folder / "manifest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    return folder


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, action="append", help="repeat to override the two known ECS databases")
    parser.add_argument("--output", type=Path, default=Path("/var/backups/soff"))
    args = parser.parse_args()
    os.umask(0o077)
    create_backup(args.source or DEFAULT_DATABASES, args.output)
