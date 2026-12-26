"""Regression tests for SPEC-M3-DBLP-001."""
import gzip
import json
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from etl.real import build
from scripts.index_scholars import build as index
from service.api import create_server
from service.domain import Service, ServiceError


class GrantTest(unittest.TestCase):
    def test_review_and_write_permissions(self):
        with TemporaryDirectory() as tmp, closing(Service(Path(tmp) / "state.db")) as svc:
            for user in ("applicant", "other", "reviewer"):
                svc.seed_account(user, "test", "user" if user == "other" else "admin")
            applicant, other, reviewer = (svc.login(u, "test") for u in ("applicant", "other", "reviewer"))
            claim = svc.create_claim(applicant, "p", "proof", "request")
            with self.assertRaises(ServiceError):
                svc.update_portal(applicant, "p", "pending", [], 1)
            with self.assertRaises(ServiceError):
                svc.decide_claim(applicant, claim["id"], "APPROVED", "self")
            second = svc.create_claim(other, "p", "other-proof", "request")
            svc.decide_claim(reviewer, second["id"], "APPROVED", "verified")
            with self.assertRaises(ServiceError):
                svc.update_portal(applicant, "p", "no", [], 1)
            result = svc.update_portal(other, "p", "saved", ["math"], 1)
            self.assertEqual(result["version"], 2)
            self.assertNotIn("account_id", result)
            with self.assertRaises(ServiceError):
                svc.update_portal(other, "p", "stale", [], 1)
            self.assertEqual(svc.portal("p")["biography"], "saved")


class ScholarsTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        raw, db = root / "test.gz", root / "paper.db"
        self.index = root / "index.db"
        rows = []
        for i, name in enumerate(["Alias", "Same", "Same"]):
            rows.append(f'<article key="z/{i}"><title>Title {i}</title><year>{2020+i}</year>'
                        f'<author orcid="0000-0002-1825-0097">{name}</author>'
                        '<author orcid="0000-0002-1825-0097">Same</author>'
                        '<author orcid="0000-0001-5109-3700">Coauthor</author>'
                        f'<author>Same</author><ee>10.1234/{i}</ee></article>')
        raw.write_bytes(gzip.compress(("<dblp>" + "".join(rows) + "</dblp>").encode()))
        build(raw, db, 3)
        index(db, self.index)
        self.state = root / "state.db"
        server = create_server(self.state, port=0, dblp=(db, self.index))
        self.base = f"http://127.0.0.1:{server.server_port}/api/v1/"
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def get(self, path, **params):
        with urlopen(self.base + path + "?" + urlencode(params), timeout=5) as r:
            return json.load(r)

    def error(self, code, path, **params):
        with self.assertRaises(HTTPError) as caught:
            self.get(path, **params)
        with caught.exception as res:
            self.assertEqual(res.code, code)

    def test_search_and_portal(self):
        self.assertEqual(self.get("scholars", name="Same")["total"], 4)
        self.assertEqual(self.get("scholars", name="unknown")["total"], 0)
        person = self.get("scholars", name="ＡLIAS")["items"][0]
        path = "scholars/" + person["scholar_id"]
        self.assertEqual(person, self.get(path))
        page = self.get(path + "/portal", page_size=1)
        self.assertFalse(page["is_claimed"])
        self.assertEqual(page["paper"]["total"], 3)
        self.assertEqual(page["award"]["total"], 0)
        self.assertEqual(page["paper"]["items"][0]["year"], 2022)
        more = self.get(path + "/portal/works", page=2, category="paper", page_size=1,
                        query_context=page["paper"]["query_context"])
        self.assertEqual(more["items"][0]["year"], 2021)
        self.error(404, "scholars/unknown")
        self.error(400, "scholars", name="a"*201)
        self.error(400, "scholars", page=0)
        self.error(409, "scholars", query_context="old")
        self.error(400, "works", year_from="x")
        self.assertEqual(self.get("works", scope="dblp-real", simulated="false")["total"], 3)
        self.assertEqual(self.get("works", scope="dblp-real", simulated="true")["total"], 0)

    def test_verified_claim_on_indexed_portal(self):
        sid = self.get("scholars", name="Alias")["items"][0]["scholar_id"]
        with closing(Service(self.state)) as svc:
            for user in ("requester", "reviewer"):
                svc.seed_account(user, "test", "admin")
            applicant = svc.login("requester", "test")
            reviewer = svc.login("reviewer", "test")
            svc.db.execute("INSERT INTO svc_verified_evidence VALUES(?,?,?,datetime('now','+1 hour'))",
                           ("ref", "requester", sid))

        def post(path, token, body, status):
            req = Request(self.base + path, json.dumps(body).encode(),
                          headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            try:
                response = urlopen(req, timeout=5)
            except HTTPError as error:
                response = error
            with response:
                self.assertEqual(response.status, status)
                return json.load(response)

        claim = dict(portal_id=sid, evidence_ref="ref", statement="claim")
        post("claims", reviewer, claim, 403)
        pending = post("claims", applicant, claim, 201)
        path = "admin/claims/" + pending["id"] + "/reviews"
        decision = dict(expected_version=1, decision="APPROVED", reason="review")
        post(path, applicant, decision, 403)
        profile = dict(expected_version=1, biography="profile", interests=["test"])
        edit = "portals/" + sid + "/profile"
        post(edit, applicant, profile, 403)
        post(path, reviewer, decision, 200)
        post(edit, applicant, profile, 200)
        post(edit, applicant, profile, 409)
        portal = self.get("scholars/" + sid + "/portal")
        self.assertEqual((portal["is_claimed"], portal["biography"]), (True, "profile"))

    def test_edges_and_release(self):
        path = "statistics/cooperations"
        first = self.get(path, edge_limit=1)
        second = self.get(path, cursor=first["next_cursor"], edge_limit=10)
        edges = first["edges"] + second["edges"]
        self.assertEqual(len(edges), 7)
        self.assertEqual(max(e["weight"] for e in edges), 3)
        for e in edges:
            self.assertNotEqual(e["source_scholar_id"], e["target_scholar_id"])
            self.assertEqual(len(set(e["supporting_work_ids"])), e["weight"])
        self.assertEqual(len(self.get(path, year_from=2022)["edges"]), 3)
        self.assertFalse(self.get(path, type="award")["edges"])
        self.error(400, path, edge_limit=201)
        self.error(409, path, cursor=first["next_cursor"], year_to=2021)
        self.index.rename(self.index.with_suffix(".old"))
        self.error(503, path)
