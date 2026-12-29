import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from cryptography.exceptions import InvalidTag
from backup import backup, restore


class BackupTests(unittest.TestCase):
    def test_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db, target = root / 'live', root / 'copy'
            key = os.urandom(32)
            with closing(sqlite3.connect(db, isolation_level=None)) as live:
                live.executescript(Path(__file__).with_name('001.sql').read_text())
                live.executescript("""
                  INSERT INTO users VALUES('reader','demo','private-hash','user',1);
                  INSERT INTO claims(name,sid,status) VALUES('reader','p','APPROVED');
                  INSERT INTO profiles(sid,owner) VALUES('p','reader');
                  INSERT INTO claims(name,sid,proof) VALUES('reader','q',x'010203');
                  INSERT INTO sessions VALUES('old','reader',123);
                  INSERT INTO saved VALUES('reader','w','work');
                """)
                archive = backup(db, key, root)
                self.assertNotIn(b'private-hash', archive.read_bytes())
                restore(archive, key, target)
                with self.assertRaises(FileExistsError):
                    restore(archive, key, db)
                self.assertEqual(live.execute('SELECT id FROM sessions').fetchone(), ('old',))
                with closing(sqlite3.connect(target)) as restored:
                    self.assertFalse(restored.execute('SELECT 1 FROM sessions').fetchone())
                    self.assertEqual(restored.execute('SELECT owner FROM profiles').fetchone(), ('reader',))
                    self.assertEqual(restored.execute('SELECT title FROM saved').fetchone(), ('work',))
                    self.assertEqual(restored.execute('SELECT proof FROM claims WHERE id=2').fetchone(), (b'\x01\x02\x03',))
                corrupted = bytearray(archive.read_bytes())
                corrupted[22] ^= 1
                archive.write_bytes(corrupted)
                with self.assertRaises(InvalidTag):
                    restore(archive, key, root / 'invalid')
                self.assertFalse((root / 'invalid').exists())
