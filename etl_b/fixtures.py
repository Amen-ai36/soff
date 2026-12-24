"""soff-smoke-v1 夹具转换（SPEC-M7-DEPLOY-ADAPT §8；契约 §3）。

A 组原清单按原字节保存在 etl_b/fixtures/soff-smoke-v1/。转换为 B 组可加载的清单：
- 原 JSONL/CSV 逐字节复制到独立输出目录，不改写成果内容；
- 保留 id/type/url/license_ref/is_simulated/approved/policy 许可值；
- 专利来源的字段名单映射为 B 组字段 patent；
- 补 acquired_at、dataset_version、converted_from_manifest_sha256、converted_files。
"""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

from .gate import FIELDS
from .sources import SourceError, load_manifest

ORIGINAL_MANIFEST_SHA256 = "5988ee3ec791a4d7f06ac8a65b4c08d57f58e3364efe465210ee9161a1b9a2e6"
DATASET_VERSION = "soff-smoke-v1"
DEFAULT_SOURCE_DIR = Path(__file__).resolve().parent / "fixtures" / "soff-smoke-v1"
_PATENT_FIELDS = {"patent_office", "publication_number"}


def convert(source_dir, out_dir, *, acquired_at="2026-12-13T00:00:00Z"):
    """转换 soff-smoke-v1；返回转换清单路径。原清单须与登记摘要一致。"""
    source_dir, out_dir = Path(source_dir).resolve(), Path(out_dir).resolve()
    manifest_path = source_dir / "manifest.json"
    try:
        raw_bytes = manifest_path.read_bytes()
    except OSError as exc:
        raise SourceError("SOURCE_READ_ERROR", "无法读取原清单") from exc
    actual = hashlib.sha256(raw_bytes).hexdigest()
    if actual != ORIGINAL_MANIFEST_SHA256:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", "原清单摘要与 soff-smoke-v1 登记值不一致")
    original = json.loads(raw_bytes.decode("utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)
    converted = []
    for entry in original["sources"]:
        name = entry["path"]
        source_path = (source_dir / name).resolve()
        if not source_path.is_relative_to(source_dir) or not source_path.is_file():
            raise SourceError("SOURCE_CONTRACT_MISMATCH", f"来源文件无效: {name}")
        target = out_dir / name
        shutil.copyfile(source_path, target)
        if hashlib.sha256(target.read_bytes()).hexdigest() != entry["sha256"]:
            raise SourceError("SOURCE_CONTRACT_MISMATCH", f"来源文件摘要不一致: {name}")
        policy = dict(entry["policy"])
        store_fields = list(policy["store_fields"])
        display_fields = list(policy["display_fields"])
        if set(store_fields) & _PATENT_FIELDS:
            store_fields = [f for f in store_fields if f not in _PATENT_FIELDS] + ["patent"]
            display_fields = [f for f in display_fields if f not in _PATENT_FIELDS] + ["patent"]
        bad = (set(store_fields) | set(display_fields)) - FIELDS
        if bad:
            raise SourceError("SOURCE_CONTRACT_MISMATCH", f"转换后字段不在 B 组白名单: {sorted(bad)}")
        policy.update(store_fields=store_fields, display_fields=display_fields)
        new_entry = dict(entry)
        new_entry["policy"] = policy
        new_entry["acquired_at"] = acquired_at
        converted.append(new_entry)

    converted_manifest = {
        "scope": original["scope"],
        "version": original["version"],
        "sources": converted,
        "organization_aliases": original.get("organization_aliases", {}),
        "dataset_version": DATASET_VERSION,
        "converted_from_manifest_sha256": ORIGINAL_MANIFEST_SHA256,
        "converted_files": [
            {"path": e["path"], "sha256": e["sha256"], "size": (out_dir / e["path"]).stat().st_size}
            for e in converted
        ],
    }
    out_manifest = out_dir / "converted-manifest.json"
    out_manifest.write_text(json.dumps(converted_manifest, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    load_manifest(out_manifest)          # 立即校验转换结果可被 B 组加载
    return out_manifest


def main(argv=None):
    parser = argparse.ArgumentParser(prog="etl_b.fixtures")
    sub = parser.add_subparsers(dest="cmd", required=True)
    conv = sub.add_parser("convert")
    conv.add_argument("--source", default=str(DEFAULT_SOURCE_DIR))
    conv.add_argument("--out", required=True)
    conv.add_argument("--acquired-at", default="2026-12-13T00:00:00Z")
    args = parser.parse_args(argv)
    if args.cmd == "convert":
        path = convert(args.source, args.out, acquired_at=args.acquired_at)
        print(json.dumps({"converted_manifest": str(path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
