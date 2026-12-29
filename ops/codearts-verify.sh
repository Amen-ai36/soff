#!/usr/bin/env bash
# Use only in a fresh checkout on a disposable Linux runner with local PG + ES and no cloud credentials.
set -euo pipefail
: "${SOFF_OPENAPI:?Need a pinned local copy of the main OpenAPI document}"
: "${SOFF_TEST_DATABASE_URL:?Need loopback PostgreSQL}"
: "${SOFF_TEST_ES_PORT:?Need loopback Elasticsearch}"
: "${SOFF_CI_OUT:?Use a fresh, absolute results directory}"
[[ "${SOFF_DISPOSABLE:-}" == "yes" && "${SOFF_TEST_CREATE_ROLES:-}" == "1" ]]
[[ "$SOFF_CI_OUT" == /* && ! -e "$SOFF_CI_OUT" ]]
[[ -z "${APP_GROUP:-}" && -z "${SOFF_DATABASE_URL:-}" ]]
python -m pip install -r backend_b/requirements.txt coverage==7.18.1 jsonschema==4.26.0 psutil==7.2.2
npm ci --prefix frontend --no-audit --no-fund
python -B scripts/verify_b.py "$SOFF_CI_OUT"
test -s "$SOFF_CI_OUT/summary.json"
test -s frontend/dist/index.html
tar -czf "$SOFF_CI_OUT/web-http.tar.gz" -C frontend/dist .
sha256sum "$SOFF_CI_OUT/web-http.tar.gz" > "$SOFF_CI_OUT/web-http.sha256"
