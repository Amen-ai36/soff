#!/usr/bin/env bash
# 显式回滚到指定的已保留 release，避免“猜测上一个版本”。
# 用法：rollback-release.sh RELEASE_ID
set -euo pipefail

APP_NAME="softwork-a"
APP_ROOT="/opt/${APP_NAME}"
RELEASES_DIR="${APP_ROOT}/releases"
CURRENT_LINK="${APP_ROOT}/current"
SERVICE_NAME="${APP_NAME}.service"
HEALTH_URL="http://127.0.0.1:8080/health"

die() { echo "rollback-release: $*" >&2; exit 1; }
health_check() {
  local body
  body="$(curl --fail --silent --show-error --connect-timeout 3 --max-time 5 "$HEALTH_URL")" || return 1
  printf '%s' "$body" | grep -Fq '"status": "ok"'
}

# systemd restart 后端口可能需要一两秒才重新监听；不能把“启动中”误判为坏版本。
wait_for_healthy() {
  local attempt
  for attempt in {1..10}; do
    if health_check; then return 0; fi
    sleep 1
  done
  return 1
}

[ "$(id -u)" -eq 0 ] || die "must run as root"
[ "$#" -eq 1 ] || die "usage: $0 RELEASE_ID"
RELEASE_ID="$1"
case "$RELEASE_ID" in *[!A-Za-z0-9._-]*|'') die "invalid release-id" ;; esac

TARGET="${RELEASES_DIR}/${RELEASE_ID}"
[ -d "$TARGET" ] || die "release does not exist: $TARGET"
# 服务器首个历史 release 早于本脚本，可能没有 manifest；只允许它在仍具备
# 可运行 API 入口时作为一次性的 legacy 回退目标，避免把任意目录切为 current。
if [ ! -f "${TARGET}/.release-manifest" ]; then
  [ -f "${TARGET}/service/api.py" ] || die "refusing release without manifest or service/api.py: $TARGET"
  echo "rollback-release: warning: legacy release has no .release-manifest: ${RELEASE_ID}" >&2
fi
OLD_TARGET="$(readlink -f "$CURRENT_LINK")"
[ "$OLD_TARGET" != "$TARGET" ] || { echo "rollback-release: already on ${RELEASE_ID}"; exit 0; }

ln -s "$TARGET" "${CURRENT_LINK}.next"
mv -Tf "${CURRENT_LINK}.next" "$CURRENT_LINK"
systemctl restart "$SERVICE_NAME"
if wait_for_healthy; then
  echo "rollback-release: current -> ${RELEASE_ID}; health check passed"
  exit 0
fi

echo "rollback-release: target unhealthy; restoring $(basename "$OLD_TARGET")" >&2
ln -s "$OLD_TARGET" "${CURRENT_LINK}.next"
mv -Tf "${CURRENT_LINK}.next" "$CURRENT_LINK"
systemctl restart "$SERVICE_NAME"
wait_for_healthy || die "restore failed; inspect journalctl -u ${SERVICE_NAME} -n 100"
exit 1
