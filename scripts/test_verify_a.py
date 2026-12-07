"""SPEC-M5-VERIFY-A-001：保护旧证据，失败不能伪装成功。"""
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('verify_a', Path(__file__).with_name('verify_a.py'))
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)


class EvidenceGuardTest(unittest.TestCase):
    def test_existing_output_rejected_without_touching_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            sentinel = root / 'old-evidence.txt'
            sentinel.write_text('keep', encoding='utf-8')
            with self.assertRaises(ValueError):
                verify.validate_output(root)
            self.assertEqual(sentinel.read_text(encoding='utf-8'), 'keep')

    def test_output_cannot_be_written_under_source(self):
        with self.assertRaises(ValueError):
            verify.validate_output(verify.ROOT / 'etl' / 'new-evidence-folder')

    def test_nonzero_subprocess_is_recorded_and_raises(self):
        import sys
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            (out / 'logs').mkdir()
            with self.assertRaises(RuntimeError):
                verify.command(out, 'failed', [sys.executable, '-c', 'raise SystemExit(7)'])
            import json
            result = json.loads((out / 'logs/failed.json').read_text(encoding='utf-8'))
            self.assertEqual(result['exit_code'], 7)


if __name__ == '__main__':
    unittest.main()
