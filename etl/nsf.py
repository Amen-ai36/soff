"""Freeze a bounded page of NSF research funding project metadata."""

import re
from datetime import datetime
from pathlib import Path

from .public_sample import check_sample, request_json, sample_main, write_sample
from .sources import SourceError


ENDPOINT = "https://api.nsf.gov/services/v1/awards.json"
LICENSE_URL = "https://www.nsf.gov/funding/award-search#additional-information"
FIELDS = ("title", "publication_date", "funder", "funder_award_id")


def project_rows(payload, limit):
    try:
        results = payload["response"]["award"]
        if not isinstance(results, list) or len(results) > limit:
            raise ValueError
        rows = []
        keys = set()
        for project in results:
            key, title = project["id"], project["title"]
            if (not isinstance(key, str) or not re.fullmatch(r"[0-9]{1,20}", key)
                    or key in keys or not isinstance(title, str) or not title.strip()):
                raise ValueError
            keys.add(key)
            date = project.get("date")
            rows.append({"id": key, "title": title, "funder_award_id": key, "funder": "NSF",
                         "publication_date": datetime.strptime(date, "%m/%d/%Y").date().isoformat() if date else None})
        return rows
    except (AttributeError, ValueError, TypeError, KeyError) as exc:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", "NSF 返回的数据结构或项目编号无效") from exc


def freeze(output, scope, version, limit, approved):
    output = Path(output)
    check_sample(output, scope, version, limit, 25)
    params = {"keyword": "software", "rpp": limit, "offset": 0}
    rows = project_rows(request_json(ENDPOINT, params, "NSF"), limit)
    source = {
        "id": "nsf", "type": "project", "url": ENDPOINT,
        "license_ref": "NSF-Award-Search-Public-Domain", "approved": approved,
        "policy": {"access": True, "collect": True, "store": True,
                   "store_fields": list(FIELDS), "display_fields": list(FIELDS)},
    }
    return write_sample(output, scope, version, rows, source=source, params=params, license_url=LICENSE_URL)


if __name__ == "__main__":
    raise SystemExit(sample_main(__doc__, "nsf-sample", freeze))
