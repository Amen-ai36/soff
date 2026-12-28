"""来源注册表与文件适配器（SPEC-M7-INGEST §2）。

只接受清单登记的来源：HTTPS 引用、许可政策、固定文件哈希、字段白名单。
本期适配器读取冻结的 JSONL / CSV 文件；在线 API 适配器只保留 ``SourceError`` 契约，未接入。
"""
import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import SpooledTemporaryFile
from urllib.parse import urlsplit

from .clean import WORK_TYPES, text_key
from .gate import FIELDS


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(json_text(value).encode("utf-8")).hexdigest()


class SourceError(Exception):
    """来源错误。retryable 决定进 RETRY_WAIT 还是 FAILED；retry_after 为秒（已解析）。"""

    def __init__(self, code, message, retryable=False, retry_after=None):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after


@dataclass(frozen=True)
class Source:
    id: str
    work_type: str
    path: Path
    format: str
    sha256: str
    url: str
    license_ref: str
    is_simulated: bool
    approved: bool
    acquired_at: str
    date_format: str
    store_fields: frozenset
    display_fields: frozenset


@dataclass(frozen=True)
class Manifest:
    scope: str
    version: int
    fingerprint: str
    sources: tuple
    organization_aliases: dict
    domain_map: dict
    path: Path
    dataset_version: str = ""
    converted_from_manifest_sha256: str = ""
    converted_files: tuple = ()


_ID = re.compile(r"[\w.-]{1,80}")


def load_manifest(path):
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SourceError("SOURCE_READ_ERROR", "无法读取清单", retryable=True) from exc
    except ValueError as exc:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", "清单不是合法 JSON") from exc
    try:
        if not isinstance(raw, dict) or not isinstance(raw["scope"], str) or not _ID.fullmatch(raw["scope"]):
            raise ValueError
        version = raw["version"]
        if type(version) is not int or version < 1 or not isinstance(raw["sources"], list) or not raw["sources"]:
            raise ValueError
        aliases = raw.get("organization_aliases", {})
        domain_map = raw.get("domain_map", {})
        if not isinstance(aliases, dict) or not all(isinstance(v, str) and v.strip() for v in aliases.values()):
            raise ValueError
        if not isinstance(domain_map, dict) or not all(isinstance(v, str) for v in domain_map.values()):
            raise ValueError
        dataset_version = raw.get("dataset_version", "")
        if not isinstance(dataset_version, str) or (dataset_version and not _ID.fullmatch(dataset_version)):
            raise ValueError
        converted_from = raw.get("converted_from_manifest_sha256", "")
        if not isinstance(converted_from, str) or (converted_from and not re.fullmatch("[0-9a-f]{64}", converted_from)):
            raise ValueError
        converted_files = raw.get("converted_files", [])
        if not isinstance(converted_files, list) or not all(
                isinstance(item, dict) and isinstance(item.get("path"), str)
                and isinstance(item.get("sha256"), str) and re.fullmatch("[0-9a-f]{64}", item["sha256"])
                for item in converted_files):
            raise ValueError
        sources = tuple(_parse_source(path, entry) for entry in raw["sources"])
        if len({s.id for s in sources}) != len(sources):
            raise ValueError
    except SourceError:
        raise
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", "清单格式、范围或版本无效") from exc
    return Manifest(raw["scope"], version, digest(raw), sources,
                    {text_key(k): v for k, v in aliases.items()}, domain_map, path, dataset_version,
                    converted_from, tuple(converted_files))


def _parse_source(manifest_path, entry):
    source_id, work_type = entry["id"], entry["type"]
    if not isinstance(source_id, str) or not _ID.fullmatch(source_id) or work_type not in WORK_TYPES:
        raise ValueError
    fmt, sha = entry["format"], entry["sha256"]
    if fmt not in {"jsonl", "csv"} or not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError
    url = entry["url"]
    parsed = urlsplit(url) if isinstance(url, str) else None
    if not parsed or parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
        raise ValueError
    license_ref = entry["license_ref"]
    if not isinstance(license_ref, str) or not license_ref.strip():
        raise ValueError
    if type(entry["is_simulated"]) is not bool or type(entry["approved"]) is not bool:
        raise ValueError
    acquired_at = entry["acquired_at"]
    if not isinstance(acquired_at, str) or not acquired_at.strip():
        raise ValueError
    policy = entry["policy"]
    if not isinstance(policy, dict) or not all(type(policy.get(k)) is bool for k in ("access", "collect", "store")):
        raise ValueError
    if not all(policy[k] for k in ("access", "collect", "store")):
        raise SourceError("SOURCE_POLICY_BLOCKED", f"来源 {source_id} 未获接入、获取或留存授权")
    lists = [policy.get("store_fields"), policy.get("display_fields")]
    if any(not isinstance(v, list) or not set(v) <= FIELDS for v in lists):
        raise ValueError
    store_fields, display_fields = map(frozenset, lists)
    if not display_fields <= store_fields:
        raise ValueError
    date_format = entry.get("date_format", "iso")
    if date_format not in {"iso", "slash"}:
        raise ValueError
    base = manifest_path.resolve().parent
    path = (base / entry["path"]).resolve()
    if not path.is_relative_to(base):
        raise ValueError
    return Source(source_id, work_type, path, fmt, sha, url, license_ref, entry["is_simulated"],
                  entry["approved"], acquired_at, date_format, store_fields, display_fields)


def _reject_constant(name):
    raise ValueError(name)


class _SpooledTemp(SpooledTemporaryFile):
    """Python 3.11 起 SpooledTemporaryFile 才实现 readable/writable/seekable；3.10 补上。"""

    def readable(self):
        return True

    def writable(self):
        return True

    def seekable(self):
        return True


_INT_COLUMNS = ("year", "citation_count", "award_year")
MAX_LINE_CHARS = 1024 * 1024          # 单行上限（候选值）；超过的行按坏行隔离，不解析


def _coerce_csv(row):
    """CSV 全是字符串。整数列：空串为未知，纯数字转 int，其余保持原样交给清洗判非法。"""
    out = dict(row)
    for key in _INT_COLUMNS:
        value = out.get(key)
        if isinstance(value, str):
            value = value.strip()
            out[key] = None if value == "" else int(value) if re.fullmatch(r"\d+", value) else value
    if isinstance(out.get("authors"), str):
        try:
            out["authors"] = json.loads(out["authors"]) if out["authors"].strip() else None
        except ValueError:
            out["authors"] = "invalid"
    return out


def source_rows(source):
    """逐行产出 dict；单行格式错误产出 None（调用方隔离，保留来源定位）。

    先把文件复制到临时副本并校验 SHA-256，再从副本解析，避免原文件在校验后被改动。
    """
    try:
        with _SpooledTemp(max_size=64 * 1024 * 1024) as frozen, source.path.open("rb") as original:
            hasher = hashlib.sha256()
            while chunk := original.read(1024 * 1024):
                hasher.update(chunk)
                frozen.write(chunk)
            if hasher.hexdigest() != source.sha256:
                raise SourceError("SOURCE_CONTRACT_MISMATCH", f"来源 {source.id} 的文件校验值不匹配")
            frozen.seek(0)
            with io.TextIOWrapper(frozen, encoding="utf-8-sig", newline="") as stream:
                if source.format == "csv":
                    reader = csv.DictReader(stream, strict=True)
                    headers = reader.fieldnames or []
                    if "id" not in headers or len(set(headers)) != len(headers):
                        raise SourceError("SOURCE_CONTRACT_MISMATCH", f"来源 {source.id} 的 CSV 表头无效")
                    for row in reader:
                        yield _coerce_csv(row) if None not in row else None
                else:
                    for line in stream:
                        if not line.strip():
                            continue
                        if len(line) > MAX_LINE_CHARS:
                            yield None
                            continue
                        try:
                            row = json.loads(line, parse_constant=_reject_constant)
                        except ValueError:
                            yield None
                        else:
                            yield row if isinstance(row, dict) else None
    except OSError as exc:
        raise SourceError("SOURCE_READ_ERROR", f"暂时无法读取来源 {source.id}", retryable=True) from exc
    except (UnicodeError, csv.Error) as exc:
        raise SourceError("SOURCE_CONTRACT_MISMATCH", f"来源 {source.id} 编码或 CSV 结构损坏") from exc


def iter_rows(manifest, skip=0):
    """跨来源按清单顺序产出 (全局序号, Source, 来源内行号, row)。跳过前 skip 行。"""
    index = 0
    for source in manifest.sources:
        for local_no, row in enumerate(source_rows(source), 1):
            index += 1
            if index > skip:
                yield index, source, local_no, row
