"""SPEC-A-CLOUD-STATS-02. Read an existing, verified A-group DBLP publication."""
from datetime import datetime
import re

from .cloud import available
from .domain import ServiceError, TYPES


def read_distribution(directory, reader_factory, filters, supplied, requested):
    kinds, low, high, _, _ = filters
    report = directory.report
    version = directory.version
    available(report["scope"] == "dblp-real" and type(report["simulated"]) is int
              and report["simulated"] == 0 and type(report["real"]) is int and report["real"] > 0
              and re.fullmatch("[0-9a-f]{64}", report["prefix_sha256"])
              and version == "dblp-real-" + report["prefix_sha256"][:16]
              and datetime.fromisoformat(directory.timestamp.replace("Z", "+00:00")).tzinfo is not None)
    if requested is not None and requested != version:
        raise ServiceError("CONFLICT", "数据版本已变化，请刷新")
    context = directory.context(supplied, "distribution", "type", filters)
    with reader_factory(directory, requested) as reader:
        available(reader.version == version and type(reader.total) is int and reader.total == report["real"])
        reader.ready()  # CSS must report the same count for this physical index.
        total = reader.total
        if kinds and "paper" not in kinds:
            total = 0
        elif low is not None or high is not None:
            # The existing (version, year, work_id) index covers this exact range.
            row = reader.db.execute(
                "SELECT count(*) AS n FROM soff_a_read.paper WHERE version=%s AND year BETWEEN %s AND %s",
                (version, low or 1000, high or 9999)).fetchone()
            available(row and type(row["n"]) is int and 0 <= row["n"] <= reader.total)
            total = row["n"]

        # Revalidate after the cross-service request and any range query.
        current = reader.db.execute("""
            SELECT version, total, report FROM soff_a_read.current_batch
              JOIN soff_a_read.batch USING(version) WHERE scope='dblp-real' AND verified
        """).fetchone()
        available(current and current["version"] == version and current["total"] == reader.total
                  and current["report"] == report)

    counts = {k: total if k == "paper" else 0 for k in TYPES}
    groups = [dict(id=k, count=n, rank=1 + sum(v > n for v in counts.values()),
                   share=n / total if total else None)
              for k, n in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))]
    return dict(data_version=version, query_context=context, updated_at=directory.timestamp,
                counting_rule="DBLP 真实论文发布批次内按唯一 work_id 计数，类型互斥",
                dimension="type", groups=groups, denominator=total, unknown_count=0)
