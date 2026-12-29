"""Offline consistency check for the dated, redacted B release evidence."""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
FILES = ("backend_b/css.py", "backend_b/tests/test_scoped_alias.py")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate key")
    return obj


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"), object_pairs_hook=unique)


def verify(r, s, tests):
    require(r["formal"] is True and r["ids_match"] is True and s["formal_receipt_verified"] is True,
            "formal check or ID reconciliation missing")
    require(s["scope"] == "course-internal-only" and r["dataset"] == "soff-scale-1m-v1"
            and r["rule_version"] == "b-etl-1" and r["source_version"] == s["source"]["version"]
            and r["data_version"] == "dv_2271609fb58a436fa53526c11269db26", "wrong release")
    n = r["real"]
    require(r["types"] == s["source"]["verified_counts"] ==
            {"paper": 1000000, "award": 36, "project": 25, "patent": 8}, "types")
    src, checked, web = s["source"], s["source_checks"], s["readback"]
    require(r["simulated"] == src["simulated"] == 0 and n == sum(r["types"].values())
            == src["real"] == r["outbox_events"] == checked["record_count"] == checked["outbox_count"]
            == web["db_count"] == web["css_count"] == web["search_count"], "count mismatch")
    require(r["manifest_sha256"] == src["hashes"]["manifest.json"] and
            r["b_manifest_sha256"] == src["hashes"]["manifest-b.json"], "manifest mismatch")
    require(checked["database_unchanged"] is True and s["backup"]["copy_verified"] is True
            and s["backup"]["original_stable"] is True and s["migrations"] == [1, 2, 3], "preflight")
    require(web["verified"] is True and web["alias_matches"] is True and web["original_stable"] is True
            and web["public_traffic_changed"] is False and s["independent_web_acceptance"] is False,
            "readback or scope")
    require([(x["web"], x["indexer"]) for x in s["alias_http"]] == [(403, 403), (200, 200)]
            and s["scoped_alias"]["grants_changed"] is False, "alias checks")
    expected = [("publish", "empty", "pending"), ("sync", "pending", "active"),
                ("check", "active", "active")]
    for item, state in zip(s["stages"], expected, strict=True):
        require((item["stage"], item["initial_state"], item["state"]) == state
                and item["formal_verified"] is (item["stage"] == "check")
                and item["passed"] is True and item["serving_authorized"] is False
                and item["data_version"] == r["data_version"], "stage or version mismatch")
    require(tests["passed"] is True and tests["exit_code"] == tests["skipped"] == 0
            and not tests["failed_or_errored"] and tests["tests_run"] == tests["tests_passed"]
            == sum(tests["successful_by_module"].values()) == 45
            and tests["successful_by_module"]["test_scoped_alias"] == 13, "test results")
    for path in FILES:
        raw = (ROOT / path).read_bytes().replace(b"\r\n", b"\n")
        require(hashlib.sha256(raw).hexdigest() == tests["sha256_lf"][path], path + " differs")
    require(tests["sha256_lf"][FILES[0]] == s["scoped_alias"]["sha256"], "deployed code differs")
    return {"passed": True, "real": n, "data_version": r["data_version"],
            "tests_passed": tests["tests_passed"], "public_traffic_changed": web["public_traffic_changed"]}


if __name__ == "__main__":
    print(json.dumps(verify(load("receipt.json"), load("status.json"), load("regression.json"))))
