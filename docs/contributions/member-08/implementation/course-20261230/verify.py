"""Offline checks for the 2026-12-30 course release. Python 3.10+, no network."""
import hashlib
import json
import math
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNS = ("bounded-2", "public-steady", "public-wave")
CHECKS = {"read_only_live", "keyword_search", "pagination", "work_detail",
          "scholar_portal", "collaboration_path", "stats_types", "stats_hotspots",
          "stats_institutions", "stats_fields", "stats_collaborations"}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(name):
    return json.loads((ROOT / name).read_bytes())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest():
    names = {"checks.json", "build-digests.json", "shared-final-local.json",
             "shared-first.json", "shared-mid.json", "shared-last.json", "ui-2.json",
             "ui-public-1798569451.json", "direct-public-1798569885.json"}
    names.update(f"{run}/{name}" for run in RUNS for name in ("summary.json", "samples.jsonl"))
    lines = (ROOT / "sha256.txt").read_text("ascii").splitlines()
    require(lines == [digest((ROOT / name).read_bytes()) + "  " + name
                      for name in sorted(names)], "evidence digest mismatch")
    files = read("build-digests.json")["course_build"]
    require(len(files) == 25 and "b-course/index.html" in files and
            all(k.startswith("b-course/") and len(v) == 64 for k, v in files.items()), "assets")


def release():
    # The benchmark hashed the original Windows checkout of the existing receipt.
    raw = (ROOT.parent / "release-20261230/receipt.json").read_bytes()
    receipt = json.loads(raw)
    version = receipt["data_version"]
    require(receipt["formal"] and receipt["ids_match"] and receipt["real"] == 1000069
            and sum(receipt["types"].values()) == receipt["real"] and receipt["simulated"] == 0,
            "formal release")
    events = read("checks.json")
    require(events[-1]["stage"] == "verified_final", "incomplete run")
    kept, = [i for i, x in enumerate(events) if x["stage"] == "kept"]
    before = [x for x in events[:kept] if x["stage"] in ("formal_check", "formal_verified")]
    require(len(before) >= 3 and all(x["ids_match"] and x["real"] == receipt["real"]
                                     and x["simulated"] == 0 for x in before), "prechecks")
    start = events[kept]
    require(start["active"] and start["version"] == version and start["expires"] == 1798828594,
            "activation")
    after = events[kept:]
    require([x["stage"] for x in after if x["stage"].startswith("verified_")] ==
            ["verified_ui", "verified_steady", "verified_wave", "verified_direct", "verified_final"],
            "acceptance order")
    final = events[-2]
    require(final["stage"] == "public_verified" and final["home_unchanged"]
            and final["auth_401"] == 4 and final["real"] == receipt["real"]
            and final["simulated"] == 0 and final["version"] == version, "final readback")
    snapshots = [{x["path"]: x for x in read(f"shared-{tag}.json")["checks"]}
                 for tag in ("first", "mid", "last")]
    for checks in snapshots:
        require(checks["/"]["status"] == 200 and
                checks["/"]["sha256"] == snapshots[0]["/"]["sha256"], "shared home")
        for path in ("/catalog-status", "/works?page_size=1", "/stats/types"):
            require(checks["/api/v1/b" + path]["status"] == 404, "root B API")
    require(snapshots[1]["/b-course/"]["status"] == 404 and all(
        snapshots[2][key]["status"] == 401 for key in ("/b-course/", "/b-course/api/v1/b/catalog-status")
    ), "anonymous access")
    fixture = read("shared-final-local.json")
    require(not fixture["cloud"] and fixture["rollback_ok"] and fixture["anonymous_denied"] == 4
            and fixture["write_and_private_denied"] == 6, "local rollback")
    for name in ("ui-2.json", "ui-public-1798569451.json"):
        ui = read(name)
        require(ui["passed"] and not ui["errors"] and not ui["blocked"] and ui["requests"] == 29
                and ui["version"] == version and ui["real"] == receipt["real"] and not ui["simulated"]
                and len(ui["checks"]) == 11 and set(ui["checks"]) == CHECKS, name)
    mobile = read("direct-public-1798569885.json")
    require(mobile["passed"] and mobile["version"] == version and mobile["width"] == 390
            and mobile["home"] and mobile["search"] and mobile["first_id_matches"]
            and not mobile["failed"] and not mobile["external"], "mobile")
    receipt_hash = digest(raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    return receipt_hash, datetime.fromisoformat(start["time"]), datetime.fromisoformat(events[-1]["time"])


def measure(name, receipt_hash):
    r = read(name + "/summary.json")
    rows = [json.loads(line) for line in (ROOT / name / "samples.jsonl").read_bytes().splitlines()]
    wave = name == "public-wave"
    require(r["passed"] and r["public_https_verified"] == (name != "bounded-2")
            and r["receipt_sha256"] == receipt_hash, name + " scope")
    require(len(rows) == r.get("samples", r.get("requests")) == (30 if wave else 285)
            and all(x["ok"] and x["status"] == 200 and math.isfinite(x["ms"]) and x["ms"] > 0
                    and 0 <= x["start_s"] <= r["seconds"] for x in rows), name + " samples")
    require(r["statuses"] == {"200": len(rows)}, name + " statuses")
    if wave:
        require(r["workers"] == 30 and all(x["op"] == "stats" for x in rows)
                and r["stats"]["p95_ms"] <= r["p95_limit_ms"], "wave")
    else:
        require(r["workers"] == r["workers_completed"] == 10 and r["seconds"] == 300
                and r["precheck"] and r["postcheck"] and not r["failures"]
                and r["completed_queries"] == r["coverage_percent"] == 100
                and r["within_limits"] and r["worker_max_rps"] == 0.095
                and r["rps"] == len(rows) / r["seconds"], name + " steady")
        require(all(x["op"] in ("search", "detail", "stats") for x in rows), "unknown operation")
    if name == "public-steady":
        require(r["anonymous_401_verified"] and r["warmup_requests"] == 29
                and r["warmup_seconds_planned"] == 30, "warmup")
        require(sorted(x["query_index"] for x in rows if x["op"] == "search") == list(range(100))
                and all(x["worker"] == x["query_index"] % 10 for x in rows), "coverage")
        events = [(x["start_s"], 1) for x in rows] + [
            (x["start_s"] + x["ms"] / 1000, -1) for x in rows]
        peak = current = 0
        for _, delta in sorted(events):
            current += delta
            peak = max(peak, current)
        require(peak == 2 and current == 0, "client overlap")
    for key in (("stats",) if wave else ("search", "detail", "stats", "overall")):
        times = sorted(x["ms"] for x in rows if key == "overall" or x["op"] == key)
        require(times and len(times) == r[key]["success"], name + " " + key)
        for pct in (50, 95, 99):
            require(times[math.ceil(len(times) * pct / 100) - 1] == r[key][f"p{pct}_ms"],
                    f"{name} {key} p{pct}")
        if not wave and key != "overall":
            require(r[key]["p95_ms"] <= r["p95_limits_ms"][key], key + " limit")
    print(name, len(rows), "HTTP 200, nearest ranks verified")
    return r


def main():
    manifest()
    receipt_hash, start, end = release()
    runs = [measure(name, receipt_hash) for name in RUNS]
    require(len({r["freeze_sha256"] for r in runs}) == 1, "freeze mismatch")
    times = [datetime.fromisoformat(r[k]) for r in runs[1:] for k in ("started_utc", "finished_utc")]
    require(start < times[0] < times[1] < times[2] < times[3] < end, "timeline")
    print("PASS: 15 artifacts, 1000069 real, 0 simulated, 11 desktop checks and mobile search")


if __name__ == "__main__":
    main()
