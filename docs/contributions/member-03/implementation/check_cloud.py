"""Read-only A candidate checks for SPEC-M3-CLOUD-001 and SPEC-M3-DBLP-001."""
import argparse
import json
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import urlopen


def require(condition, label):
    if not condition:
        raise ValueError(label)


def get(base, path, status=200, **params):
    url = base.rstrip("/") + "/api/v1/" + path
    if params:
        url += "?" + urlencode(params)
    try:
        response = urlopen(url, timeout=15)
    except HTTPError as error:
        response = error
    with response:
        require(response.status == status, f"{path.split('/')[0]}: HTTP {response.status}, expected {status}")
        return json.load(response)


def check(base, version, total):
    scope = dict(scope="dblp-real", simulated="false")

    def read(path, **params):
        result = get(base, path, **params)
        require(result["data_version"] == version, "unexpected release")
        return result

    def detail(wid):
        row = read("works/" + quote(wid, safe=""), **scope)
        require(row["work_id"] == wid and row["source_id"] == "dblp"
                and row["is_simulated"] is False, "unexpected work or source")
        return row

    require(get(base, "catalog")["dblp"] is True, "DBLP disabled")
    query = dict(page=1, page_size=5, sort="relevance")
    first = read("works", **scope, q="", **query)
    stats = read("statistics", **scope)
    require(first["total"] == stats["total"] == stats["by_type"]["paper"] == total, "counts")
    item = first["items"][0]
    row = detail(item["work_id"])
    require(all(row[k] == v for k, v in item.items()), "list/detail mismatch")
    doi = read("works", **scope, q=row["doi"])
    require(doi["total"] == 1 and doi["items"] == [item], "DOI lookup")
    last = read("works", **scope, page=(total + 4) // 5, page_size=5)
    require(len(last["items"]) == (total - 1) % 5 + 1 and last["total"] == total, "last page")
    matches = read("works", **scope, q="learning", **query)
    require(matches["total"] > 0 and matches["items"] and
            all("learning" in w["title"].casefold() for w in matches["items"]), "keyword")
    sample = detail(matches["items"][0]["work_id"])
    sid = sample["authors"][0]["scholar_id"]
    portal = read("scholars/" + quote(sid, safe="") + "/portal", page_size=5)
    require(portal["scholar"]["scholar_id"] == sid and portal["paper"]["data_version"] == version
            and portal["paper"]["items"] and all(sid in w["scholar_ids"] for w in portal["paper"]["items"]),
            "portal authorship")
    graph = read("statistics/cooperations", scope="dblp-real", edge_limit=30)
    edge = graph["edges"][0]
    pair = {edge["source_scholar_id"], edge["target_scholar_id"]}
    ids = edge["supporting_work_ids"]
    require(len(pair) == 2 and len(ids) == len(set(ids)) == edge["weight"] > 0, "edge weight")
    evidence = detail(ids[0])
    require(pair <= {a["scholar_id"] for a in evidence["authors"]}, "missing coauthors")
    for path, params, status, category in [
        ("works", {"page": 0}, 400, "INVALID_INPUT"),
        ("works/missing", {}, 404, "NOT_FOUND"),
        ("works", {"data_version": "obsolete"}, 409, "CONFLICT"),
    ]:
        require(get(base, path, status, **scope, **params)["category"] == category, category)
    return dict(data_version=version, total=total, keyword_hits=matches["total"],
                portal_papers=portal["paper"]["total"], edges_checked_for_evidence=1)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("base", help="A site origin, without /api/v1")
    cli.add_argument("--version", required=True)
    cli.add_argument("--total", type=int, default=1_000_000)
    args = cli.parse_args()
    print(json.dumps(check(args.base, args.version, args.total)))
