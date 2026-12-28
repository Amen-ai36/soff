"""部署配置加载与启动校验（SPEC-M7-DEPLOY-ADAPT §2、§3；对应 etl-release-contract §1）。

配置模板不自动加载：部署时由运行环境注入，必填项缺失或跨组冲突时拒绝启动。
"""
import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .sources import SourceError

APP_ENVS = frozenset({"development", "test", "production"})
GROUPS = frozenset({"a", "b"})
LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})
REQUIRED = ("APP_ENV", "APP_GROUP", "ETL_DB_PATH", "ETL_DATASET_VERSION", "ETL_MANIFEST_SHA256")
OBS_KEYS = ("OBS_ENDPOINT", "OBS_BUCKET", "OBS_PREFIX")
_SHA = re.compile(r"[0-9a-f]{64}")
_DATASET = re.compile(r"[\w.-]{1,80}")


class ConfigError(Exception):
    """启动配置无效：拒绝启动，不回退到另一组或模拟服务。"""


@dataclass(frozen=True)
class Config:
    app_env: str
    app_group: str
    log_level: str
    etl_db_path: str
    dataset_version: str
    manifest_sha256: str
    obs_endpoint: str | None = None
    obs_bucket: str | None = None
    obs_prefix: str | None = None
    obs_access_key_id: str | None = field(default=None, repr=False)
    obs_secret_access_key: str | None = field(default=None, repr=False)
    obs_security_token: str | None = field(default=None, repr=False)
    openalex_api_key: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        missing = [key for key in REQUIRED if not (env.get(key) or "").strip()]
        if missing:
            raise ConfigError("缺少必填环境变量: " + ", ".join(missing))
        app_env = env["APP_ENV"].strip()
        if app_env not in APP_ENVS:
            raise ConfigError("APP_ENV 必须为 development/test/production")
        group = env["APP_GROUP"].strip()
        if group not in GROUPS:
            raise ConfigError("APP_GROUP 必须为 a 或 b")
        log_level = (env.get("LOG_LEVEL") or "INFO").strip().upper()
        if log_level not in LOG_LEVELS:
            raise ConfigError("LOG_LEVEL 无效")
        db_path = env["ETL_DB_PATH"].strip()
        normalized = db_path.replace("\\", "/")
        other = "b" if group == "a" else "a"
        if re.search(rf"(^|/)var/{other}(/|$)", normalized):
            raise ConfigError("ETL_DB_PATH 指向另一组的目录，禁止跨组回退")
        dataset = env["ETL_DATASET_VERSION"].strip()
        if not _DATASET.fullmatch(dataset):
            raise ConfigError("ETL_DATASET_VERSION 无效")
        sha = env["ETL_MANIFEST_SHA256"].strip().lower()
        if not _SHA.fullmatch(sha):
            raise ConfigError("ETL_MANIFEST_SHA256 必须为 64 位十六进制")

        obs = {key: (env.get(key) or "").strip() for key in OBS_KEYS}
        if any(obs.values()):
            if not all(obs.values()):
                raise ConfigError("OBS_ENDPOINT、OBS_BUCKET、OBS_PREFIX 启用时三项均必填")
            parsed = urlsplit(obs["OBS_ENDPOINT"])
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                raise ConfigError("OBS_ENDPOINT 必须为不含凭据的 HTTPS 地址")
            prefix = obs["OBS_PREFIX"]
            if not prefix.endswith("/") or ".." in prefix.split("/") or prefix.startswith("/"):
                raise ConfigError("OBS_PREFIX 必须为不以斜杠开头、不含 .. 且以 / 结尾的前缀")
            other_prefix = f"dev/{other}/"
            if prefix.startswith(other_prefix):
                raise ConfigError("OBS_PREFIX 指向另一组前缀，禁止跨组访问")
        else:
            obs = {key: None for key in OBS_KEYS}

        access_key = (env.get("OBS_ACCESS_KEY_ID") or "").strip() or None
        secret_key = (env.get("OBS_SECRET_ACCESS_KEY") or "").strip() or None
        if bool(access_key) != bool(secret_key):
            raise ConfigError("OBS_ACCESS_KEY_ID 与 OBS_SECRET_ACCESS_KEY 必须同时提供")
        token = (env.get("OBS_SECURITY_TOKEN") or "").strip() or None

        return cls(app_env=app_env, app_group=group, log_level=log_level, etl_db_path=db_path,
                   dataset_version=dataset, manifest_sha256=sha, obs_endpoint=obs["OBS_ENDPOINT"],
                   obs_bucket=obs["OBS_BUCKET"], obs_prefix=obs["OBS_PREFIX"],
                   obs_access_key_id=access_key, obs_secret_access_key=secret_key, obs_security_token=token,
                   openalex_api_key=(env.get("OPENALEX_API_KEY") or "").strip() or None)

    def verify_manifest(self, manifest_path, manifest):
        """启动导入前核对清单原始字节摘要与登记的版本；不符抛出 SourceError 拒绝导入。

        转换清单以 `converted_from_manifest_sha256` 对应原清单登记值，同时仍核对逐文件摘要。
        """
        actual = ""
        try:
            raw = Path(manifest_path).read_bytes()
            actual = hashlib.sha256(raw).hexdigest()
        except OSError as exc:
            if not getattr(manifest, "converted_from_manifest_sha256", ""):
                raise SourceError("SOURCE_READ_ERROR", "无法读取清单文件") from exc
        original_digest = getattr(manifest, "converted_from_manifest_sha256", "") or actual
        if original_digest != self.manifest_sha256:
            raise SourceError("SOURCE_CONTRACT_MISMATCH", "清单原始字节摘要与 ETL_MANIFEST_SHA256 不一致")
        declared = getattr(manifest, "dataset_version", "")
        if declared and declared != self.dataset_version:
            raise SourceError("SOURCE_CONTRACT_MISMATCH", "清单数据集版本与 ETL_DATASET_VERSION 不一致")
