"""Application settings loaded from EULE_* environment variables."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> repository root
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ENV_FILE = REPO_ROOT / ".env"

_NEO4J_URI_SCHEMES = frozenset({"bolt", "bolt+s", "bolt+ssc", "neo4j", "neo4j+s", "neo4j+ssc"})


class Settings(BaseSettings):
    """Runtime configuration.

    Values come from EULE_-prefixed environment variables first and then the
    repository-root .env file. The file path is independent of the working
    directory so running from backend/ or the repository root behaves the same.
    """

    model_config = SettingsConfigDict(
        env_prefix="EULE_",
        env_file=DEFAULT_ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    neo4j_uri: str = Field(default="bolt://localhost:7687")
    neo4j_user: str = Field(default="neo4j")
    neo4j_password: SecretStr
    blob_dir: Path = Field(default=REPO_ROOT / "var" / "blobs")

    @field_validator("blob_dir", mode="before")
    @classmethod
    def _validate_blob_dir(cls, value: object) -> Path:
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
