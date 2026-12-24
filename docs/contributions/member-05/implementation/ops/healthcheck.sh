#!/usr/bin/env bash
# 供 softwork-a-healthcheck.service 调用。成功时安静退出，失败时由 systemd/journald 留痕。
set -euo pipefail

readonly URL="http://127.0.0.1:8080/health"
body="$(curl --fail --silent --show-error --connect-timeout 3 --max-time 5 "$URL")" || {
  echo "healthcheck: request failed: ${URL}" >&2
  exit 1
}
printf '%s' "$body" | grep -Fq '"status": "ok"' || {
  echo "healthcheck: unexpected response: ${body}" >&2
  exit 1
}
