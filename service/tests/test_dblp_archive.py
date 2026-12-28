import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import archive_dblp as storage


class DblpArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.files = [self.folder / name for name in storage.FILES]
        for i, path in enumerate(self.files):
            path.write_bytes(bytes([i]) * 7)
        hashes = {p.name: storage.hash_bytes(p.read_bytes()) for p in self.files}
        fake = patch.multiple(storage, BLOCK=4, FILES=hashes)
        fake.start()
        self.addCleanup(fake.stop)
        self.manifest = storage.freeze(self.folder, *self.files)

    def test_retry_and_commit_last(self):
        saved = {}

        def interrupted(key, data):
            if len(saved) == 1:
                raise OSError("interrupted")
            saved[key] = data

        with self.assertRaises(OSError):
            storage.archive(self.folder, self.manifest, interrupted)
        self.assertNotIn("manifest.json", saved)
        storage.archive(self.folder, self.manifest, saved.__setitem__)
        self.assertEqual(list(saved)[-1], "manifest.json")
        self.assertEqual(len(saved), 5)
        repeated = {}
        storage.archive(self.folder, self.manifest, repeated.__setitem__)
        self.assertEqual(saved, repeated)

    def test_reject_changed_source_and_corrupt_blocks(self):
        self.files[0].write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "release bytes"):
            storage.freeze(self.folder, *self.files)
        with self.assertRaisesRegex(ValueError, "part mismatch"):
            storage.restore(self.manifest, lambda key: b"bad", self.folder / "restore")

    def test_invalid_key_never_requested(self):
        entries = json.loads(self.manifest)
        entries["million.sqlite"] = ["../file"]
        with self.assertRaisesRegex(ValueError, "invalid key"):
            storage.restore(json.dumps(entries), lambda key: (self.folder / key).read_bytes(),
                            self.folder / "restore")
