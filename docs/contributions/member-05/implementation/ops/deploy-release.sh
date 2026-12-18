#!/usr/bin/env bash
# 仅供已授权的运维人员在 ECS 上以 root 执行。
# 用法：deploy-release.sh /path/to/prepared-source [release-id]
#
# 设计目标：
# 1) 先将源目录完整复制到新的、不可变的 release 目录；
# 2) 仅在本机 /health 成功后才保留新版本；
# 3) 健康检查失败时立刻把 current 链接指回旧版本。
# 数据库不在 release 目录内（由 systemd 的 --db 参数指向 /var/lib），
# 因此切换代码不会覆盖运行数据。
set -euo pipefail

APP_NAME="softwork-a"
APP_USER="softwork-a"
APP_ROOT="/opt/${APP_NAME}"
RELEASES_DIR="${APP_ROOT}/releases"
CURRENT_LINK="${APP_ROOT}/current"
SERVICE_NAME="${APP_NAME}.service"
HEALTH_URL="http://127.0.0.1:8080/health"
KEEP_RELEASES=3

die() { echo "deploy-release: $*" >&2; exit 1; }
log() { printf '[deploy-release] %s\n' "$*"; }
require_root() { [ "$(id -u)" -eq 0 ] || die "must run as root"; }

health_check() {
  # curl --fail 仅接受 2xx/3xx；第二个判断避免服务错误地返回 HTML 200。
  local body
  body="$(curl --fail --silent --show-error --connect-timeout 3 --max-time 5 "$HEALTH_URL")" || return 1
  printf '%s' "$body" | grep -Fq '"status": "ok"'
}

require_root
[ "$#" -ge 1 ] && [ "$#" -le 2 ] || die "usage: $0 SOURCE_DIR [release-id]"

SOURCE_DIR="$(cd "$1" && pwd -P)"
[ -f "${SOURCE_DIR}/service/api.py" ] || die "SOURCE_DIR must contain service/api.py"
[ -d "$RELEASES_DIR" ] || die "missing releases directory: $RELEASES_DIR"
[ -L "$CURRENT_LINK" ] || die "current must be an existing symbolic link"

RELEASE_ID="${2:-$(date -u +%Y%m%d-%H%M%S)}"
case "$RELEASE_ID" in
  *[!A-Za-z0-9._-]*|'') die "release-id may contain only letters, digits, dot, underscore and hyphen" ;;
esac
TARGET_DIR="${RELEASES_DIR}/${RELEASE_ID}"
[ ! -e "$TARGET_DIR" ] || die "release already exists: $TARGET_DIR"

OLD_TARGET="$(readlink -f "$CURRENT_LINK")"
[ -d "$OLD_TARGET" ] || die "current target is not a directory: $OLD_TARGET"
STAGE_DIR="${RELEASES_DIR}/.${RELEASE_ID}.staging"
cleanup_stage() { rm -rf "$STAGE_DIR"; }
trap cleanup_stage EXIT

log "staging ${RELEASE_ID} from ${SOURCE_DIR}"
install -d -m 0755 -o "$APP_USER" -g "$APP_USER" "$STAGE_DIR"
rsync -a --delete \
  --exclude '.git/' --exclude '.DS_Store' --exclude '__pycache__/' --exclude '*.pyc' \
  "${SOURCE_DIR}/" "${STAGE_DIR}/"
chown -R "$APP_USER:$APP_USER" "$STAGE_DIR"

# 记录可审计的来源与内容摘要；不写入凭据或数据库内容。
{
  printf 'release_id=%s\n' "$RELEASE_ID"
  printf 'created_utc=%s\n' "$(date -u +%FT%TZ)"
  printf 'source_dir=%s\n' "$SOURCE_DIR"
  (cd "$STAGE_DIR" && find . -type f -print0 | sort -z | xargs -0 sha256sum)
} >"${STAGE_DIR}/.release-manifest"
chown "$APP_USER:$APP_USER" "${STAGE_DIR}/.release-manifest"
mv "$STAGE_DIR" "$TARGET_DIR"
trap - EXIT

rollback_on_failure() {
  log "new release failed health check; restoring $(basename "$OLD_TARGET")"
  ln -sfn "$OLD_TARGET" "${CURRENT_LINK}.next"
  mv -Tf "${CURRENT_LINK}.next" "$CURRENT_LINK"
  systemctl restart "$SERVICE_NAME"
  health_check || die "rollback also failed health check; inspect: journalctl -u ${SERVICE_NAME} -n 100"
  exit 1
}

log "switching current -> ${RELEASE_ID}"
ln -s "$TARGET_DIR" "${CURRENT_LINK}.next"
mv -Tf "${CURRENT_LINK}.next" "$CURRENT_LINK"
systemctl restart "$SERVICE_NAME"

for attempt in {1..10}; do
  if health_check; then
    log "health check passed on attempt ${attempt}"
    break
  fi
  if [ "$attempt" -eq 10 ]; then rollback_on_failure; fi
  sleep 1
done

# 仅清理当前版本以外、按时间从旧到新多出的 release；绝不删除 current。
mapfile -t old_releases < <(find "$RELEASES_DIR" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | sort)
if [ "${#old_releases[@]}" -gt "$KEEP_RELEASES" ]; then
  for old in "${old_releases[@]:0:${#old_releases[@]}-KEEP_RELEASES}"; do
    old_path="${RELEASES_DIR}/${old}"
    [ "$(readlink -f "$CURRENT_LINK")" = "$old_path" ] && continue
    log "pruning retained-old release ${old}"
    rm -rf -- "$old_path"
  done
fi

log "complete: current -> ${RELEASE_ID}; rollback target retained: $(basename "$OLD_TARGET")"
