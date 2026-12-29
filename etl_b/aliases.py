"""SPEC-M7-RESOLVE §5.1：从 ROR 数据转储构建机构别名/ROR 对照表（离线工具，不改管线）。

用法：
    python -B -m etl_b.aliases --ror ror-data-dump.json --out organization_aliases.json

输出是清单 ``organization_aliases`` 字段可直接使用的 JSON 对象：``{名称比较键: "https://ror.org/<code>"}``。
工具输出只是候选表，须人工批准后才能写入清单。规则：
- 只收录 status=active（缺省视为 active）且 ROR 格式合法的记录；
- 只取显示名与别名（types 含 ror_display / alias；旧版转储取 name / aliases），不取 acronym、label；
- 同一比较键对应多个不同 ROR 时整键丢弃并计数；不做模糊匹配、不做父子合并。
"""
import argparse
import json
import sys
from pathlib import Path

from .clean import normalize_ror, text_key

_NAME_TYPES = ("ror_display", "alias")


def _names(record):
    """取一条 ROR 记录的显示名与别名（兼容 names[] 新格式与 name/aliases 旧格式）。"""
    names = record.get("names")
    if isinstance(names, list):
        out = []
        for item in names:
            if not isinstance(item, dict):
                continue
            types = item.get("types") if isinstance(item.get("types"), list) else []
            if any(t in _NAME_TYPES for t in types):
                out.append(item.get("value"))
        return out
    out = [record.get("name")]
    aliases = record.get("aliases")
    if isinstance(aliases, list):
        out.extend(aliases)
    return out


def build_alias_table(records):
    """ROR 记录序列 → {名称比较键: ROR URL}，按比较键排序；有歧义或不活跃的记录不收录。"""
    candidates = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        if record.get("status", "active") != "active":
            continue
        ror, state = normalize_ror(record.get("id"))
        if state != "ok":
            continue
        for name in _names(record):
            key = text_key(name) if isinstance(name, str) else None
            if key:
                candidates.setdefault(key, set()).add(ror)
    return {key: next(iter(values)) for key, values in sorted(candidates.items()) if len(values) == 1}


def _stats(records):
    dropped_inactive = sum(1 for r in records if isinstance(r, dict) and r.get("status", "active") != "active")
    seen = {}
    for record in records:
        if not isinstance(record, dict) or record.get("status", "active") != "active":
            continue
        ror, state = normalize_ror(record.get("id"))
        if state != "ok":
            continue
        for name in _names(record):
            key = text_key(name) if isinstance(name, str) else None
            if key:
                seen.setdefault(key, set()).add(ror)
    ambiguous = sum(1 for values in seen.values() if len(values) > 1)
    return {"records": len(records), "keys": len(seen) - ambiguous, "dropped_ambiguous": ambiguous,
            "dropped_inactive": dropped_inactive}


def load_ror_records(path):
    """读取 ROR 数据转储：JSON 数组（官方转储）或每行一个 JSON 对象的 JSONL。"""
    text = Path(path).read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except ValueError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    if not isinstance(data, list):
        raise ValueError("ROR 数据应为 JSON 数组或 JSONL")
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(prog="etl_b.aliases", description="构建机构别名/ROR 对照表（候选表，需人工批准）")
    parser.add_argument("--ror", required=True, help="ROR 数据转储（JSON 数组或 JSONL）")
    parser.add_argument("--out", required=True, help="输出 JSON（清单 organization_aliases 字段格式）")
    args = parser.parse_args(argv)
    try:
        records = load_ror_records(args.ror)
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": "ROR_READ_ERROR", "message": str(exc)}, ensure_ascii=False))
        return 1
    table = build_alias_table(records)
    Path(args.out).write_text(json.dumps(table, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                              encoding="utf-8")
    print(json.dumps(_stats(records), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
