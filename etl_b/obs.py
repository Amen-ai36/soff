"""SPEC-M7-OBS：ETL 产物（原始文件、批次回执、数据库备份）上传 OBS（标准库 SigV4，离线命令）。

凭据只从运行环境注入（``OBS_ACCESS_KEY_ID`` / ``OBS_SECRET_ACCESS_KEY`` / 可选 ``OBS_SECURITY_TOKEN``），
不进入仓库、清单、进度文件、日志或异常消息。对象键一律以配置的 ``OBS_PREFIX`` 开头。
"""
import hashlib
import hmac
import http.client
import json
import re
import sqlite3
import ssl
import tempfile
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from .sources import load_manifest
from .store import dumps

RETRYABLE = frozenset({429, 500, 502, 503, 504})
MAX_RETRIES = 3
_KINDS = ("raw", "batches", "backups")
_PART = re.compile(r"[\w.-]{1,120}")
_SHA = re.compile(r"[0-9a-f]{64}")
_ETAG = re.compile(r"[0-9a-fA-F]{32}")
_REGION = re.compile(r"^obs\.([a-z0-9-]+)\.myhuaweicloud\.com$")


class ObsError(Exception):
    """OBS 操作错误。code 为稳定错误码；消息不含凭据。"""

    def __init__(self, code, message, status=None):
        super().__init__(message)
        self.code = code
        self.status = status


# ---------------- SigV4 ----------------
def _hmac(key, msg):
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def signing_key(secret_key, date_stamp, region, service="s3"):
    key = _hmac(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    key = _hmac(key, region)
    key = _hmac(key, service)
    return _hmac(key, "aws4_request")


def authorization(method, host, path, payload_hash, amz_date, access_key, secret_key,
                  region, session_token=None, service="s3"):
    """返回 AWS4-HMAC-SHA256 Authorization 头；path 为已编码的规范 URI。"""
    headers = {"host": host, "x-amz-content-sha256": payload_hash, "x-amz-date": amz_date}
    if session_token:
        headers["x-amz-security-token"] = session_token
    names = sorted(headers)
    signed_headers = ";".join(names)
    canonical_headers = "".join(f"{name}:{headers[name]}\n" for name in names)
    canonical_request = "\n".join([method, path, "", canonical_headers, signed_headers, payload_hash])
    date_stamp = amz_date[:8]
    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()])
    signature = hmac.new(signing_key(secret_key, date_stamp, region, service),
                         string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}")


# ---------------- 对象键 ----------------
def validate_key(prefix, key):
    if not isinstance(key, str) or not key or "\\" in key or any(ord(c) < 32 or ord(c) == 127 for c in key):
        raise ObsError("OBS_KEY_INVALID", "对象键包含非法字符")
    if not prefix or not prefix.endswith("/") or key.startswith("/") or not key.startswith(prefix):
        raise ObsError("OBS_KEY_INVALID", "对象键必须以配置的 OBS_PREFIX 开头")
    rest = key[len(prefix):]
    segments = rest.split("/")
    if not rest or rest.endswith("/") or any(seg in ("", ".", "..") for seg in segments):
        raise ObsError("OBS_KEY_INVALID", "对象键路径段非法")
    return key


def _part(name, value, pattern=_PART):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ObsError("OBS_KEY_INVALID", f"对象键片段 {name} 非法")
    return value


def raw_key(prefix, scope, version, source_id, sha256, ext):
    key = (f"{prefix}raw/{_part('scope', scope)}/v{int(version)}/{_part('source', source_id)}/"
           f"{_part('sha256', sha256, _SHA)}.{_part('ext', ext)}")
    return validate_key(prefix, key)


def batch_key(prefix, task_id, batch_no):
    key = f"{prefix}batches/{_part('task', task_id)}/batch-{int(batch_no):06d}.json"
    return validate_key(prefix, key)


def backup_key(prefix, group, stamp):
    key = f"{prefix}backups/{_part('group', group)}/{_part('stamp', stamp)}.sqlite3"
    return validate_key(prefix, key)


def utc_stamp(now=None):
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


# ---------------- 客户端 ----------------
class ObsClient:
    """OBS S3 兼容接口（HTTPS，path-style，SigV4）。"""

    def __init__(self, endpoint, bucket, prefix, access_key, secret_key, session_token=None, *,
                 region=None, timeout=30, retries=MAX_RETRIES, sleep=time.sleep, now=None):
        parsed = urllib.parse.urlsplit(endpoint)
        if parsed.scheme not in ("https", "http") or not parsed.hostname:
            raise ObsError("OBS_NOT_CONFIGURED", "OBS_ENDPOINT 无效")
        if parsed.username or parsed.password:
            raise ObsError("OBS_NOT_CONFIGURED", "OBS_ENDPOINT 不能包含凭据")
        if not prefix.endswith("/") or prefix.startswith("/") or ".." in prefix.split("/"):
            raise ObsError("OBS_KEY_INVALID", "OBS_PREFIX 无效")
        if not access_key or not secret_key:
            raise ObsError("OBS_CREDENTIALS_MISSING", "缺少 OBS 运行身份凭据")
        self.endpoint = endpoint.rstrip("/")
        self.scheme = parsed.scheme
        self.host = parsed.netloc
        self.hostname = parsed.hostname
        self.port = parsed.port
        self.bucket = bucket
        self.prefix = prefix
        self._access_key = access_key
        self._secret_key = secret_key
        self._session_token = session_token
        match = _REGION.match(self.hostname or "")
        self.region = region or (match.group(1) if match else "cn-north-4")
        self.timeout = timeout
        self.retries = retries
        self._sleep = sleep
        self._now = now or (lambda: datetime.now(timezone.utc))

    def __repr__(self):
        return f"ObsClient(host={self.host!r}, bucket={self.bucket!r}, prefix={self.prefix!r})"

    def _amz_date(self):
        return self._now().astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    def _path(self, key):
        return urllib.parse.quote(f"/{self.bucket}/{key}", safe="/-_.~")

    def _connection(self):
        if self.scheme == "https":
            return http.client.HTTPSConnection(self.hostname, self.port, timeout=self.timeout,
                                               context=ssl.create_default_context())
        return http.client.HTTPConnection(self.hostname, self.port, timeout=self.timeout)

    def _open(self, method, key, payload_hash, content_type=None, content_length=None):
        amz_date = self._amz_date()
        path = self._path(key)
        auth = authorization(method, self.host, path, payload_hash, amz_date, self._access_key,
                             self._secret_key, self.region, self._session_token)
        conn = self._connection()
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", self.host)
        conn.putheader("x-amz-content-sha256", payload_hash)
        conn.putheader("x-amz-date", amz_date)
        conn.putheader("Authorization", auth)
        if self._session_token:
            conn.putheader("x-amz-security-token", self._session_token)
        if content_type:
            conn.putheader("Content-Type", content_type)
        if content_length is not None:
            conn.putheader("Content-Length", str(content_length))
        conn.endheaders()
        return conn

    def _finish(self, conn, method, key):
        try:
            resp = conn.getresponse()
            status = resp.status
            headers = {k.lower(): v for k, v in resp.getheaders()}
            body = resp.read()
        finally:
            conn.close()
        if status in (401, 403):
            raise ObsError("OBS_ACCESS_DENIED", f"OBS 拒绝访问（HTTP {status}）", status)
        if not 200 <= status < 300:
            raise ObsError("OBS_HTTP_ERROR", f"OBS 请求失败（HTTP {status}）", status)
        return status, headers, body

    def _with_retry(self, fn):
        for attempt in range(self.retries + 1):
            try:
                return fn()
            except ObsError as exc:
                if exc.status in RETRYABLE and attempt < self.retries:
                    self._sleep(2 ** attempt)
                    continue
                raise
            except (OSError, http.client.HTTPException) as exc:
                if attempt < self.retries:
                    self._sleep(2 ** attempt)
                    continue
                raise ObsError("OBS_NETWORK_ERROR", "无法连接 OBS") from exc
        raise ObsError("OBS_NETWORK_ERROR", "无法连接 OBS")

    def put_object(self, key, data, content_type="application/octet-stream"):
        validate_key(self.prefix, key)
        payload = bytes(data)
        payload_hash = hashlib.sha256(payload).hexdigest()
        md5 = hashlib.md5(payload).hexdigest()

        def once():
            conn = self._open("PUT", key, payload_hash, content_type, len(payload))
            try:
                conn.send(payload)
                return self._finish(conn, "PUT", key)
            except BaseException:
                conn.close()
                raise

        _, headers, _ = self._with_retry(once)
        etag = (headers.get("etag") or "").strip('"')
        if etag and _ETAG.fullmatch(etag) and etag.lower() != md5:
            raise ObsError("OBS_VERIFY_FAILED", "上传后 ETag 与内容 MD5 不一致")
        return {"key": key, "bytes": len(payload), "sha256": payload_hash, "etag": etag or None}

    def put_file(self, key, path, content_type="application/octet-stream"):
        """流式上传文件：先分块计算 SHA-256/MD5，再分块发送，避免把大文件整体读入内存。"""
        validate_key(self.prefix, key)
        path = Path(path)
        sha, md5, size = hashlib.sha256(), hashlib.md5(), 0
        try:
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    sha.update(chunk)
                    md5.update(chunk)
                    size += len(chunk)
        except OSError as exc:
            raise ObsError("OBS_SOURCE_READ_ERROR", "无法读取待上传文件") from exc
        payload_hash = sha.hexdigest()

        def once():
            conn = self._open("PUT", key, payload_hash, content_type, size)
            try:
                with path.open("rb") as stream:
                    while chunk := stream.read(1024 * 1024):
                        conn.send(chunk)
                return self._finish(conn, "PUT", key)
            except BaseException:
                conn.close()
                raise

        _, headers, _ = self._with_retry(once)
        etag = (headers.get("etag") or "").strip('"')
        if etag and _ETAG.fullmatch(etag) and etag.lower() != md5.hexdigest():
            raise ObsError("OBS_VERIFY_FAILED", "上传后 ETag 与内容 MD5 不一致")
        return {"key": key, "bytes": size, "sha256": payload_hash, "etag": etag or None}

    def get_object(self, key):
        validate_key(self.prefix, key)
        empty = hashlib.sha256(b"").hexdigest()

        def once():
            return self._finish(self._open("GET", key, empty), "GET", key)

        _, _, body = self._with_retry(once)
        return body

    def delete_object(self, key):
        validate_key(self.prefix, key)
        empty = hashlib.sha256(b"").hexdigest()

        def once():
            return self._finish(self._open("DELETE", key, empty), "DELETE", key)

        self._with_retry(once)


def client_from_config(config):
    """由 Config 构造客户端；OBS 未配置或缺凭据时给出稳定错误码。"""
    if not (config.obs_endpoint and config.obs_bucket and config.obs_prefix):
        raise ObsError("OBS_NOT_CONFIGURED", "未配置 OBS_ENDPOINT/OBS_BUCKET/OBS_PREFIX")
    if not (config.obs_access_key_id and config.obs_secret_access_key):
        raise ObsError("OBS_CREDENTIALS_MISSING", "缺少 OBS 运行身份凭据（OBS_ACCESS_KEY_ID/OBS_SECRET_ACCESS_KEY）")
    return ObsClient(config.obs_endpoint, config.obs_bucket, config.obs_prefix,
                     config.obs_access_key_id, config.obs_secret_access_key, config.obs_security_token)


# ---------------- 产物上传 ----------------
def upload_source_files(client, manifest):
    """上传清单各来源的冻结原始文件（先按清单复核字节摘要）；返回上传结果列表。"""
    results = []
    for source in manifest.sources:
        try:
            data = source.path.read_bytes()
        except OSError as exc:
            raise ObsError("OBS_SOURCE_READ_ERROR", f"无法读取来源 {source.id} 文件") from exc
        actual = hashlib.sha256(data).hexdigest()
        if actual != source.sha256:
            raise ObsError("OBS_SOURCE_HASH_MISMATCH", f"来源 {source.id} 文件摘要与清单不一致")
        key = raw_key(client.prefix, manifest.scope, manifest.version, source.id, source.sha256, source.format)
        content_type = "application/x-ndjson" if source.format == "jsonl" else "text/csv; charset=utf-8"
        result = client.put_object(key, data, content_type=content_type)
        results.append({"key": result["key"], "bytes": result["bytes"], "sha256": result["sha256"]})
    return results


def upload_batch_receipts(client, conn, task_id):
    """上传任务的全部已提交批次回执（batch_receipt），一个批次一个 JSON 对象。"""
    results = []
    rows = conn.execute("SELECT batch_no, receipt FROM batch_receipt WHERE task_id=? ORDER BY batch_no",
                        (task_id,)).fetchall()
    for row in rows:
        stored = json.loads(row["receipt"])
        payload = {"task_id": task_id, "batch_no": row["batch_no"], "checkpoint": stored.get("checkpoint"),
                   "counts": stored.get("counts")}
        key = batch_key(client.prefix, task_id, row["batch_no"])
        result = client.put_object(key, dumps(payload).encode("utf-8"), content_type="application/json")
        results.append({"key": result["key"], "bytes": result["bytes"], "sha256": result["sha256"]})
    return results


def backup_database(conn, client, group, now=None):
    """用 SQLite 在线备份 API 生成一致性副本并上传；返回上传结果（含 key/bytes/sha256）。"""
    with tempfile.TemporaryDirectory(prefix="etl-b-obs-") as tmp:
        path = Path(tmp) / "backup.sqlite3"
        dest = sqlite3.connect(str(path))
        try:
            conn.backup(dest)
        finally:
            dest.close()
        key = backup_key(client.prefix, group, utc_stamp(now))
        result = client.put_file(key, path, content_type="application/octet-stream")
    return {"key": result["key"], "bytes": result["bytes"], "sha256": result["sha256"]}


def upload_task_artifacts(scheduler, task_id, client, *, raw=True, batches=True, backup=False, group=None,
                          now=None):
    """离线上传一个任务的产物：原始文件、批次回执，可选数据库备份。"""
    task = scheduler.get(task_id)                     # 任务不存在 → TaskError(404)
    out = {"task_id": task_id, "raw": [], "batches": [], "backup": None}
    if raw:
        manifest = load_manifest(task["manifest_path"])
        out["raw"] = upload_source_files(client, manifest)
    if batches:
        out["batches"] = upload_batch_receipts(client, scheduler.conn, task_id)
    if backup:
        out["backup"] = backup_database(scheduler.conn, client, group or scheduler.group, now=now)
    return out
