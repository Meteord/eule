import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import DEFAULT_ENV_FILE, REPO_ROOT, Settings


@pytest.fixture(autouse=True)
def _clear_eule_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.upper().startswith("EULE_"):
            monkeypatch.delenv(key, raising=False)


def test_default_env_file_points_at_repository_root() -> None:
    assert Path(__file__).resolve().parents[2] == REPO_ROOT
    assert DEFAULT_ENV_FILE == REPO_ROOT / ".env"
    assert Settings.model_config["env_file"] == DEFAULT_ENV_FILE


def test_loads_values_from_dotenv(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "EULE_NEO4J_PASSWORD=from-file\nEULE_NEO4J_USER=file-user\n",  # pragma: allowlist secret
        encoding="utf-8",
    )

    settings = Settings(_env_file=env_file)

    assert settings.neo4j_password.get_secret_value() == "from-file"
    assert settings.neo4j_user == "file-user"
    assert settings.neo4j_uri == "bolt://localhost:7687"


def test_environment_overrides_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "EULE_NEO4J_PASSWORD=from-file\n",  # pragma: allowlist secret
        encoding="utf-8",
    )
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "from-env")

    settings = Settings(_env_file=env_file)

    assert settings.neo4j_password.get_secret_value() == "from-env"


def test_missing_password_fails_with_clear_error() -> None:
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert "neo4j_password" in str(exc_info.value)


@pytest.mark.parametrize("password", ["", "   "])
def test_blank_password_is_rejected(password: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", password)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert "must not be empty" in str(exc_info.value)


@pytest.mark.parametrize(
    "uri",
    ["bolt://localhost:7687", "bolt+s://neo4j.example:7687", "neo4j://localhost:7687"],
)
def test_accepts_neo4j_uris(uri: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_NEO4J_URI", uri)

    assert Settings(_env_file=None).neo4j_uri == uri


@pytest.mark.parametrize("uri", ["http://localhost:7687", "localhost:7687", "bolt://"])
def test_rejects_invalid_neo4j_uri(uri: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_NEO4J_URI", uri)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert "must be a Neo4j URI" in str(exc_info.value)


def test_password_is_not_in_settings_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "super-secret-value")

    settings = Settings(_env_file=None)

    assert "super-secret-value" not in repr(settings)
    assert "super-secret-value" not in str(settings)


def test_blob_dir_defaults_to_repository_var_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")

    settings = Settings(_env_file=None)

    assert settings.blob_dir == (REPO_ROOT / "var" / "blobs").resolve()


def test_blob_dir_loads_from_environment_and_resolves_relative_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_BLOB_DIR", "./custom/blobs")

    settings = Settings(_env_file=None)

    assert settings.blob_dir == (REPO_ROOT / "custom" / "blobs").resolve()


def test_blob_dir_accepts_absolute_path_and_expands_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_BLOB_DIR", str(tmp_path / "blobs"))

    settings = Settings(_env_file=None)

    assert settings.blob_dir == (tmp_path / "blobs").resolve()
    assert (
        Settings(
            _env_file=None,
            blob_dir=Path("~/eule-blobs"),
        ).blob_dir
        == Path("~/eule-blobs").expanduser().resolve()
    )


@pytest.mark.parametrize("blob_dir", ["", "   "])
def test_blank_blob_dir_is_rejected(blob_dir: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_BLOB_DIR", blob_dir)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert "must not be empty" in str(exc_info.value)


def test_queue_db_path_defaults_to_repository_var_directory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")

    settings = Settings(_env_file=None)

    assert settings.queue_db_path == (REPO_ROOT / "var" / "queue.db").resolve()


def test_queue_db_path_loads_and_resolves_like_blob_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_QUEUE_DB_PATH", "./custom/queue.db")
    assert Settings(_env_file=None).queue_db_path == (REPO_ROOT / "custom" / "queue.db").resolve()

    monkeypatch.setenv("EULE_QUEUE_DB_PATH", str(tmp_path / "queue.db"))
    assert Settings(_env_file=None).queue_db_path == (tmp_path / "queue.db").resolve()


@pytest.mark.parametrize("queue_db_path", ["", "   "])
def test_blank_queue_db_path_is_rejected(
    queue_db_path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_QUEUE_DB_PATH", queue_db_path)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert "must not be empty" in str(exc_info.value)


def test_job_retry_defaults_and_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")

    defaults = Settings(_env_file=None)
    assert defaults.job_max_attempts == 3
    assert defaults.job_retry_base_delay_seconds == 5.0
    assert defaults.job_retry_max_delay_seconds == 300.0
    assert defaults.job_orphan_age_seconds == 300.0

    monkeypatch.setenv("EULE_JOB_MAX_ATTEMPTS", "5")
    monkeypatch.setenv("EULE_JOB_RETRY_BASE_DELAY_SECONDS", "2.5")
    monkeypatch.setenv("EULE_JOB_RETRY_MAX_DELAY_SECONDS", "30")
    monkeypatch.setenv("EULE_JOB_ORPHAN_AGE_SECONDS", "60")
    configured = Settings(_env_file=None)
    assert configured.job_max_attempts == 5
    assert configured.job_retry_base_delay_seconds == 2.5
    assert configured.job_retry_max_delay_seconds == 30.0
    assert configured.job_orphan_age_seconds == 60.0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("EULE_JOB_MAX_ATTEMPTS", "0"),
        ("EULE_JOB_RETRY_BASE_DELAY_SECONDS", "-1"),
        ("EULE_JOB_RETRY_MAX_DELAY_SECONDS", "-1"),
        ("EULE_JOB_ORPHAN_AGE_SECONDS", "-1"),
    ],
)
def test_invalid_job_settings_are_rejected(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_resolve_queue_db_path_without_neo4j_password(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import resolve_queue_db_path

    monkeypatch.setenv("EULE_QUEUE_DB_PATH", "./var/test-queue.db")

    assert resolve_queue_db_path() == (REPO_ROOT / "var" / "test-queue.db").resolve()
