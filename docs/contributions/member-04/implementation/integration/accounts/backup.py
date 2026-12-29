"""Encrypted online backups. Restore always creates a new file in a private directory."""
import argparse
import hashlib
import os
import re
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MAGIC = b'SOFF-A1'
BLOCK = 1024 * 1024
TABLES = {'users', 'claims', 'profiles', 'saved', 'searches', 'feedback', 'audit', 'sessions'}


def check(path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as con:
        if con.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or con.execute(
                'PRAGMA foreign_key_check').fetchone():
            raise ValueError('invalid database')
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not TABLES <= tables or con.execute('SELECT 1 FROM sessions LIMIT 1').fetchone():
            raise ValueError('invalid tables or active session')
        if con.execute("""SELECT 1 FROM profiles p WHERE NOT EXISTS
            (SELECT 1 FROM claims c WHERE c.sid=p.sid AND c.name=p.owner AND status='APPROVED')
            OR NOT EXISTS (SELECT 1 FROM users u WHERE u.name=p.owner) LIMIT 1""").fetchone():
            raise ValueError('invalid portal ownership')
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(BLOCK), b''):
            digest.update(chunk)
    return digest.digest()


def stream(src, dest, cipher, remaining):
    cipher.authenticate_additional_data(MAGIC)
    while remaining > 0:
        data = src.read(min(remaining, BLOCK))
        if not data:
            raise ValueError('truncated file')
        dest.write(cipher.update(data))
        remaining -= len(data)
    dest.write(cipher.finalize())
    dest.flush()
    os.fsync(dest.fileno())


def restore(archive, key, target):
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        candidate = Path(tmp).absolute() / 'restored.sqlite'
        with archive.open('rb') as src, candidate.open('xb') as dest:
            if src.read(len(MAGIC)) != MAGIC:
                raise ValueError('invalid backup')
            iv = src.read(12)
            start = src.tell()
            end = src.seek(-16, os.SEEK_END)
            tag = src.read(16)
            src.seek(start)
            stream(src, dest, Cipher(algorithms.AES(key), modes.GCM(iv, tag)).decryptor(), end-start)
        digest = check(candidate)
        os.chmod(candidate, 0o600)
        os.link(candidate, target)  # atomic, refuses existing files and symlinks
        return digest


def backup(database, key, folder):
    name = 'accounts-'+str(time.time_ns())+'.gcm'
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        base = Path(tmp).absolute()
        copy, archive = base / 'snapshot.sqlite', base / name
        with closing(sqlite3.connect(database.resolve(strict=True).as_uri()+'?mode=ro', uri=True)) as live:
            with closing(sqlite3.connect(copy, isolation_level=None)) as snapshot:
                live.backup(snapshot, pages=256)
                snapshot.execute('PRAGMA journal_mode=DELETE')
                snapshot.execute('PRAGMA secure_delete=ON')
                snapshot.execute('DELETE FROM sessions')
                snapshot.execute('VACUUM')
        digest = check(copy)
        iv = os.urandom(12)
        cipher = Cipher(algorithms.AES(key), modes.GCM(iv)).encryptor()
        with copy.open('rb') as src, archive.open('xb') as dest:
            dest.write(MAGIC+iv)
            stream(src, dest, cipher, copy.stat().st_size)
            dest.write(cipher.tag)
            dest.flush()
            os.fsync(dest.fileno())
        os.chmod(archive, 0o600)
        if digest != restore(archive, key, base / 'verify.sqlite'):
            raise ValueError('restore mismatch')
        os.link(archive, folder / name)
    if os.name == 'posix':
        fd = os.open(folder, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    for old in folder.glob('accounts-*.gcm'):
        if re.fullmatch(r'accounts-\d{19}\.gcm', old.name) and old.stat().st_mtime < time.time()-7*86400:
            old.unlink()
    return folder / name


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['backup', 'restore'])
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--key', type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    secret = args.key.read_bytes()
    if len(secret) != 32:
        parser.error('expected a 32-byte key')
    if args.action == 'backup':
        print('Verified', backup(args.source, secret, args.destination).name)
    else:
        restore(args.source, secret, args.destination)
        print('Verified isolated restore')
