"""Check unauthenticated HTTP response shapes against the team's OpenAPI 3.0 file."""

import json, sys, urllib.request
from pathlib import Path
from jsonschema import Draft7Validator, FormatChecker

doc = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
assert doc["info"]["version"] == "0.3.0-joint-baseline"


def expand(node):
    if isinstance(node, list):
        return [expand(x) for x in node]
    if not isinstance(node, dict):
        return node
    out = {k: expand(v) for k, v in node.items()}
    if out.pop("nullable", False):
        return {"anyOf": [out, {"type": "null"}]}
    return out


def check(path, model):
    url = "http://localhost:17404/api/v1" + path
    with urllib.request.urlopen(url, timeout=10) as response:
        data = json.load(response)
    schema = {
        "components": expand(doc["components"]),
        "$ref": "#/components/schemas/" + model,
    }
    Draft7Validator(schema, format_checker=FormatChecker()).validate(data)
    print("PASS", model)
    return data


check("/auth/session", "Session")
works = check("/works?page_size=5", "WorkPage")
check("/works/" + works["items"][0]["work_id"], "Work")
people = check("/scholars", "ScholarPage")
scholar = "/scholars/" + people["items"][0]["scholar_id"]
check(scholar, "Scholar")
check(scholar + "/portal", "Portal")
for d in ["type", "institution", "field"]:
    stats = check("/statistics/distributions?dimension=" + d, "Distribution")
    assert stats["data_version"] == works["data_version"]
    if d == "type":
        assert sum(r["count"] for r in stats["groups"]) == works["total"]
check("/statistics/cooperations", "Cooperations")
