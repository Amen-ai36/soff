"""SPEC-M7-RESOLVE §6.1：作者消歧指标（只读数据库）。

用法：
    python -B -m etl_b.metrics --db path/to/etl.sqlite3 [--labels labeled.jsonl]

- 描述性统计直接由有效、未撤回观测的作者条目（"作者提及"）算出；
- Precision / Recall / F1 只在提供独立人工标注样本时计算；没有样本时报告"不适用"。
  标注样本每行 ``{"source", "source_record_id", "position", "gold"}``，预测值取观测载荷里该
  提及的 ``scholar_id``；以提及对为单位计算 TP / FP / FN。
"""
import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

NA = "不适用"
_NO_LABELS = "没有独立人工标注样本，Precision/Recall/F1 不适用"

_FROM = "FROM observation o, json_each(o.payload, '$.fields.authors') a "
_WHERE = "WHERE o.disposition='valid' AND o.withdrawn=0 AND json_type(o.payload, '$.fields.authors')='array'"
_MENTIONS = _FROM + _WHERE
_STRONG = " AND (json_extract(a.value,'$.orcid') IS NOT NULL OR json_extract(a.value,'$.source_author_id') IS NOT NULL)"


def _rows(conn, sql, args=()):
    return conn.execute(sql, args).fetchall()


def pairwise_prf(pairs):
    """提及对为单位的 Precision / Recall / F1。pairs 为 (gold, pred) 序列；零分母报告不适用。"""
    gold, pred, both = Counter(), Counter(), Counter()
    for g, p in pairs:
        gold[g] += 1
        pred[p] += 1
        both[(g, p)] += 1
    tp = sum(c * (c - 1) // 2 for c in both.values())
    pred_pairs = sum(c * (c - 1) // 2 for c in pred.values())
    gold_pairs = sum(c * (c - 1) // 2 for c in gold.values())
    fp, fn = pred_pairs - tp, gold_pairs - tp
    precision = tp / (tp + fp) if tp + fp else NA
    recall = tp / (tp + fn) if tp + fn else NA
    f1 = (2 * precision * recall / (precision + recall)
          if isinstance(precision, float) and isinstance(recall, float) and precision + recall else NA)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1}


def _basis_metrics(conn):
    rows = _rows(conn, "SELECT CASE WHEN json_extract(a.value,'$.orcid') IS NOT NULL THEN 'orcid' "
                       "WHEN json_extract(a.value,'$.source_author_id') IS NOT NULL THEN 'source_author_id' "
                       "ELSE 'none' END AS basis, COUNT(*) AS mentions, "
                       "COUNT(DISTINCT json_extract(a.value,'$.scholar_id')) AS scholars " + _MENTIONS +
                       " GROUP BY 1")
    mentions = {"total": 0, "orcid": 0, "source_author_id": 0, "none": 0}
    scholars = {"strong": 0, "none": 0, "total": 0}
    for row in rows:
        mentions[row["basis"]] = row["mentions"]
        mentions["total"] += row["mentions"]
        if row["basis"] == "none":
            scholars["none"] += row["scholars"]
        else:
            scholars["strong"] += row["scholars"]
    scholars["total"] = scholars["strong"] + scholars["none"]
    return mentions, scholars


def _strong_distribution(conn):
    rows = _rows(conn, "SELECT c AS mentions, COUNT(*) AS scholars FROM ("
                       "SELECT json_extract(a.value,'$.scholar_id') AS sid, COUNT(*) AS c " + _MENTIONS + _STRONG +
                       " GROUP BY 1) GROUP BY c ORDER BY c")
    return {str(row["mentions"]): row["scholars"] for row in rows}


def _name_key_metrics(conn):
    rows = _rows(conn, "SELECT n AS scholars, COUNT(*) AS name_keys FROM ("
                       "SELECT json_extract(a.value,'$.name_key') AS nk, "
                       "COUNT(DISTINCT json_extract(a.value,'$.scholar_id')) AS n " + _MENTIONS +
                       " AND json_extract(a.value,'$.name_key') IS NOT NULL GROUP BY 1) GROUP BY n")
    single = sum(row["name_keys"] for row in rows if row["scholars"] == 1)
    multiple = sum(row["name_keys"] for row in rows if row["scholars"] > 1)
    return {"total": single + multiple, "single_scholar": single, "multiple_scholars": multiple}


def _institution_metrics(conn):
    row = conn.execute(
        "SELECT COUNT(*) AS entries, COALESCE(SUM(CASE WHEN json_extract(i.value,'$.resolved') THEN 1 ELSE 0 END), 0)"
        " AS resolved FROM observation o, json_each(o.payload, '$.fields.authors') a, "
        "json_each(a.value, '$.institutions') i " + _WHERE).fetchone()
    return {"entries": row["entries"], "resolved": row["resolved"]}


def _predicted_scholar(conn, label):
    row = conn.execute(
        "SELECT json_extract(a.value,'$.scholar_id') AS sid FROM observation o, "
        "json_each(o.payload, '$.fields.authors') a WHERE o.source=? AND o.source_record_id=? "
        "AND o.disposition='valid' AND o.withdrawn=0 AND json_extract(a.value,'$.position')=?",
        (label.get("source"), label.get("source_record_id"), label.get("position"))).fetchone()
    return row["sid"] if row else None


def _labeled_metrics(conn, labels):
    pairs, missing = [], 0
    for label in labels:
        pred = _predicted_scholar(conn, label)
        if pred is None or not label.get("gold"):
            missing += 1
            continue
        pairs.append((label["gold"], pred))
    out = pairwise_prf(pairs)
    out.update(sample_size=len(pairs), missing_labels=missing)
    return out


def author_metrics(conn, labels=None):
    """作者消歧指标。labels 为标注样本行列表；为 None 时标注评估报告不适用。"""
    mentions, scholars = _basis_metrics(conn)
    scholars["strong_mentions_per_scholar"] = _strong_distribution(conn)
    if labels is None:
        labeled = {"tp": 0, "fp": 0, "fn": 0, "precision": NA, "recall": NA, "f1": NA, "reason": _NO_LABELS}
    else:
        labeled = _labeled_metrics(conn, labels)
    return {"mentions": mentions, "scholars": scholars, "name_keys": _name_key_metrics(conn),
            "institutions": _institution_metrics(conn), "labeled": labeled}


def load_labels(path):
    """标注样本 JSONL：每行 {"source", "source_record_id", "position", "gold"}。"""
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def connect_readonly(path, immutable=False):
    """只读打开数据库（不建表、不改日志模式）；``immutable`` 用于不再变化的归档库，不产生 -shm/-wal。"""
    uri = Path(path).resolve().as_uri() + "?mode=ro" + ("&immutable=1" if immutable else "")
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def main(argv=None):
    parser = argparse.ArgumentParser(prog="etl_b.metrics", description="作者消歧指标（SPEC-M7-RESOLVE §6.1）")
    parser.add_argument("--db", required=True, help="etl.sqlite3 路径（只读打开）")
    parser.add_argument("--labels", help="独立人工标注样本 JSONL（可选；不提供时 P/R/F1 报告不适用）")
    parser.add_argument("--immutable", action="store_true", help="归档库只读：不创建 -shm/-wal 旁路文件")
    args = parser.parse_args(argv)
    try:
        conn = connect_readonly(args.db, immutable=args.immutable)
    except sqlite3.Error as exc:
        print(json.dumps({"error": "DB_OPEN_ERROR", "message": str(exc)}, ensure_ascii=False))
        return 1
    try:
        labels = load_labels(args.labels) if args.labels else None
        out = author_metrics(conn, labels)
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": "LABELS_READ_ERROR", "message": str(exc)}, ensure_ascii=False))
        return 1
    finally:
        conn.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
