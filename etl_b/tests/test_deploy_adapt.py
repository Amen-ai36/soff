"""部署适配测试：配置加载、固定清单校验、STOPPED 恢复、版本/计数与采集时间记录。"""
import hashlib
import io
import json
import os
import unittest
from unittest import mock
from contextlib import redirect_stdout

from etl_b import __main__ as cli
from etl_b.config import Config, ConfigError
from etl_b.pipeline import ledger_errors
from etl_b.sources import SourceError, load_manifest
from etl_b.tasks import TaskError
from etl_b.tests.helpers import EtlTestCase, paper, write_manifest, write_source
from pathlib import Path


def base_env(**overrides):
    env = {
        "APP_ENV": "development",
        "APP_GROUP": "b",
        "ETL_DB_PATH": "./var/b/etl.sqlite3",
        "ETL_DATASET_VERSION": "soff-smoke-v1",
        "ETL_MANIFEST_SHA256": "a" * 64,
    }
    env.update(overrides)
    return {k: v for k, v in env.items() if v is not None}


class ConfigTests(unittest.TestCase):
    def test_required_variables_missing_refuses_startup(self):
        for key in ("APP_ENV", "APP_GROUP", "ETL_DB_PATH", "ETL_DATASET_VERSION", "ETL_MANIFEST_SHA256"):
            with self.subTest(key=key):
                env = base_env()
                env.pop(key)
                with self.assertRaises(ConfigError):
                    Config.from_env(env)

    def test_invalid_values_rejected(self):
        for overrides in ({"APP_ENV": "prod"}, {"APP_GROUP": "c"}, {"LOG_LEVEL": "VERBOSE"},
                          {"ETL_DATASET_VERSION": "has space"}, {"ETL_MANIFEST_SHA256": "abc"}):
            with self.subTest(overrides=overrides), self.assertRaises(ConfigError):
                Config.from_env(base_env(**overrides))

    def test_group_isolation_for_db_path_and_obs_prefix(self):
        with self.assertRaises(ConfigError):
            Config.from_env(base_env(APP_GROUP="b", ETL_DB_PATH="./var/a/etl.sqlite3"))
        with self.assertRaises(ConfigError):
            Config.from_env(base_env(APP_GROUP="a", ETL_DB_PATH="./var/b/etl.sqlite3"))
        obs = {"OBS_ENDPOINT": "https://obs.cn-north-4.myhuaweicloud.com",
               "OBS_BUCKET": "soff-team15-data", "OBS_PREFIX": "dev/b/"}
        cfg = Config.from_env(base_env(**obs))
        self.assertEqual((cfg.obs_endpoint, cfg.obs_bucket, cfg.obs_prefix),
                         (obs["OBS_ENDPOINT"], obs["OBS_BUCKET"], "dev/b/"))
        with self.assertRaises(ConfigError):
            Config.from_env(base_env(**{**obs, "OBS_PREFIX": "dev/a/"}))
        with self.assertRaises(ConfigError):
            Config.from_env(base_env(**{**obs, "OBS_PREFIX": "dev/b"}))
        with self.assertRaises(ConfigError):
            Config.from_env(base_env(**{**obs, "OBS_ENDPOINT": "http://obs.example.com"}))
        with self.assertRaises(ConfigError):
            Config.from_env(base_env(OBS_ENDPOINT=obs["OBS_ENDPOINT"]))   # 只给一项
        with self.assertRaises(ConfigError):
            Config.from_env(base_env(**{**obs, "OBS_PREFIX": "dev/b/../a/"}))

    def test_optional_log_level_and_api_key_not_in_repr(self):
        cfg = Config.from_env(base_env(OPENALEX_API_KEY="secret-key"))
        self.assertEqual(cfg.log_level, "INFO")
        self.assertNotIn("secret-key", repr(cfg))

    def test_verify_manifest_sha_and_dataset_version(self):
        cfg = Config.from_env(base_env())
        with self.subTest("missing file"), self.assertRaises(SourceError):
            cfg.verify_manifest("no-such-file.json", None)

    def test_cli_refuses_startup_without_config(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), redirect_stdout(out):
            self.assertEqual(cli.main(["report"]), 2)
        self.assertIn("CONFIG_INVALID", out.getvalue())


class ManifestIdentityTests(EtlTestCase):
    def test_manifest_digest_and_dataset_version_must_match(self):
        src = write_source(self.dir, "papers", [paper("P1", "T", "10.1000/a")])
        manifest_path = write_manifest(self.dir, [src])
        actual = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        good = Config.from_env(base_env(ETL_MANIFEST_SHA256=actual))
        manifest = load_manifest(manifest_path)
        good.verify_manifest(str(manifest_path), manifest)              # 通过
        wrong = Config.from_env(base_env(ETL_MANIFEST_SHA256="0" * 64))
        with self.assertRaises(SourceError) as ctx:
            wrong.verify_manifest(str(manifest_path), manifest)
        self.assertEqual(ctx.exception.code, "SOURCE_CONTRACT_MISMATCH")
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        raw["dataset_version"] = "other-dataset"
        manifest_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        actual2 = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        cfg2 = Config.from_env(base_env(ETL_MANIFEST_SHA256=actual2))
        with self.assertRaises(SourceError):
            cfg2.verify_manifest(str(manifest_path), load_manifest(manifest_path))

    def test_create_with_config_rejects_mismatched_manifest(self):
        src = write_source(self.dir, "papers", [paper("P1", "T", "10.1000/a")])
        manifest_path = write_manifest(self.dir, [src])
        cfg = Config.from_env(base_env(ETL_MANIFEST_SHA256="0" * 64))
        with self.assertRaises(SourceError):
            self.sched.create("admin", str(manifest_path), request_key="k", config=cfg)
        self.assertEqual(self.rows("SELECT * FROM task"), [])


class RecoveryTests(EtlTestCase):
    def setUp(self):
        super().setUp()
        src = write_source(self.dir, "papers",
                           [paper(f"P{i}", f"Title {i}", f"10.1000/{i}") for i in range(10)])
        self.manifest = write_manifest(self.dir, [src])

    def test_previous_task_inherits_checkpoint_receipts_and_counts(self):
        task_id = self.sched.create("admin", str(self.manifest), request_key="k", batch_size=3)
        claimed = self.sched.claim()
        self.assertEqual(self.sched.get(task_id)["version"], 2)          # claim 递增版本
        self.assertEqual(self.sched.stop(task_id), "STOPPING")
        self.assertEqual(self.sched.run_task(*claimed), "STOPPED")
        stopped = self.sched.get(task_id)
        self.assertEqual((stopped["status"], stopped["checkpoint"], stopped["counts"]["read"]), ("STOPPED", 3, 3))
        receipts = self.rows("SELECT batch_no FROM batch_receipt WHERE task_id=?", task_id)
        self.assertEqual([r["batch_no"] for r in receipts], [1])

        resumed = self.sched.create("admin", str(self.manifest), request_key="k2", batch_size=3,
                                    previous_task_id=task_id)
        inherited = self.sched.get(resumed)
        self.assertEqual((inherited["status"], inherited["previous_task_id"], inherited["checkpoint"]),
                         ("PENDING", task_id, 3))
        self.assertEqual((inherited["counts"]["read"], inherited["processed_count"]), (3, 3))
        self.assertEqual(len(self.rows("SELECT * FROM batch_receipt WHERE task_id=?", resumed)), 1)
        self.assertEqual(self.sched.get(task_id)["status"], "STOPPED")   # 前序记录不变

        self.assertEqual(self.sched.work_once(), "SUCCEEDED")
        done = self.sched.get(resumed)
        c = done["counts"]
        self.assertEqual((c["read"], c["new"], c["duplicate"]), (10, 10, 0))
        self.assertEqual(ledger_errors(c), [])
        self.assertEqual(done["processed_count"], 10)
        self.assertTrue(done["data_version"].startswith("b-"))
        self.assertEqual(len(self.rows("SELECT * FROM work WHERE active=1")), 10)
        row = self.rows("SELECT * FROM data_version WHERE status='active'")[0]
        self.assertEqual(row["code"], done["data_version"])
        self.assertEqual((row["group_code"], row["publish_seq"]), ("b", 1))
        self.assertTrue(row["input_hash"] and row["rule_version"] == "b-etl-1" and row["snapshot_hash"])

    def test_previous_task_must_be_stopped(self):
        task_id, result = self.run_all(self.manifest)
        self.assertEqual(result, "SUCCEEDED")
        with self.assertRaises(TaskError) as ctx:
            self.sched.create("admin", str(self.manifest), request_key="k2", previous_task_id=task_id)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (409, "PREVIOUS_NOT_STOPPED"))

    def test_previous_validation_conflicts(self):
        task_id = self.sched.create("admin", str(self.manifest), request_key="k", batch_size=3)
        self.sched.stop(task_id)
        with self.assertRaises(TaskError) as ctx:
            self.sched.create("other", str(self.manifest), request_key="k3", previous_task_id=task_id)
        self.assertEqual(ctx.exception.code, "PREVIOUS_PERMISSION_MISMATCH")
        with self.assertRaises(TaskError) as ctx:
            self.sched.create("admin", str(self.manifest), request_key="k4", previous_task_id="missing")
        self.assertEqual(ctx.exception.status, 404)

        other_rows = [paper("P1", "Changed", "10.1000/1")]
        src2 = write_source(self.dir, "papers2", other_rows)
        manifest2 = write_manifest(self.dir, [src2], name="m2.json")
        with self.assertRaises(TaskError) as ctx:
            self.sched.create("admin", str(manifest2), request_key="k5", previous_task_id=task_id)
        self.assertEqual(ctx.exception.code, "PREVIOUS_SOURCE_MISMATCH")

    def test_previous_input_type_and_rule_version_conflicts(self):
        src = write_source(self.dir, "papers", [paper("P1", "T", "10.1000/1")])
        manifest = write_manifest(self.dir, [src])
        task_id = self.sched.create("admin", str(manifest), request_key="k")
        self.sched.stop(task_id)

        changed_src = write_source(self.dir, "papers", [paper("P2", "Other", "10.1000/2")])
        changed_manifest = write_manifest(self.dir, [changed_src], name="changed.json")
        with self.assertRaises(TaskError) as ctx:
            self.sched.create("admin", str(changed_manifest), request_key="k2", previous_task_id=task_id)
        self.assertEqual(ctx.exception.code, "PREVIOUS_INPUT_MISMATCH")

        type_src = write_source(self.dir, "papers", [paper("P1", "T", "10.1000/1")], work_type="project")
        type_manifest = write_manifest(self.dir, [type_src], name="type.json")
        with self.assertRaises(TaskError) as ctx:
            self.sched.create("admin", str(type_manifest), request_key="k3", previous_task_id=task_id)
        self.assertEqual(ctx.exception.code, "PREVIOUS_TYPE_MISMATCH")

        self.sched.conn.execute("UPDATE task SET rule_version='old-rule' WHERE id=?", (task_id,))
        with self.assertRaises(TaskError) as ctx:
            self.sched.create("admin", str(manifest), request_key="k4", previous_task_id=task_id)
        self.assertEqual(ctx.exception.code, "PREVIOUS_RULE_VERSION_MISMATCH")


class RecordTests(EtlTestCase):
    def test_observation_keeps_acquired_at_and_rule_version(self):
        src = write_source(self.dir, "papers", [paper("P1", "T", "10.1000/a")])
        src["acquired_at"] = "2026-12-01T08:30:00Z"
        self.run_all(write_manifest(self.dir, [src]))
        rows = self.rows("SELECT acquired_at,rule_version,disposition FROM observation")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["acquired_at"], rows[0]["rule_version"], rows[0]["disposition"]),
                         ("2026-12-01T08:30:00Z", "b-etl-1", "valid"))

    def test_processed_count_and_unpublished_version(self):
        src = write_source(self.dir, "papers", [paper("P1", "T", "10.1000/a")])
        task_id = self.sched.create("admin", str(write_manifest(self.dir, [src])), request_key="k")
        pending = self.sched.get(task_id)
        self.assertEqual((pending["processed_count"], pending["data_version"]), (0, None))


if __name__ == "__main__":
    unittest.main()


class FixtureConversionTests(EtlTestCase):
    def test_convert_smoke_v1_preserves_files_and_loads(self):
        from etl_b.fixtures import ORIGINAL_MANIFEST_SHA256, convert
        out_dir = self.dir / "converted"
        source_dir = cli.__file__ and (Path(cli.__file__).resolve().parent / "fixtures" / "soff-smoke-v1")
        out_manifest = convert(source_dir, out_dir)
        self.assertEqual(hashlib.sha256((source_dir / "manifest.json").read_bytes()).hexdigest(),
                         ORIGINAL_MANIFEST_SHA256)
        manifest = load_manifest(out_manifest)
        self.assertEqual(manifest.dataset_version, "soff-smoke-v1")
        self.assertEqual(manifest.converted_from_manifest_sha256, ORIGINAL_MANIFEST_SHA256)
        self.assertEqual(len(manifest.converted_files), len(manifest.sources))
        for src, item in zip(manifest.sources, manifest.converted_files):
            self.assertTrue((out_dir / item["path"]).exists())
            self.assertEqual(hashlib.sha256((out_dir / item["path"]).read_bytes()).hexdigest(), src.sha256)
        # 原文件未改动
        self.assertEqual(hashlib.sha256((source_dir / "patent.jsonl").read_bytes()).hexdigest(),
                         "c6d04b1f5f0d0f14eb4cb4368e6feaf8a2c02d84ed2d084332c058a5f5e34a9f")

    def test_converted_manifest_passes_verify_and_runs(self):
        from etl_b.fixtures import ORIGINAL_MANIFEST_SHA256, convert
        source_dir = Path(cli.__file__).resolve().parent / "fixtures" / "soff-smoke-v1"
        out_manifest = convert(source_dir, self.dir / "converted")
        cfg = Config.from_env(base_env(ETL_MANIFEST_SHA256=ORIGINAL_MANIFEST_SHA256))
        manifest = load_manifest(out_manifest)
        cfg.verify_manifest(str(out_manifest), manifest)
        task_id = self.sched.create("admin", str(out_manifest), request_key="smoke", batch_size=100, config=cfg)
        self.assertEqual(self.sched.work_once(), "SUCCEEDED")
        task = self.sched.get(task_id)
        # 实物夹具 8 条逻辑输入（awards.csv 两条），契约文字记 7 条，差异记录在 README
        self.assertEqual(task["counts"]["read"], 8)
        self.assertEqual((task["counts"]["valid"], task["counts"]["quarantine"], task["counts"]["review"]),
                         (5, 2, 1))
        self.assertEqual(ledger_errors(task["counts"]), [])
        self.assertTrue(task["data_version"].startswith("b-"))
        with self.assertRaises(SourceError):
            Config.from_env(base_env(ETL_MANIFEST_SHA256="0" * 64)).verify_manifest(str(out_manifest), manifest)
