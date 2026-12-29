"""Build/test only. No cloud credentials or deployment. Run from b root on an ephemeral runner."""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, time
from pathlib import Path
from psycopg.conninfo import conninfo_to_dict

def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args=parser.parse_args()
    target=args.out.resolve()
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", VITE_API_MODE="http",
               VITE_FEATURES="collab-path", NO_COLOR="1", COVERAGE_FILE=str(target/".coverage"))
    db=conninfo_to_dict(env["SOFF_TEST_DATABASE_URL"])
    if (env.get("SOFF_DISPOSABLE")!="yes" or db.get("host")!="127.0.0.1" or "hostaddr" in db or "service" in db
        or any(env.get(k) for k in ("PGHOSTADDR","PGSERVICE","APP_GROUP","SOFF_DATABASE_URL","VITE_API_BASE"))
        or env.get("SOFF_TEST_CREATE_ROLES")!="1" or not 0 < int(env["SOFF_TEST_ES_PORT"]) < 65536):
        raise SystemExit("Expected the disposable loopback test profile only.")
    baseline=hashlib.sha256(Path(env["SOFF_OPENAPI"]).read_bytes()).hexdigest()
    if baseline!="ef30981b05bd6b9e58bcb372fab269d65b7b8ed438afabb7d5cf45f7c2477a48":
        raise SystemExit("Unexpected joint contract bytes.")
    npm=["node",env["SOFF_NPM_CLI"]] if env.get("SOFF_NPM_CLI") else [shutil.which("npm") or "npm"]
    target.mkdir(parents=True,exist_ok=False)
    results={"contract_sha256":baseline, "scope":"ephemeral loopback", "passed":False, "checks":{}}
    def step(name, args, cwd=".", suite=False):
        started=time.perf_counter()
        p=subprocess.run(args,cwd=cwd,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                         encoding="utf8",errors="replace",timeout=480)
        text=re.sub(r"\x1b\[[0-9;]*m","",p.stdout)
        (target/(name+".log")).write_text(text,encoding="utf8")
        item={"exit":p.returncode,"seconds":round(time.perf_counter()-started,2)}
        results["checks"][name]=item
        if p.returncode:
            raise RuntimeError(name+" failed, inspect private log")
        if suite:
            match=re.search(r"Ran (\d+) tests?",text)
            if not match or int(match[1])<1 or re.search(r"\bskipped=\d+|\.\.\. skipped ",text) or not re.search(r"^OK\s*$",text,re.M):
                raise RuntimeError("Skipped or empty "+name)
            item["tests"]=int(match[1])
        elif name=="ui":
            match=re.search(r"Tests\s+(\d+) passed \((\d+)\)",text)
            if not match or match[1]!=match[2] or int(match[1])<1:
                raise RuntimeError("UI tests were skipped or did not run.")
            item["tests"]=int(match[1])
        print(name,item,flush=True)
    py=[sys.executable,"-B","-m"]
    try:
        step("probe",py+["unittest","discover","-s","scripts","-p","test_check_public_b.py","-v"],suite=True)
        step("etl",py+["unittest","discover","-s","etl_b/tests","-t",".","-v"],suite=True)
        step("api",py+["coverage","run","--source=backend_b","-m","unittest","discover","-s","backend_b/tests","-v"],suite=True)
        step("coverage",py+["coverage","report","--omit=backend_b/tests/*"])
        step("ui",npm+["test"],"frontend")
        step("build",npm+["run","build"],"frontend")
        if not Path("frontend/dist/index.html").is_file():
            raise RuntimeError("Build output missing")
        results["passed"]=True
    finally:
        (target/"summary.json").write_text(json.dumps(results,indent=2),encoding="utf8")
if __name__=="__main__":
    run()
