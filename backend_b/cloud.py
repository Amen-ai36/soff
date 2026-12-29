"""SPEC-M8-CLOUD. Load service settings from the process, never from tracked files."""
import os
import re
from urllib.parse import urlsplit

from psycopg.conninfo import conninfo_to_dict, make_conninfo

from .css import SearchClient


def database_url(env=os.environ):
    dsn = env.get("SOFF_DATABASE_URL", "")
    if not env.get("APP_GROUP"):
        if env.get("ELASTICSEARCH_URL") or env.get("ELASTICSEARCH_INDEX_PREFIX"):
            raise ValueError("Cloud deployment requires APP_GROUP=b.")
        if not dsn:
            raise ValueError("Set SOFF_DATABASE_URL or the B cloud environment.")
        return dsn
    if env["APP_GROUP"] != "b":
        raise ValueError("Only the B cloud configuration is accepted.")
    params = conninfo_to_dict(dsn)
    for name in ("host", "port", "dbname", "user", "sslmode", "sslrootcert", "connect_timeout"):
        value = env.get("PG" + ("DATABASE" if name == "dbname" else name.upper()))
        if value:
            if params.get(name, value) != value:
                raise ValueError("Conflicting database parameters.")
            params[name] = value
    if (not re.fullmatch(r"soff_b(?:_[a-z0-9_]+)?", params.get("dbname", ""))
            or params["dbname"] == "soff_b_sample"):
        raise ValueError("Configure a dedicated soff_b database.")
    if params.get("user", "").casefold() in ("", "root", "postgres", "admin", "rootuser"):
        raise ValueError("Configure a restricted B database role.")
    if (params.get("sslmode") != "verify-full" or not params.get("sslrootcert")
            or not params.get("host") or not 1 <= int(params.get("connect_timeout", "5")) <= 30):
        raise ValueError("RDS requires a host, verify-full TLS, CA and a bounded connection timeout.")
    params.setdefault("connect_timeout", "5")
    return make_conninfo(**params)


def search_client(env=os.environ):
    url = env.get("ELASTICSEARCH_URL")
    if not url and not env.get("APP_GROUP"):
        return None
    server = urlsplit(url or "")
    if (env.get("APP_GROUP") != "b" or env.get("ELASTICSEARCH_INDEX_PREFIX") != "soff-dev-b"
            or server.scheme != "https" or not server.hostname or server.username is not None
            or server.query or server.fragment or server.path not in ("", "/")):
        raise ValueError("Use the B HTTPS search endpoint and B index prefix.")
    user, password = env.get("ELASTICSEARCH_USERNAME", ""), env.get("ELASTICSEARCH_PASSWORD", "")
    if user.casefold() in ("", "admin", "root", "elastic") or ":" in user or not password:
        raise ValueError("Configure a restricted CSS identity.")
    client = SearchClient(server.hostname, server.port or 443, env["SSL_CERT_FILE"],
                          env["ELASTICSEARCH_INDEX_PREFIX"], user, password)
    slot = env.get("SOFF_CSS_SLOT", "")
    if slot:
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,23}", slot):
            raise ValueError("Invalid B search deployment slot.")
        client.prefix += slot + "-"
        client.alias = client.prefix + "current"
    return client


def evidence_client(env=os.environ):
    """B-only credentials. Bucket policy must deny public access."""
    from etl_b.obs import ObsClient
    endpoint = env.get("OBS_ENDPOINT", "").rstrip("/")
    bucket = env.get("OBS_BUCKET", "")
    access, secret = env.get("OBS_ACCESS_KEY_ID"), env.get("OBS_SECRET_ACCESS_KEY")
    if (env.get("APP_GROUP") != "b" or env.get("OBS_PREFIX") != "dev/b/"
            or not re.fullmatch(r"https://obs\.[a-z0-9-]+\.myhuaweicloud\.com", endpoint)
            or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket)
            or not access or not secret):
        raise ValueError("A dedicated B evidence store is required.")
    return ObsClient(endpoint, bucket, "dev/b/evidence/", access, secret,
                     env.get("OBS_SECURITY_TOKEN"), timeout=10, retries=1)


def preflight(env=os.environ):
    """Non-mutating diagnostics. Return names and pass/fail only, never raw exceptions."""
    from pathlib import Path

    from .db import open_db

    results = {}

    def check(name, action):
        try:
            results[name] = bool(action())
        except Exception:
            results[name] = False

    def sql_read():
        with open_db(database_url(env)) as db:
            db.execute("SET TRANSACTION READ ONLY")
            row = db.execute("""
                SELECT current_database() AS db, ssl, rolsuper,
                       has_table_privilege('work','SELECT') AS can_read,
                       has_any_column_privilege('release','UPDATE') AS can_publish,
                       has_any_column_privilege('work','INSERT,UPDATE') AS can_write_work,
                       has_any_column_privilege('b_search_job','UPDATE') AS can_index,
                       has_column_privilege('evidence','hold_reason','UPDATE') AS can_unhold,
                       has_column_privilege('evidence','object_digest','INSERT') AS can_upload,
                       has_table_privilege('b_search_job','SELECT') AS can_check
                FROM pg_stat_ssl JOIN pg_roles ON rolname=current_user
                WHERE pid=pg_backend_pid()
            """).fetchone()
            return (row and row["ssl"] and not row["rolsuper"] and not row["can_publish"]
                    and not row["can_write_work"] and not row["can_index"] and not row["can_unhold"]
                    and row["can_upload"] and row["can_read"] and row["can_check"])

    def css_read():
        css = search_client(env)
        return css is not None and isinstance(css.targets(), list)

    def etl_gate():
        from contextlib import closing
        from .catalog import upstream_db
        from .joint import gate_token
        with closing(upstream_db(env["SOFF_ETL_DB"])) as db:
            return gate_token(db)

    check("b_group", lambda: env.get("APP_GROUP") == "b")
    check("isolated_css_slot", lambda: env.get("SOFF_CSS_SLOT"))
    check("rds_config", lambda: database_url(env) if results["b_group"] else False)
    check("rds_ca", lambda: Path(env["PGSSLROOTCERT"]).is_file())
    check("css_ca", lambda: Path(env["SSL_CERT_FILE"]).is_file())
    check("css_config", lambda: search_client(env))
    check("private_obs_config", lambda: evidence_client(env))
    check("etl_snapshot", lambda: Path(env["SOFF_ETL_DB"]).is_file())
    check("etl_gate", lambda: results["etl_snapshot"] and etl_gate())
    check("web_https", lambda: urlsplit(env["SOFF_WEB_ORIGIN"]).scheme == "https"
          and urlsplit(env["SOFF_WEB_ORIGIN"]).hostname)
    check("scanner", lambda: os.access(env["SOFF_EVIDENCE_SCANNER"], os.X_OK)
          and Path(env["SOFF_EVIDENCE_SCANNER"]).is_file())
    check("rds_tls_web_role", lambda: results["rds_config"] and results["rds_ca"] and sql_read())
    check("css_tls_alias_read", lambda: results["css_config"] and css_read())
    return results
