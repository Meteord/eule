"""Application settings loaded from EULE_* environment variables."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.search.graph_models import parse_edge_weight_overrides
from app.search.registry import parse_embedding_spaces, spaces_to_config
from app.search.walk import DEFAULT_DECAY, DEFAULT_MAX_HOPS, DEFAULT_NODE_BUDGET

# backend/app/core/config.py -> repository root
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ENV_FILE = REPO_ROOT / ".env"

DEFAULT_JOB_MAX_ATTEMPTS = 3
DEFAULT_JOB_RETRY_BASE_DELAY_SECONDS = 5.0
DEFAULT_JOB_RETRY_MAX_DELAY_SECONDS = 300.0
DEFAULT_JOB_ORPHAN_AGE_SECONDS = 300.0
DEFAULT_INGEST_MAX_PDF_BYTES = 50 * 1024 * 1024
DEFAULT_INGEST_DOWNLOAD_TIMEOUT_SECONDS = 30.0
DEFAULT_INGEST_MAX_METADATA_BYTES = 5 * 1024 * 1024
DEFAULT_WEB_PAGE_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_INGEST_MIN_TEXT_TOKENS = 500
DEFAULT_INGEST_MIN_PDF_TEXT_TOKENS = 100
DEFAULT_GROBID_URL = "http://localhost:8070"
DEFAULT_GROBID_TIMEOUT_SECONDS = 60.0
DEFAULT_GROBID_MAX_RESPONSE_BYTES = 20 * 1024 * 1024
DEFAULT_MISTRAL_API_URL = "https://api.mistral.ai"
DEFAULT_MISTRAL_OCR_TIMEOUT_SECONDS = 60.0
DEFAULT_MISTRAL_OCR_MAX_RESPONSE_BYTES = 20 * 1024 * 1024
DEFAULT_MISTRAL_OCR_MAX_RETRIES = 3
DEFAULT_MISTRAL_OCR_RETRY_BASE_DELAY_SECONDS = 1.0
DEFAULT_MISTRAL_OCR_MAX_RETRY_DELAY_SECONDS = 30.0
DEFAULT_MISTRAL_OCR_MAX_PAGES = 100
DEFAULT_OCR_RENDER_DPI = 150
DEFAULT_FIGURE_CROP_DPI = 150
DEFAULT_CHUNK_TARGET_TOKENS = 500
DEFAULT_CHUNK_OVERLAP_TOKENS = 75
DEFAULT_EMBEDDING_TIMEOUT_SECONDS = 60.0
DEFAULT_EMBEDDING_MAX_RESPONSE_BYTES = 20 * 1024 * 1024
DEFAULT_EMBEDDING_MAX_RETRIES = 3
DEFAULT_EMBEDDING_RETRY_BASE_DELAY_SECONDS = 1.0
DEFAULT_EMBEDDING_MAX_RETRY_DELAY_SECONDS = 30.0
DEFAULT_EMBEDDING_BATCH_SIZE = 64
DEFAULT_LLM_TIMEOUT_SECONDS = 60.0
DEFAULT_LLM_MAX_OUTPUT_TOKENS = 1024
DEFAULT_LLM_MAX_RETRIES = 2
DEFAULT_RETRIEVAL_TOP_K = 10
DEFAULT_RETRIEVAL_RRF_K = 60
DEFAULT_RETRIEVAL_OVERFETCH_FACTOR = 4
DEFAULT_GRAPH_WALK_MAX_HOPS = DEFAULT_MAX_HOPS
DEFAULT_GRAPH_WALK_MAX_NODES = DEFAULT_NODE_BUDGET
DEFAULT_GRAPH_WALK_DECAY = DEFAULT_DECAY

_NEO4J_URI_SCHEMES = frozenset({"bolt", "bolt+s", "bolt+ssc", "neo4j", "neo4j+s", "neo4j+ssc"})
_S3_ENDPOINT_SCHEMES = frozenset({"http", "https"})
_HTTP_URL_SCHEMES = frozenset({"http", "https"})
_BUCKET_PATTERN = re.compile(r"\A[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]\Z")


def _settings_config() -> SettingsConfigDict:
    return SettingsConfigDict(
        env_prefix="EULE_",
        env_file=DEFAULT_ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


def _validate_http_base_url(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("must be an http:// or https:// URL with a host")
    raw = value.strip()
    if not raw or any(character.isspace() or ord(character) < 32 for character in raw):
        raise ValueError("must not be empty or contain whitespace")
    parsed = urlparse(raw)
    if (
        parsed.scheme not in _HTTP_URL_SCHEMES
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("must be an http:// or https:// URL with a host and no query")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("must have a valid port") from exc
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("must have a valid port")
    return raw.rstrip("/")


def _validate_optional_secret(value: object) -> SecretStr | None:
    if value is None:
        return None
    if isinstance(value, SecretStr):
        secret = value.get_secret_value()
    elif isinstance(value, str):
        secret = value
    else:
        raise ValueError("must be a string")
    if not secret.strip():
        return None
    return value if isinstance(value, SecretStr) else SecretStr(secret)


def _resolve_local_path(value: object) -> Path:
    if isinstance(value, Path):
        raw = str(value)
    elif isinstance(value, str):
        raw = value
    else:
        raise ValueError("must be a filesystem path")
    raw = raw.strip()
    if not raw:
        raise ValueError("must not be empty")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path.resolve()


class _QueuePathSettings(BaseSettings):
    """Minimal settings view for processes that only need the queue path.

    Keeps worker module import independent of unrelated required settings such
    as the Neo4j password while still honouring environment and root `.env`.
    """

    model_config = _settings_config()

    queue_db_path: Path = _resolve_local_path("./var/queue.db")

    @field_validator("queue_db_path", mode="before")
    @classmethod
    def _validate_queue_db_path(cls, value: object) -> Path:
        return _resolve_local_path(value)


def resolve_queue_db_path() -> Path:
    """Resolve the configured queue database path without loading full settings."""

    return _QueuePathSettings().queue_db_path


class Settings(BaseSettings):
    """Runtime configuration.

    Values come from EULE_-prefixed environment variables first and then the
    repository-root .env file. The file path is independent of the working
    directory so running from backend/ or the repository root behaves the same.
    """

    model_config = _settings_config()

    neo4j_uri: str = Field(default="bolt://localhost:7687")
    neo4j_user: str = Field(default="neo4j")
    neo4j_password: SecretStr
    blob_backend: Literal["filesystem", "s3"] = Field(default="filesystem")
    blob_dir: Path = Field(default=REPO_ROOT / "var" / "blobs")
    blob_s3_endpoint_url: str | None = Field(default=None)
    blob_s3_bucket: str | None = Field(default=None)
    blob_s3_region: str = Field(default="us-east-1")
    blob_s3_access_key: SecretStr | None = Field(default=None)
    blob_s3_secret_key: SecretStr | None = Field(default=None)
    queue_db_path: Path = Field(default=REPO_ROOT / "var" / "queue.db")

    job_max_attempts: int = Field(default=DEFAULT_JOB_MAX_ATTEMPTS, ge=1)
    job_retry_base_delay_seconds: float = Field(default=DEFAULT_JOB_RETRY_BASE_DELAY_SECONDS, ge=0)
    job_retry_max_delay_seconds: float = Field(default=DEFAULT_JOB_RETRY_MAX_DELAY_SECONDS, ge=0)
    job_orphan_age_seconds: float = Field(default=DEFAULT_JOB_ORPHAN_AGE_SECONDS, ge=0)

    ingest_max_pdf_bytes: int = Field(default=DEFAULT_INGEST_MAX_PDF_BYTES, ge=1)
    ingest_download_timeout_seconds: float = Field(
        default=DEFAULT_INGEST_DOWNLOAD_TIMEOUT_SECONDS, gt=0
    )
    ingest_max_metadata_bytes: int = Field(default=DEFAULT_INGEST_MAX_METADATA_BYTES, ge=1)
    web_page_max_bytes: int = Field(default=DEFAULT_WEB_PAGE_MAX_BYTES, ge=1)
    ingest_min_text_tokens: int = Field(default=DEFAULT_INGEST_MIN_TEXT_TOKENS, ge=1)
    ingest_min_pdf_text_tokens: int = Field(default=DEFAULT_INGEST_MIN_PDF_TEXT_TOKENS, ge=1)

    grobid_url: str = Field(default=DEFAULT_GROBID_URL)
    grobid_timeout_seconds: float = Field(default=DEFAULT_GROBID_TIMEOUT_SECONDS, gt=0)
    grobid_max_response_bytes: int = Field(default=DEFAULT_GROBID_MAX_RESPONSE_BYTES, ge=1)

    mistral_api_key: SecretStr | None = Field(default=None)
    mistral_ocr_model: str | None = Field(default=None)
    mistral_api_url: str = Field(default=DEFAULT_MISTRAL_API_URL)
    mistral_ocr_timeout_seconds: float = Field(default=DEFAULT_MISTRAL_OCR_TIMEOUT_SECONDS, gt=0)
    mistral_ocr_max_response_bytes: int = Field(
        default=DEFAULT_MISTRAL_OCR_MAX_RESPONSE_BYTES, ge=1
    )
    mistral_ocr_max_retries: int = Field(default=DEFAULT_MISTRAL_OCR_MAX_RETRIES, ge=0)
    mistral_ocr_retry_base_delay_seconds: float = Field(
        default=DEFAULT_MISTRAL_OCR_RETRY_BASE_DELAY_SECONDS, ge=0
    )
    mistral_ocr_max_retry_delay_seconds: float = Field(
        default=DEFAULT_MISTRAL_OCR_MAX_RETRY_DELAY_SECONDS, ge=0
    )
    mistral_ocr_max_pages: int = Field(default=DEFAULT_MISTRAL_OCR_MAX_PAGES, ge=1)
    ocr_render_dpi: int = Field(default=DEFAULT_OCR_RENDER_DPI, ge=1)
    figure_crop_dpi: int = Field(default=DEFAULT_FIGURE_CROP_DPI, ge=1)
    chunk_target_tokens: int = Field(default=DEFAULT_CHUNK_TARGET_TOKENS, ge=1)
    chunk_overlap_tokens: int = Field(default=DEFAULT_CHUNK_OVERLAP_TOKENS, ge=0)

    embedding_spaces: Any = Field(default_factory=dict)
    embedding_api_url: str | None = Field(default=None)
    embedding_api_key: SecretStr | None = Field(default=None)
    embedding_timeout_seconds: float = Field(default=DEFAULT_EMBEDDING_TIMEOUT_SECONDS, gt=0)
    embedding_max_response_bytes: int = Field(default=DEFAULT_EMBEDDING_MAX_RESPONSE_BYTES, ge=1)
    embedding_max_retries: int = Field(default=DEFAULT_EMBEDDING_MAX_RETRIES, ge=0)
    embedding_retry_base_delay_seconds: float = Field(
        default=DEFAULT_EMBEDDING_RETRY_BASE_DELAY_SECONDS, ge=0
    )
    embedding_max_retry_delay_seconds: float = Field(
        default=DEFAULT_EMBEDDING_MAX_RETRY_DELAY_SECONDS, ge=0
    )
    embedding_batch_size: int = Field(default=DEFAULT_EMBEDDING_BATCH_SIZE, ge=1)

    llm_base_url: str | None = Field(default=None)
    llm_api_key: SecretStr | None = Field(default=None)
    llm_model: str | None = Field(default=None)
    llm_timeout_seconds: float = Field(
        default=DEFAULT_LLM_TIMEOUT_SECONDS, gt=0, allow_inf_nan=False
    )
    llm_max_output_tokens: int = Field(default=DEFAULT_LLM_MAX_OUTPUT_TOKENS, ge=1)
    llm_max_retries: int = Field(default=DEFAULT_LLM_MAX_RETRIES, ge=0, le=10)
    llm_supports_tools: bool | None = Field(default=None)
    llm_supports_structured_output: bool | None = Field(default=None)
    retrieval_top_k: int = Field(default=DEFAULT_RETRIEVAL_TOP_K, ge=1, le=100)
    retrieval_rrf_k: int = Field(default=DEFAULT_RETRIEVAL_RRF_K, ge=1)
    retrieval_overfetch_factor: int = Field(default=DEFAULT_RETRIEVAL_OVERFETCH_FACTOR, ge=1, le=20)

    graph_walk_max_hops: int = Field(default=DEFAULT_GRAPH_WALK_MAX_HOPS, ge=1, le=10)
    graph_walk_max_nodes: int = Field(default=DEFAULT_GRAPH_WALK_MAX_NODES, ge=1, le=500)
    graph_walk_decay: float = Field(default=DEFAULT_GRAPH_WALK_DECAY, gt=0, le=1)
    graph_walk_edge_weights: Any = Field(default_factory=dict)

    @field_validator("graph_walk_edge_weights", mode="before")
    @classmethod
    def _validate_graph_walk_edge_weights(cls, value: object) -> dict[str, float]:
        return parse_edge_weight_overrides(value)

    @field_validator("blob_backend", mode="before")
    @classmethod
    def _validate_blob_backend(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("must be either 'filesystem' or 's3'")
        normalized = value.strip().lower()
        if normalized not in {"filesystem", "s3"}:
            raise ValueError("must be either 'filesystem' or 's3'")
        return normalized

    @field_validator("blob_dir", "queue_db_path", mode="before")
    @classmethod
    def _validate_local_path(cls, value: object) -> Path:
        return _resolve_local_path(value)

    @field_validator("grobid_url", mode="before")
    @classmethod
    def _validate_grobid_url(cls, value: object) -> str:
        return _validate_http_base_url(value)

    @field_validator("mistral_api_url", mode="before")
    @classmethod
    def _validate_mistral_api_url(cls, value: object) -> str:
        return _validate_http_base_url(value)

    @field_validator("mistral_api_key", mode="before")
    @classmethod
    def _validate_mistral_api_key(cls, value: object) -> SecretStr | None:
        return _validate_optional_secret(value)

    @field_validator("mistral_ocr_model", mode="before")
    @classmethod
    def _validate_mistral_ocr_model(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("must be a string")
        cleaned = value.strip()
        return cleaned or None

    @field_validator("embedding_spaces", mode="before")
    @classmethod
    def _validate_embedding_spaces(cls, value: object) -> dict[str, dict[str, object]]:
        return spaces_to_config(parse_embedding_spaces(value))

    @field_validator("embedding_api_url", "llm_base_url", mode="before")
    @classmethod
    def _validate_optional_api_url(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("must be an http:// or https:// URL with a host")
        if not value.strip():
            return None
        return _validate_http_base_url(value)

    @field_validator("embedding_api_key", "llm_api_key", mode="before")
    @classmethod
    def _validate_optional_api_key(cls, value: object) -> SecretStr | None:
        return _validate_optional_secret(value)

    @field_validator("llm_model", mode="before")
    @classmethod
    def _validate_llm_model(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("must be a string")
        cleaned = value.strip()
        return cleaned or None

    @field_validator("llm_supports_tools", "llm_supports_structured_output", mode="before")
    @classmethod
    def _validate_optional_bool(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("blob_s3_endpoint_url", mode="before")
    @classmethod
    def _validate_blob_s3_endpoint_url(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("must be an http:// or https:// URL with a host")
        raw = value.strip()
        if not raw:
            return None
        parsed = urlparse(raw)
        if (
            parsed.scheme not in _S3_ENDPOINT_SCHEMES
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("must be an http:// or https:// URL with a host and no path")
        return raw.rstrip("/")

    @field_validator("blob_s3_bucket", mode="before")
    @classmethod
    def _validate_blob_s3_bucket(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError(
                "must be a valid S3 bucket name (3-63 lowercase letters, digits, dots or hyphens)"
            )
        raw = value.strip()
        if not raw:
            return None
        if _BUCKET_PATTERN.fullmatch(raw) is None or ".." in raw:
            raise ValueError(
                "must be a valid S3 bucket name (3-63 lowercase letters, digits, dots or hyphens)"
            )
        return raw

    @field_validator("blob_s3_region")
    @classmethod
    def _validate_blob_s3_region(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be empty")
        return value

    @field_validator("blob_s3_access_key", "blob_s3_secret_key", mode="before")
    @classmethod
    def _validate_blob_s3_credential(cls, value: object) -> SecretStr | None:
        return _validate_optional_secret(value)

    @model_validator(mode="after")
    def _validate_chunk_settings(self) -> "Settings":
        if self.chunk_overlap_tokens >= self.chunk_target_tokens:
            raise ValueError("chunk_overlap_tokens must be less than chunk_target_tokens")
        return self

    @model_validator(mode="after")
    def _validate_blob_backend_settings(self) -> "Settings":
        if self.blob_backend != "s3":
            return self
        missing: list[str] = []
        if self.blob_s3_endpoint_url is None:
            missing.append("EULE_BLOB_S3_ENDPOINT_URL")
        if self.blob_s3_bucket is None:
            missing.append("EULE_BLOB_S3_BUCKET")
        if self.blob_s3_access_key is None:
            missing.append("EULE_BLOB_S3_ACCESS_KEY")
        if self.blob_s3_secret_key is None:
            missing.append("EULE_BLOB_S3_SECRET_KEY")
        if missing:
            raise ValueError(
                "S3 blob backend (EULE_BLOB_BACKEND=s3) requires: " + ", ".join(missing)
            )
        return self

    @field_validator("neo4j_uri")
    @classmethod
    def _validate_neo4j_uri(cls, value: str) -> str:
        value = value.strip()
        scheme, separator, remainder = value.partition("://")
        if not separator or scheme not in _NEO4J_URI_SCHEMES or not remainder:
            allowed = ", ".join(sorted(scheme + "://" for scheme in _NEO4J_URI_SCHEMES))
            raise ValueError(f"must be a Neo4j URI ({allowed}) with a host")
        return value

    @field_validator("neo4j_user")
    @classmethod
    def _validate_neo4j_user(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be empty")
        return value

    @field_validator("neo4j_password")
    @classmethod
    def _validate_neo4j_password(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("must not be empty")
        return value


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance."""

    return Settings()
