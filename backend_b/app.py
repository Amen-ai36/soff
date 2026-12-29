from urllib.parse import urlsplit

import psycopg
from flask import Blueprint, Flask, Response, g, jsonify, request
from werkzeug.exceptions import HTTPException

from etl_b.sources import SourceError
from etl_b.tasks import TaskError

from . import catalog, claims, identity, portals
from .db import Problem, fingerprint, identifier, invalid, missing, only, open_db, stamp


def create_app(dsn, origin, *, demo=False, etl_path=None, scanner=None, sources_path=None, search_client=None,
               evidence_store=None, formal=False):
    parsed = urlsplit(origin)
    loopback = parsed.hostname in ("127.0.0.1", "localhost", "::1")
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username
            or parsed.path or parsed.query or parsed.fragment or (parsed.scheme == "http" and not (demo and loopback))):
        raise ValueError("Set the frontend origin explicitly. HTTP requires loopback demo mode.")
    if demo and not loopback:
        raise ValueError("Demo mode is restricted to loopback.")
    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=11 * 1024 * 1024, MAX_FORM_PARTS=8)
    app.json.ensure_ascii = False
    secure = parsed.scheme == "https"
    guard = catalog.SourceGuard(etl_path)
    app.extensions["source_guard"] = guard
    app.extensions["css"] = search_client
    limits = identity.rate_limits()

    @app.before_request
    def prepare():
        g.trace = identifier("tr_")
        if request.endpoint == "health" or request.endpoint is None:
            return
        g.db = open_db(dsn)
        if request.endpoint == "ready":
            return
        g.session = identity.session(g.db)
        identity.rate_limit(dsn, limits)
        if request.method not in ("GET", "HEAD"):
            identity.check_write(origin)
        identity.refresh_session(g.db)

    @app.after_request
    def finalize(response):
        db = g.get("db")
        if db and response.status_code < 400 and g.get("release_token"):
            try:
                guard.check(g.release_token, serving=True)
            except Problem as exc:
                db.rollback()
                response = app.make_response(problem(exc))
        if db and response.status_code < 400:
            db.commit()
        response.headers["X-Trace-Id"] = g.get("trace", identifier("tr_"))
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.teardown_request
    def close(_error):
        db = g.pop("db", None)
        if db:
            db.close()

    @app.errorhandler(Problem)
    def problem(error):
        result = {"code": error.code, "message": str(error), "trace_id": g.trace}
        if error.field:
            result["field_errors"] = [{"field": error.field, "message": str(error)}]
        response = jsonify(result)
        response.status_code = error.status
        if g.get("retry_after"):
            response.headers["Retry-After"] = str(g.retry_after)
        return response

    @app.errorhandler(HTTPException)
    def http_problem(error):
        codes = {400: "INVALID_INPUT", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED",
                 413: "INVALID_INPUT", 415: "INVALID_INPUT"}
        return problem(Problem(error.code, codes.get(error.code, "HTTP_ERROR"), error.description))

    @app.errorhandler(psycopg.OperationalError)
    def unavailable(_error):
        return problem(Problem(503, "DEPENDENCY_UNAVAILABLE", "The database is unavailable."))

    @app.errorhandler(TaskError)
    def task_problem(error):
        return problem(Problem(error.status, error.code, str(error)))

    @app.errorhandler(SourceError)
    def source_problem(error):
        return problem(Problem(409, error.code, "The collection source did not pass its configuration gate."))

    @app.errorhandler(Exception)
    def unexpected(error):
        app.logger.error("Request failed trace=%s kind=%s", g.trace, type(error).__name__)
        if app.testing:
            raise error
        return problem(Problem(500, "INTERNAL_ERROR", "An unexpected error occurred."))

    def release():
        version = catalog.available_version(g.db)
        if formal and app.config.get("FROZEN_RELEASE") != version["id"]:
            raise Problem(503, "DEPENDENCY_UNAVAILABLE", "Recheck the frozen version before serving.")
        if version["upstream_token"]:
            g.release_token = version["upstream_token"]
            guard.check(g.release_token, serving=True)
        elif not demo:
            raise Problem(503, "DEPENDENCY_UNAVAILABLE", "A validated ETL release is required.")
        if not demo and (version["real_count"] < (1000000 if formal else 10000) or version["simulated_count"]):
            raise Problem(503, "DEPENDENCY_UNAVAILABLE", "The release does not meet the configured scale.")
        if search_client:
            search_client.check(g.db, version, serving=True)
        return version

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/ready")
    def ready():
        version = release()
        return {"status": "ready", "data_version": version["id"], "simulation_count": version["simulated_count"],
                "real_count": version["real_count"], "demo_mode": demo}

    api = Blueprint("api", __name__, url_prefix="/api/v1")
    browser_api = Blueprint("browser_api", __name__, url_prefix="/api/v1/b")

    def browser():
        return request.blueprint == "browser_api"

    def session_view():
        row = g.session
        if request.method == "DELETE":
            g.db.execute("DELETE FROM session WHERE secret_hash=%s", (fingerprint(g.session_token),))
            return identity.cookie_response(Response(status=204), None, secure)
        if request.method == "POST":
            data = json_body()
            only(data, "username password")
            row = identity.login(g.db, data)
        created = g.session is None or request.method == "POST"
        row = row if row is not None else identity.new_session(g.db)
        response = jsonify(identity.session_json(g.db, row, browser()))
        return identity.cookie_response(response, g.session_token, secure) if created else response

    api.route("/auth/session", methods=["GET", "POST", "DELETE"])(session_view)
    browser_api.route("/session", methods=["GET", "POST", "DELETE"])(session_view)

    @api.get("/works")
    @browser_api.get("/works")
    def works():
        if not browser():
            only(request.args, "q sort type year_from year_to institution_ids field_ids query_context page page_size")
        version = release()
        result = catalog.search(g.db, version, request.args, css=search_client)
        if not browser():
            result["items"] = [catalog.public_work(w, result["updated_at"]) for w in result["items"]]
        return result

    @api.get("/works/<wid>")
    @browser_api.get("/works/<wid>")
    def work(wid):
        version = release()
        item = catalog.one(g.db, "work", version, wid)
        updated = stamp(version["published_at"])
        if not browser():
            return catalog.public_work(item, updated)
        return {**item, "source": work_source(item), "updated_at": updated}

    @api.get("/scholars")
    @browser_api.get("/scholars")
    def scholars():
        if not browser():
            only(request.args, "name institution_ids field_ids query_context page page_size")
        result = catalog.search(g.db, release(), request.args, scholars=True)
        if not browser():
            result["items"] = [catalog.public_scholar(s) for s in result["items"]]
        return result

    @api.get("/scholars/<sid>")
    def scholar(sid):
        return catalog.public_scholar(catalog.one(g.db, "scholar", release(), sid))

    @api.get("/scholars/<sid>/portal")
    @browser_api.get("/scholars/<sid>/portal")
    def portal(sid):
        return portals.portal_view(g.db, release(), sid, request.args, browser())

    @api.get("/scholars/<sid>/portal/works")
    def portal_works(sid):
        return portals.portal_view(g.db, release(), sid, request.args, only_category=True)

    @api.get("/statistics/<operation>")
    def statistics(operation):
        if operation not in ("distributions", "cooperations", "hotspots"):
            raise missing()
        return catalog.stats(g.db, release(), request.args, operation)

    @browser_api.get("/stats/<operation>")
    def browser_stats(operation):
        args = request.args.copy()
        mapping = {"types": "type", "institutions": "institution", "fields": "field"}
        if operation in mapping:
            args["dimension"] = mapping[operation]
            operation = "distributions"
        elif operation == "collaborations":
            operation = "cooperations"
        elif operation != "hotspots":
            raise missing()
        return catalog.stats(g.db, release(), args, operation, browser=True)

    @browser_api.get("/catalog-status")
    def catalog_status():
        version = release()
        return {"simulation_count": version["simulated_count"], "real_count": version["real_count"]}

    @browser_api.get("/facets")
    def facets():
        version = release()
        result = {"data_version": version["id"]}
        for field in ("fields", "institutions"):
            result[field] = g.db.execute(f"""
                SELECT r->>'id' AS id, min(r->>'name') AS name FROM work w
                CROSS JOIN LATERAL jsonb_array_elements(w.payload->'{field}') r
                WHERE release_id=%s GROUP BY 1 ORDER BY 1
            """, (version["id"],)).fetchall()
        return result

    @api.post("/private/evidence")
    @browser_api.post("/private/evidence")
    def upload():
        aid = identity.actor()
        result = claims.upload(g.db, aid, request.form, request.files.get("file"), scanner, demo,
                               store=evidence_store, dsn=dsn)
        return result, 202, {"Location": "/api/v1/private/evidence/" + result["evidence_id"]}

    @api.get("/private/evidence/<eid>")
    def evidence(eid):
        aid = identity.actor()
        return claims.evidence(g.db, aid, g.session["role"] == "admin", eid)

    @api.get("/private/evidence/<eid>/content")
    def material(eid):
        aid = identity.actor()
        item = claims.evidence(g.db, aid, g.session["role"] == "admin", eid, content=True,
                               store=evidence_store, allow_local=demo)
        extension = {"image/png": "png", "image/jpeg": "jpg", "application/pdf": "pdf"}[item["media_type"]]
        return Response(item["payload"], mimetype=item["media_type"],
                        headers={"Content-Disposition": f'attachment; filename="evidence.{extension}"',
                                 "Content-Security-Policy": "sandbox"})

    @api.post("/claims")
    @browser_api.post("/claims")
    def apply():
        aid = identity.actor()
        result = claims.create_claim(g.db, aid, release(), json_body(), browser())
        return result, 201, {"Location": "/api/v1/claims/" + result.get("application_id", result.get("id"))}

    @api.get("/me/claims")
    @browser_api.get("/me/claims")
    def my_claims():
        aid = identity.actor()
        version = release() if browser() else None
        result = claims.list_claims(g.db, aid, request.args, browser(), version)
        return jsonify(result["items"]) if browser() else result

    @api.get("/claims/<cid>")
    def claim(cid):
        return claims.claim_json(g.db, claims.claim_row(g.db, cid, identity.actor()))

    @browser_api.get("/admin/claims")
    def review_queue():
        aid = identity.actor(admin=True)
        return jsonify(claims.list_claims(g.db, aid, request.args, True, release(), review=True)["items"])

    @api.post("/admin/claims/<cid>/reviews")
    @browser_api.post("/admin/claims/<cid>/decision")
    def review(cid):
        aid = identity.actor(admin=True)
        return claims.review_claim(g.db, aid, release(), cid, json_body(), browser())

    @browser_api.get("/scholars/<sid>/maintain")
    def maintain(sid):
        aid = identity.actor()
        return portals.maintain(g.db, release(), sid, aid)

    @api.patch("/me/portals/<sid>")
    @browser_api.patch("/scholars/<sid>/profile")
    def edit_portal(sid):
        aid = identity.actor()
        return portals.update_portal(g.db, release(), aid, sid, json_body(), browser())

    @api.put("/me/portals/<sid>/display-selections/<wid>")
    @browser_api.put("/scholars/<sid>/visibility")
    def visibility(sid, wid=None):
        aid = identity.actor()
        return portals.display(g.db, release(), aid, sid, json_body(), wid)

    @api.post("/governance-requests")
    def propose():
        aid = identity.actor()
        result = portals.propose(g.db, release(), aid, json_body())
        return result, 201, {"Location": "/api/v1/governance-requests/" + result["request_id"]}

    @api.get("/governance-requests/<rid>")
    def governance(rid):
        return portals.governance(g.db, identity.actor(), rid)

    from .task_api import register_tasks
    register_tasks(api, browser_api, etl_path, sources_path)
    app.register_blueprint(api)
    app.register_blueprint(browser_api)
    return app


def work_source(item):
    return item.get("source") or {"name": None, "url": None, "link_status": "unknown"}


def json_body():
    if not request.is_json:
        raise invalid("body", "Send JSON.")
    if request.content_length is None or request.content_length > 65536:
        raise invalid("body", "Maximum JSON size is 64 KiB.")
    value = request.get_json()
    if not isinstance(value, dict):
        raise invalid("body")
    return value
