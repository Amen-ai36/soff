"""Freeze a bounded page of OpenAlex article metadata for local import."""

import re
from pathlib import Path

from .public_sample import check_sample, request_json, sample_main, write_sample
from .sources import SourceError


ENDPOINT = "https://api.openalex.org/works"
LICENSE_URL = "https://help.openalex.org/data/how-its-built/#share"
FIELDS = ("title", "doi", "publication_date")


def article_rows(payload, limit):
    try:
        results = payload["results"]
        if not isinstance(results, list) or len(results) > limit:
            raise ValueError
        rows = []
        keys = set()
        for work in results:
            key, title, year = work["id"], work["display_name"], work["publication_year"]
            doi = work["doi"]
            if (not isinstance(key, str) or not re.fullmatch(r"https://openalex\.org/W[0-9]+", key)
                    or not isinstance(title, str) or not title.strip() or key in keys
                    or work["type"] != "article" or (year is not None and type(year) is not int)
                    or (doi is not None and not isinstance(doi, str))):
                raise ValueError
            keys.add(key)
            rows.append({"id": key, "title": title, "doi": doi, "publication_date": year})
        return rows
    except (ValueError, TypeError, KeyError) as exc:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", "OpenAlex 返回的数据结构或论文类型无效") from exc


def request_articles(limit):
    params = {"filter": "type:article", "per_page": limit,
              "select": "id,display_name,doi,publication_year,type"}
    payload = request_json(ENDPOINT, params, "OpenAlex")
    return article_rows(payload, limit), params


def freeze(output, scope, version, limit, approved):
    output = Path(output)
    check_sample(output, scope, version, limit, 100)
    rows, params = request_articles(limit)
    source = {
        "id": "openalex", "type": "paper", "url": ENDPOINT,
        "license_ref": "OpenAlex-CC0-1.0", "approved": approved,
        "policy": {"access": True, "collect": True, "store": True,
                   "store_fields": list(FIELDS), "display_fields": list(FIELDS)},
    }
    return write_sample(output, scope, version, rows, source=source, params=params, license_url=LICENSE_URL)


if __name__ == "__main__":
    raise SystemExit(sample_main(__doc__, "openalex-sample", freeze))
