"""SPEC-M8-JOINT. Scope the alias read to the deployment's indices."""
import io
import json
import unittest
from unittest.mock import Mock

from backend_b import css


PREFIX = "soff-dev-b-m8-joint1-"
ALIAS = PREFIX+"current"
INDEX = PREFIX+"idx_"+"a"*32
OLD = PREFIX+"idx_"+"b"*32
OPTIONS = "/_alias?expand_wildcards=all&allow_no_indices=true&ignore_unavailable=false"
PATH = "/"+PREFIX+"*"+OPTIONS
CURRENT = {"aliases": {ALIAS: {}}}
INACTIVE = {"aliases": {}}


class ScopedAlias(unittest.TestCase):
    def setUp(self):
        self.c = object.__new__(css.SearchClient)
        self.c.host = "service.invalid"
        self.c.prefix, self.c.alias, self.c.headers = PREFIX, ALIAS, {}
        self.c.connect = Mock()

    def prepare(self, body, status=200):
        response = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
        response.status = status
        conn = Mock()
        conn.getresponse.return_value = response
        self.c.connect.reset_mock()
        self.c.connect.return_value = conn
        return conn

    def assert_one_read(self, conn, path=PATH):
        self.c.connect.assert_called_once_with()
        conn.request.assert_called_once()
        self.assertEqual(conn.request.call_args.args[:3], ("GET", path, None))
        conn.close.assert_called_once_with()

    def denied(self, body, status=200):
        conn = self.prepare(body, status)
        with self.assertRaises(css.Problem) as exc:
            self.c.targets()
        self.assertEqual((exc.exception.status, exc.exception.code), (503, "DEPENDENCY_UNAVAILABLE"))
        self.assert_one_read(conn)

    def test_empty_and_unaliased_candidate(self):
        for body in ({}, {INDEX: INACTIVE}, {OLD: INACTIVE, INDEX: INACTIVE}):
            with self.subTest(body=body):
                conn = self.prepare(body)
                self.assertEqual(self.c.targets(), [])
                self.assert_one_read(conn)

    def test_unique_current_among_historical_and_new_indices(self):
        for body in ({INDEX: CURRENT}, {INDEX: CURRENT, OLD: INACTIVE}, {OLD: INACTIVE, INDEX: CURRENT}):
            with self.subTest(body=body):
                conn = self.prepare(body)
                self.assertEqual(self.c.targets(), [INDEX])
                self.assert_one_read(conn)

    def test_multiple_targets_are_not_removed_automatically(self):
        self.denied({OLD: CURRENT, INDEX: CURRENT})

    def test_non_200_never_means_empty(self):
        for code in (201, 202, 204, 206, 301, 302, 400, 401, 403, 404, 409, 429, 500, 503):
            with self.subTest(status=code):
                self.denied({}, code)

    def test_bad_index_even_if_unaliased(self):
        for name in (INDEX[:-1], INDEX+"0", INDEX.upper(), PREFIX+"idx_"+"z"*32, ALIAS,
                     INDEX.replace("joint1-", "joint1-old-"), INDEX.replace("joint1", "joint2"),
                     INDEX.replace("dev-b", "dev-a"), "_shards", "error"):
            with self.subTest(index=name):
                self.denied({INDEX: CURRENT, name: INACTIVE})

    def test_malformed_or_unrelated_aliases(self):
        for meta in (None, [], {}, {"aliases": []}, {"aliases": None},
                     {"aliases": {}, "partial": True}, {"aliases": {ALIAS: None}},
                     {"aliases": {ALIAS: {"filter": {}}}}, {"aliases": {ALIAS: {"routing": "a"}}},
                     {"aliases": {ALIAS: {"is_write_index": True}}}, {"aliases": {"other": {}}},
                     {"aliases": {ALIAS: {}, ALIAS+"-other": {}}}):
            with self.subTest(metadata=meta):
                self.denied({INDEX: meta})

    def test_duplicate_keys_invalid_json_and_truncation(self):
        duplicate = ('{"%s":{"aliases":{}},"%s":{"aliases":{}}}' % (INDEX, INDEX)).encode()
        nested = ('{"%s":{"aliases":{"%s":{},"%s":{}}}}' % (INDEX, ALIAS, ALIAS)).encode()
        for body in (duplicate, nested, b"", b"{", b"<html>", b"{}"+b" "*1048575,
                     False, [], None, {"status": 404}, {"_shards": {"failed": 1}}):
            with self.subTest(kind=type(body).__name__):
                self.denied(body)

    def test_transport_error_never_falls_back_to_global_alias(self):
        self.c.connect.side_effect = TimeoutError()
        with self.assertRaises(css.Problem):
            self.c.targets()
        self.c.connect.assert_called_once_with()

    def test_no_untrusted_prefix_or_alias_reaches_transport(self):
        for prefix in ("", "*", "soff-dev-a-m8-joint1-", PREFIX+"*/", PREFIX+"?all=1-",
                       PREFIX+",other-", "soff-dev-b-m8-"+"x"*25+"-", "m8-test-"+"a"*16+"-"):
            self.c.prefix, self.c.alias = prefix, prefix+"current"
            with self.subTest(prefix=prefix), self.assertRaises(css.Problem):
                self.c.targets()
        self.c.prefix, self.c.alias = PREFIX, "other"
        with self.assertRaises(css.Problem):
            self.c.targets()
        self.c.connect.assert_not_called()

    def test_legacy_prefix_does_not_include_deployment_slots(self):
        self.c.prefix = "soff-dev-b-m8-"
        self.c.alias = self.c.prefix+"current"
        conn = self.prepare({})
        self.assertEqual(self.c.targets(), [])
        self.assert_one_read(conn, "/soff-dev-b-m8-idx_*"+OPTIONS)

    def test_independent_local_adapter(self):
        del self.c.host
        self.c.prefix = "m8-test-"+"a"*16+"-"
        self.c.alias = self.c.prefix+"current"
        conn = self.prepare({})
        self.assertEqual(self.c.targets(), [])
        self.assert_one_read(conn, "/"+self.c.prefix+"*"+OPTIONS)

    def test_check_requires_alias_matching_published_database_index(self):
        db = Mock()
        db.execute.return_value.fetchone.return_value = {"index_name": OLD}
        conn = self.prepare({INDEX: CURRENT, OLD: INACTIVE})
        with self.assertRaises(css.Problem):
            self.c.check(db, {"id": "sample"})
        self.assert_one_read(conn)

    def test_check_counts_the_verified_generation_on_the_concrete_index(self):
        db = Mock()
        db.execute.return_value.fetchone.return_value = {"index_name": INDEX}
        conn = self.prepare({INDEX: CURRENT, OLD: INACTIVE})
        counter = self.prepare({"count": 10})
        self.c.connect.side_effect = [conn, counter]
        v = {"id": "dv_example", "real_count": 10, "simulated_count": 0}
        self.c.check(db, v)
        self.assertEqual(v["css_index"], INDEX)
        self.assertEqual(conn.request.call_args.args[:3], ("GET", PATH, None))
        method, path, body = counter.request.call_args.args[:3]
        self.assertEqual((method, path), ("POST", "/"+INDEX+"/_count"))
        self.assertEqual(json.loads(body), {"query": {"term": {"generation_id": v["id"]}}})


if __name__ == "__main__":
    unittest.main()
