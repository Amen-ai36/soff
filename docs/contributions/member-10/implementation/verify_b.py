"""Run SPEC-M10-VERIFY-B-001 against a B candidate checkout."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile


def run_step(name, command, cwd, output, env):
    log_path = output / f"{name}.log"
    process = subprocess.run(command, cwd=cwd, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, check=False)
    log_path.write_bytes(process.stdout)
    print(f"{name}: {process.returncode} ({log_path.name})", flush=True)
    process.check_returncode()
    return process.stdout.decode("utf-8", errors="replace")


def unit_count(text, name, require_all=False):
    match = re.search(r"^Ran (\d+) tests? in ", text, re.MULTILINE)
    if not match or int(match[1]) == 0 or (require_all and "skipped" in text.lower()):
        raise ValueError(f"{name} did not run every required test. See its log.")
    return int(match[1])


def package_site(dist, output):
    if not (dist / "index.html").is_file():
        raise ValueError("Frontend build did not produce dist/index.html.")
    package = output / "soff-b-frontend.zip"
    with ZipFile(package, "x", compression=ZIP_DEFLATED) as archive:
        for path in sorted(dist.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(dist).as_posix())
    with package.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"file": package.name, "sha256": digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("output", type=Path, help="A new directory for this run's logs and package")
    parser.add_argument("--integration", action="store_true", help="Require PostgreSQL and CSS-compatible Elasticsearch tests")
    args = parser.parse_args()
    checkout = args.checkout.resolve(strict=True)
    output = args.output.resolve()
    frontend = checkout / "frontend"
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm or not (frontend / "package-lock.json").is_file() or not (checkout / "etl_b").is_dir():
        parser.error("Pass a B group checkout with npm available and dependencies installed.")

    env = {**os.environ, "PYTHONUTF8": "1", "VITE_API_MODE": "http"}
    if args.integration:
        required = ("SOFF_TEST_DATABASE_URL", "SOFF_TEST_ES_PORT", "SOFF_OPENAPI")
        missing = [name for name in required if not env.get(name)]
        if missing:
            parser.error("Missing isolated test settings: " + ", ".join(missing))
        env["SOFF_OPENAPI"] = str(Path(env["SOFF_OPENAPI"]).resolve(strict=True))
    if output.is_relative_to(frontend):
        parser.error("Choose an output directory outside the frontend tree.")

    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    output.mkdir(parents=True, exist_ok=False)
    summary = {"spec": "SPEC-M10-VERIFY-B-001", "revision": revision,
               "scope": "integration" if args.integration else "basic",
               "status": "failed", "python": sys.version.split()[0]}
    python = [sys.executable, "-B", "-m"]
    try:
        result = run_step("etl", [*python, "unittest", "discover", "-s", "etl_b/tests", "-t", ".", "-q"], checkout, output, env)
        summary["etl_tests"] = unit_count(result, "ETL", require_all=True)
        result = run_step("etl-benchmark", [*python, "etl_b.tests.benchmark", "--rows", "12000"], checkout, output, env)
        benchmark = json.loads(result)
        if (benchmark["result"] != "SUCCEEDED" or benchmark["ledger_errors"]
                or benchmark["canonical_real"] != 0 or benchmark["canonical_simulated"] < 10000):
            raise ValueError("Simulated ETL benchmark failed its status, ledger or count check.")
        summary["etl_benchmark"] = benchmark
        run_step("frontend-test", [npm, "test"], frontend, output, env)
        run_step("frontend-build", [npm, "run", "build"], frontend, output, env)
        if args.integration:
            env["COVERAGE_FILE"] = str(output / ".coverage")
            result = run_step("backend-test", [*python, "coverage", "run", "--source=backend_b", "-m", "unittest",
                                               "discover", "-s", "backend_b/tests", "-q"], checkout, output, env)
            summary["backend_tests"] = unit_count(result, "Backend", require_all=True)
            run_step("backend-coverage", [*python, "coverage", "report", "--include=backend_b/*.py"], checkout, output, env)
        summary["frontend_package"] = package_site(frontend / "dist", output)
        summary["status"] = "passed"
        return 0
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        summary["error"] = str(error)
        print(f"Verification failed. See {output.name}/summary.json and step logs.", file=sys.stderr)
        return 1
    finally:
        (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
