"""SPEC-M7-CLEAN：确定性清洗规则（B 组候选实现，纯函数，无网络和文件 I/O）。

处置：``valid`` / ``quarantine``。许可相关的 ``filtered`` 由 ``gate`` 判定。
字段级的非法值（年份、日期、引用数、金额）置为未知并记 ``issues``，整条记录是否隔离
按字段重要性定：必填项、强标识非法、起止日期颠倒才隔离（SPEC-M7-CLEAN §2、设计稿 02 §2.1）。
"""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import unquote

RULE_VERSION = "b-etl-1"
WORK_TYPES = frozenset({"paper", "patent", "project", "award"})
PLACEHOLDER = None


def display_text(value):
    """显示值只规范空白，保留大小写、重音和汉字。非字符串返回 None。"""
    if not isinstance(value, str):
        return None
    return " ".join(value.split())


def text_key(value):
    """比较键：NFKC、去首尾空白、连续空白折成一个、casefold。不做繁简/拼音等价。"""
    if not isinstance(value, str):
        return None
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


_DOI_PREFIX = re.compile(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", re.IGNORECASE)
_DOI = re.compile(r"10\.\d{4,9}/\S+")


def normalize_doi(value):
    """返回 (规范 DOI 或 None, 状态)。状态 absent / ok / invalid。

    非空但非法的强标识必须由调用方隔离，不能置 null 后继续合并。
    格式合法不代表已注册。尾部标点保持原样。
    """
    if value is None:
        return None, "absent"
    if not isinstance(value, str):
        return None, "invalid"
    stripped = value.strip()
    if not stripped:
        return None, "absent"
    rest = _DOI_PREFIX.sub("", stripped, count=1)
    decoded = unquote(rest).lower()
    for candidate in (rest, decoded):
        if any(c.isspace() for c in candidate) or "?" in candidate or "#" in candidate:
            return None, "invalid"
    return (decoded, "ok") if _DOI.fullmatch(decoded) else (None, "invalid")


_PATENT = re.compile(r"([A-Z]{2})(\d{4,15})([A-Z]\d?)?")


def normalize_patent_number(value):
    """局别 + 数字 + kind code。空白可删、字母大写。A1/B1 是不同文献阶段，key 含 kind。"""
    if value is None:
        return None, "absent"
    if not isinstance(value, str) or not value.strip():
        return None, "absent" if value in (None, "") or (isinstance(value, str) and not value.strip()) else "invalid"
    match = _PATENT.fullmatch("".join(value.split()).upper())
    if not match:
        return None, "invalid"
    office, number, kind = match.group(1), match.group(2), match.group(3) or ""
    return {"office": office, "number": number, "kind": kind, "key": f"{office}|{number}|{kind}"}, "ok"


def check_year(value):
    """None 表示未知；布尔不当整数；范围 1000–9999。"""
    return value is None or (type(value) is int and 1000 <= value <= 9999)


def check_citation(value):
    """非负整数或 None；缺失不补 0。"""
    return value is None or (type(value) is int and value >= 0)


_DATE_FORMATS = {
    "iso": re.compile(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?"),
    "slash": re.compile(r"(\d{4})(?:/(\d{2})(?:/(\d{2}))?)?"),
}


def parse_date(value, date_format="iso"):
    """按来源声明的格式严格解析。返回 (规范文本, 精度, 状态)。

    精度 year/month/day；状态 ok / missing / invalid。校验闰年和月日。
    未来日期不判错（可以是计划项目）。
    """
    if value is None or value == "":
        return None, None, "missing"
    pattern = _DATE_FORMATS.get(date_format)
    if pattern is None or not isinstance(value, str):
        return None, None, "invalid"
    match = pattern.fullmatch(value.strip())
    if not match:
        return None, None, "invalid"
    year, month, day = (int(g) if g else None for g in match.groups())
    try:
        date(year, month or 1, day or 1)
    except ValueError:
        return None, None, "invalid"
    if day:
        return f"{year:04d}-{month:02d}-{day:02d}", "day", "ok"
    if month:
        return f"{year:04d}-{month:02d}", "month", "ok"
    return f"{year:04d}", "year", "ok"


def normalize_orcid(value):
    """ISO 7064 11,2 校验位。通过格式不等于身份已认证。返回 (规范 URL 或 None, 状态)。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, "absent"
    if not isinstance(value, str):
        return None, "invalid"
    digits = re.sub(r"^https?://orcid\.org/", "", value.strip(), flags=re.IGNORECASE).replace("-", "").upper()
    if not re.fullmatch(r"\d{15}[\dX]", digits):
        return None, "invalid"
    total = 0
    for char in digits[:-1]:
        total = (total + int(char)) * 2
    check = (12 - total % 11) % 11
    if digits[-1] != ("X" if check == 10 else str(check)):
        return None, "invalid"
    return "https://orcid.org/" + "-".join(digits[i:i + 4] for i in range(0, 16, 4)), "ok"


def normalize_ror(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, "absent"
    if not isinstance(value, str):
        return None, "invalid"
    code = re.sub(r"^https?://ror\.org/", "", value.strip(), flags=re.IGNORECASE).lower()
    if re.fullmatch(r"0[0-9a-hj-km-np-tv-z]{6}[0-9]{2}", code):
        return "https://ror.org/" + code, "ok"
    return None, "invalid"


def normalize_amount(amount, currency):
    """保留原精度和币种，不跨币种相加。有金额无币种视为非法。返回 ((文本, 币种)|None, 状态)。"""
    if amount is None or amount == "":
        return None, "absent"
    if isinstance(amount, bool) or not isinstance(amount, (str, int, float)):
        return None, "invalid"
    cur = display_text(currency)
    if not cur:
        return None, "invalid"
    try:
        value = Decimal(str(amount).strip())
    except InvalidOperation:
        return None, "invalid"
    if not value.is_finite() or value < 0:
        return None, "invalid"
    return (str(amount).strip(), cur.upper()), "ok"


def required_issues(record, require_basis=False):
    """必要字段检查：类型、来源、来源键、标题（以及获取时间/依据）。返回原因代码列表。"""
    reasons = []
    if record.get("type") not in WORK_TYPES:
        reasons.append("UNKNOWN_TYPE")
    if not display_text(record.get("source")):
        reasons.append("MISSING_SOURCE")
    if _source_record_id(record) is None:
        reasons.append("MISSING_SOURCE_KEY")
    if not display_text(record.get("title")):
        reasons.append("EMPTY_TITLE")
    if require_basis and not (record.get("acquired_at") and record.get("basis")):
        reasons.append("MISSING_BASIS")
    return reasons


def _source_record_id(record):
    value = record.get("source_record_id")
    if type(value) is int:
        value = str(value)
    value = display_text(value)
    return value or None


@dataclass
class Cleaned:
    disposition: str
    reasons: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    fields: dict = field(default_factory=dict)
    strong_ids: dict = field(default_factory=dict)
    rule_version: str = RULE_VERSION


def _clean_authors(raw_authors, issues):
    """None=未知；[]=确认无关联。不凭姓名造唯一 ID，缺关系不补人。"""
    if raw_authors is None:
        return None
    if not isinstance(raw_authors, list):
        issues.append("AUTHORS_INVALID")
        return None
    authors = []
    for position, item in enumerate(raw_authors, 1):
        if not isinstance(item, dict) or not display_text(item.get("name")):
            issues.append(f"AUTHOR_{position}_NO_NAME")
            continue
        orcid, state = normalize_orcid(item.get("orcid"))
        if state == "invalid":
            issues.append(f"AUTHOR_{position}_ORCID_INVALID")
        source_id = item.get("id")
        source_id = str(source_id) if type(source_id) is int else display_text(source_id)
        institutions = []
        raw_institutions = item.get("institutions")
        for entry in raw_institutions if isinstance(raw_institutions, list) else []:
            if not isinstance(entry, dict) or not display_text(entry.get("name")):
                continue
            ror, ror_state = normalize_ror(entry.get("ror"))
            if ror_state == "invalid":
                issues.append(f"AUTHOR_{position}_ROR_INVALID")
            institutions.append({
                "name": display_text(entry["name"]), "name_key": text_key(entry["name"]), "ror": ror,
                "source_institution_id": display_text(entry.get("id")) or None,
            })
        authors.append({
            "position": position, "name": display_text(item["name"]), "name_key": text_key(item["name"]),
            "orcid": orcid, "source_author_id": source_id or None, "institutions": institutions,
            "institutions_known": isinstance(raw_institutions, list),
        })
    return authors


def clean_record(raw, *, domain_map=None, date_format="iso", require_basis=True):
    """清洗一条来源观测。raw 含 type/source/source_record_id/title/acquired_at/basis 及类型字段。"""
    reasons = required_issues(raw, require_basis=require_basis)
    issues, fields, strong = [], {}, {}
    rtype = raw.get("type")
    source = display_text(raw.get("source")) or ""
    source_id = _source_record_id(raw)

    fields["title"] = display_text(raw.get("title")) or None
    fields["title_key"] = text_key(raw.get("title")) or None
    fields["venue"] = display_text(raw.get("venue")) or None
    fields["abstract"] = display_text(raw.get("abstract")) or None

    year = raw.get("year")
    if not check_year(year):
        issues.append("INVALID_YEAR")
        year = None
    date_value, precision, state = parse_date(raw.get("publication_date"), date_format)
    if state == "invalid":
        issues.append("INVALID_DATE")
    if year is None and date_value:
        year = int(date_value[:4])
    fields.update(year=year, publication_date=date_value, date_precision=precision)

    citation = raw.get("citation_count")
    if not check_citation(citation):
        issues.append("INVALID_CITATION")
        citation = None
    fields["citation_count"] = citation

    if rtype == "paper":
        doi, doi_state = normalize_doi(raw.get("doi"))
        if doi_state == "invalid":
            reasons.append("INVALID_DOI")
        fields["doi"] = doi
        if doi:
            strong["doi"] = doi
    elif rtype == "patent":
        patent, patent_state = normalize_patent_number(raw.get("publication_number"))
        if patent_state == "invalid":
            reasons.append("INVALID_PATENT_NO")
        fields["patent"] = patent
        fields["application_number"] = display_text(raw.get("application_number")) or None
        if patent:
            strong["patent"] = patent["key"]
    elif rtype == "project":
        funder = display_text(raw.get("funder")) or None
        award_id = display_text(raw.get("funder_award_id")) or None
        start, _, start_state = parse_date(raw.get("start_date"), date_format)
        end, _, end_state = parse_date(raw.get("end_date"), date_format)
        if "invalid" in (start_state, end_state):
            issues.append("INVALID_DATE")
        if start and end and start > end:
            reasons.append("DATE_RANGE")
        amount, amount_state = normalize_amount(raw.get("amount"), raw.get("currency"))
        if amount_state == "invalid":
            issues.append("INVALID_AMOUNT")
        fields.update(funder=funder, funder_award_id=award_id, start_date=start, end_date=end,
                      amount=amount[0] if amount else None, currency=amount[1] if amount else None)
        if award_id:
            strong[f"project:{text_key(funder) or source}"] = text_key(award_id)
    elif rtype == "award":
        parts = {k: display_text(raw.get(k)) or None for k in ("notice_id", "category", "award_no")}
        award_year = raw.get("award_year")
        if not check_year(award_year):
            issues.append("INVALID_YEAR")
            award_year = None
        fields.update(parts, award_year=award_year)
        if all(parts.values()) and award_year is not None:
            strong["award"] = "|".join([text_key(parts["notice_id"]), str(award_year),
                                          text_key(parts["category"]), text_key(parts["award_no"])])

    fields["authors"] = _clean_authors(raw.get("authors"), issues)

    system, code = display_text(raw.get("domain_system")), display_text(raw.get("domain_code"))
    if system or code:
        mapped = (domain_map or {}).get(f"{system}:{code}")
        if mapped is None:
            issues.append("UNMAPPED_DOMAIN")
        fields["domain"] = {"system": system, "code": code, "public": mapped or "unknown"}
    else:
        fields["domain"] = None

    if source and source_id:
        strong[f"src:{source}"] = source_id
    return Cleaned("quarantine" if reasons else "valid", reasons, issues, fields, strong)
