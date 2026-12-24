#!/usr/bin/env python3
"""SPEC-M5-OPS-002：只读巡检现有 ECS，不输出凭据、地址或业务数据。"""
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone


def collect():
    checks = {}
    for service in ("softwork-a", "soff-m4", "nginx"):
        result = subprocess.run(
            ["systemctl", "is-active", service], capture_output=True, text=True, timeout=10
        )
        checks[service] = {"ok": result.returncode == 0, "state": result.stdout.strip()}
    for name, url, json_health in (
        ("a-api", "http://127.0.0.1:8080/health", True),
        ("a-site", "http://127.0.0.1:17404/", False),
        ("a-proxy", "http://127.0.0.1:17404/api/v1/works", False),
        ("b-demo", "http://127.0.0.1:8081/", False),
    ):
        try:
            with urllib.request.urlopen(url, timeout=8) as response:
                ok = response.status == 200
                if json_health:
                    ok = ok and json.load(response).get("status") == "ok"
                checks[name] = {"ok": ok, "status": response.status}
        except Exception as exc:
            # 不记录请求体或响应正文，防止巡检日志带出用户信息。
            checks[name] = {"ok": False, "error_type": type(exc).__name__}
    disk = shutil.disk_usage("/var/lib")
    free_mb = disk.free // (1024 * 1024)
    checks["disk"] = {"ok": free_mb >= 2048, "free_mb": free_mb}
    memory = {}
    with open("/proc/meminfo", encoding="ascii") as stream:
        for line in stream:
            key, value = line.split(":", 1)
            if key in ("MemTotal", "MemAvailable"):
                memory[key] = int(value.split()[0]) // 1024
    checks["memory"] = {"ok": memory["MemAvailable"] >= 512, "available_mb": memory["MemAvailable"]}
    checks["load"] = {"ok": True, "one_minute": os.getloadavg()[0], "cpus": os.cpu_count()}
    return {
        "checked_utc": datetime.now(timezone.utc).isoformat(),
        "ok": all(item["ok"] for item in checks.values()),
        "checks": checks,
        "scope": "ECS local checks; no cloud alarm or capacity acceptance claim",
    }


if __name__ == "__main__":
    report = collect()
    print(json.dumps(report, ensure_ascii=False))
    sys.exit(0 if report["ok"] else 1)
