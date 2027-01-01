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


def _set_valid_s3_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_BLOB_BACKEND", "s3")
    monkeypatch.setenv("EULE_BLOB_S3_ENDPOINT_URL", "http://localhost:9000/")
    monkeypatch.setenv("EULE_BLOB_S3_BUCKET", "eule-blobs")
    monkeypatch.setenv("EULE_BLOB_S3_ACCESS_KEY", "access-key")
    monkeypatch.setenv("EULE_BLOB_S3_SECRET_KEY", "secret-key")


def test_blob_backend_defaults_to_filesystem_without_s3_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")

    settings = Settings(_env_file=None)

    assert settings.blob_backend == "filesystem"
    assert settings.blob_s3_endpoint_url is None
    assert settings.blob_s3_bucket is None
    assert settings.blob_s3_region == "us-east-1"
    assert settings.blob_s3_access_key is None
    assert settings.blob_s3_secret_key is None


@pytest.mark.parametrize("backend", ["filesystem", "FILESYSTEM", " s3 "])
def test_blob_backend_accepts_supported_values(
    backend: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if backend.strip().lower() == "s3":
        _set_valid_s3_environment(monkeypatch)
        monkeypatch.setenv("EULE_BLOB_BACKEND", backend)
    else:
        monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
        monkeypatch.setenv("EULE_BLOB_BACKEND", backend)

    settings = Settings(_env_file=None)

    assert settings.blob_backend == backend.strip().lower()


@pytest.mark.parametrize("backend", ["", "minio", "S4", "local"])
def test_invalid_blob_backend_is_rejected(backend: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_BLOB_BACKEND", backend)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert "filesystem" in str(exc_info.value)
    assert "s3" in str(exc_info.value)


def test_valid_s3_settings_load_and_normalize(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_valid_s3_environment(monkeypatch)
    monkeypatch.setenv("EULE_BLOB_S3_REGION", " eu-central-1 ")

    settings = Settings(_env_file=None)

    assert settings.blob_backend == "s3"
    assert settings.blob_s3_endpoint_url == "http://localhost:9000"
    assert settings.blob_s3_bucket == "eule-blobs"
    assert settings.blob_s3_region == "eu-central-1"
    assert settings.blob_s3_access_key is not None
    assert settings.blob_s3_access_key.get_secret_value() == "access-key"
    assert settings.blob_s3_secret_key is not None
    assert settings.blob_s3_secret_key.get_secret_value() == "secret-key"


def test_s3_secrets_are_not_in_settings_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_valid_s3_environment(monkeypatch)
    monkeypatch.setenv("EULE_BLOB_S3_ACCESS_KEY", "super-access-value")
    monkeypatch.setenv("EULE_BLOB_S3_SECRET_KEY", "super-secret-value")

    settings = Settings(_env_file=None)

    assert "super-access-value" not in repr(settings)
    assert "super-secret-value" not in repr(settings)
    assert "super-access-value" not in str(settings)
    assert "super-secret-value" not in str(settings)


@pytest.mark.parametrize(
    ("name", "expected_variable"),
    [
        ("EULE_BLOB_S3_ENDPOINT_URL", "EULE_BLOB_S3_ENDPOINT_URL"),
        ("EULE_BLOB_S3_BUCKET", "EULE_BLOB_S3_BUCKET"),
        ("EULE_BLOB_S3_ACCESS_KEY", "EULE_BLOB_S3_ACCESS_KEY"),
        ("EULE_BLOB_S3_SECRET_KEY", "EULE_BLOB_S3_SECRET_KEY"),
    ],
)
def test_s3_backend_rejects_missing_settings_with_clear_error(
    name: str, expected_variable: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_valid_s3_environment(monkeypatch)
    monkeypatch.delenv(name)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert "EULE_BLOB_BACKEND=s3" in str(exc_info.value)
    assert expected_variable in str(exc_info.value)


@pytest.mark.parametrize(
    "name",
    [
        "EULE_BLOB_S3_ENDPOINT_URL",
        "EULE_BLOB_S3_BUCKET",
        "EULE_BLOB_S3_ACCESS_KEY",
        "EULE_BLOB_S3_SECRET_KEY",
    ],
)
def test_s3_backend_rejects_blank_settings_as_missing(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_valid_s3_environment(monkeypatch)
    monkeypatch.setenv(name, "   ")

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert name in str(exc_info.value)


@pytest.mark.parametrize(
    "endpoint",
    [
        "localhost:9000",
        "ftp://localhost:9000",
        "http://",
        "http://user:pass@localhost:9000",  # pragma: allowlist secret
        "http://localhost:9000/path",
        "http://localhost:9000?query=1",
        "not-a-url",
    ],
)
def test_invalid_s3_endpoint_url_is_rejected(
    endpoint: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_valid_s3_environment(monkeypatch)
    monkeypatch.setenv("EULE_BLOB_S3_ENDPOINT_URL", endpoint)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert "http:// or https://" in str(exc_info.value)


@pytest.mark.parametrize(
    "bucket",
    ["ab", "a" * 64, "Eule-blobs", "eule_blobs", "-eule", "eule-", "eule..blobs", "eule blobs"],
)
def test_invalid_s3_bucket_is_rejected(bucket: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _set_valid_s3_environment(monkeypatch)
    monkeypatch.setenv("EULE_BLOB_S3_BUCKET", bucket)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert "bucket name" in str(exc_info.value)


def test_blank_s3_region_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_valid_s3_environment(monkeypatch)
    monkeypatch.setenv("EULE_BLOB_S3_REGION", " ")

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert "must not be empty" in str(exc_info.value)


def test_filesystem_backend_ignores_absent_s3_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_BLOB_BACKEND", "filesystem")

    settings = Settings(_env_file=None)

    assert settings.blob_backend == "filesystem"
    assert settings.blob_s3_bucket is None


def test_example_env_file_is_valid_and_selects_s3_backend() -> None:
    settings = Settings(_env_file=REPO_ROOT / ".env.example")

    assert settings.blob_backend == "s3"
    assert settings.blob_s3_endpoint_url == "http://localhost:9000"
    assert settings.blob_s3_bucket == "eule-blobs"
    assert settings.blob_s3_region == "us-east-1"
    assert settings.blob_s3_access_key is not None
    assert settings.blob_s3_secret_key is not None


def test_ingest_defaults_and_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")

    defaults = Settings(_env_file=None)
    assert defaults.ingest_max_pdf_bytes == 50 * 1024 * 1024
    assert defaults.ingest_download_timeout_seconds == 30.0
    assert defaults.ingest_max_metadata_bytes == 5 * 1024 * 1024

    monkeypatch.setenv("EULE_INGEST_MAX_PDF_BYTES", "1234")
    monkeypatch.setenv("EULE_INGEST_DOWNLOAD_TIMEOUT_SECONDS", "2.5")
    monkeypatch.setenv("EULE_INGEST_MAX_METADATA_BYTES", "2048")
    configured = Settings(_env_file=None)
    assert configured.ingest_max_pdf_bytes == 1234
    assert configured.ingest_download_timeout_seconds == 2.5
    assert configured.ingest_max_metadata_bytes == 2048


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("EULE_INGEST_MAX_PDF_BYTES", "0"),
        ("EULE_INGEST_DOWNLOAD_TIMEOUT_SECONDS", "0"),
        ("EULE_INGEST_DOWNLOAD_TIMEOUT_SECONDS", "-1"),
        ("EULE_INGEST_MAX_METADATA_BYTES", "0"),
    ],
)
def test_invalid_ingest_settings_are_rejected(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_grobid_and_quality_gate_defaults_and_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")

    defaults = Settings(_env_file=None)
    assert defaults.grobid_url == "http://localhost:8070"
    assert defaults.grobid_timeout_seconds == 60.0
    assert defaults.grobid_max_response_bytes == 20 * 1024 * 1024
    assert defaults.ingest_min_text_tokens == 500
    assert defaults.ingest_min_pdf_text_tokens == 100

    monkeypatch.setenv("EULE_GROBID_URL", " https://grobid.example:8070/prefix/ ")
    monkeypatch.setenv("EULE_GROBID_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("EULE_GROBID_MAX_RESPONSE_BYTES", "4096")
    monkeypatch.setenv("EULE_INGEST_MIN_TEXT_TOKENS", "250")
    monkeypatch.setenv("EULE_INGEST_MIN_PDF_TEXT_TOKENS", "40")
    configured = Settings(_env_file=None)
    assert configured.grobid_url == "https://grobid.example:8070/prefix"
    assert configured.grobid_timeout_seconds == 12.5
    assert configured.grobid_max_response_bytes == 4096
    assert configured.ingest_min_text_tokens == 250
    assert configured.ingest_min_pdf_text_tokens == 40


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "localhost:8070",
        "ftp://localhost:8070",
        "http://",
        "http://user:pass@localhost:8070",  # pragma: allowlist secret
        "http://localhost:8070?x=1",
        "http://localhost:8070#fragment",
        "http://localhost:8070/has space",
        "http://localhost:notaport",
        "http://localhost:70000",
    ],
)
def test_invalid_grobid_url_is_rejected(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_GROBID_URL", url)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("EULE_GROBID_TIMEOUT_SECONDS", "0"),
        ("EULE_GROBID_TIMEOUT_SECONDS", "-1"),
        ("EULE_GROBID_MAX_RESPONSE_BYTES", "0"),
        ("EULE_INGEST_MIN_TEXT_TOKENS", "0"),
        ("EULE_INGEST_MIN_PDF_TEXT_TOKENS", "0"),
    ],
)
def test_invalid_grobid_and_quality_gate_settings_are_rejected(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_mistral_ocr_and_figure_defaults_and_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")

    defaults = Settings(_env_file=None)
    assert defaults.mistral_api_key is None
    assert defaults.mistral_ocr_model is None
    assert defaults.mistral_api_url == "https://api.mistral.ai"
    assert defaults.mistral_ocr_timeout_seconds == 60.0
    assert defaults.mistral_ocr_max_response_bytes == 20 * 1024 * 1024
    assert defaults.mistral_ocr_max_retries == 3
    assert defaults.mistral_ocr_retry_base_delay_seconds == 1.0
    assert defaults.mistral_ocr_max_retry_delay_seconds == 30.0
    assert defaults.mistral_ocr_max_pages == 100
    assert defaults.ocr_render_dpi == 150
    assert defaults.figure_crop_dpi == 150

    monkeypatch.setenv("EULE_MISTRAL_API_KEY", " configured-api-key ")  # pragma: allowlist secret
    monkeypatch.setenv("EULE_MISTRAL_OCR_MODEL", " mistral-ocr-latest ")
    monkeypatch.setenv("EULE_MISTRAL_API_URL", "https://mistral.example/prefix/")
    monkeypatch.setenv("EULE_MISTRAL_OCR_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("EULE_MISTRAL_OCR_MAX_RESPONSE_BYTES", "4096")
    monkeypatch.setenv("EULE_MISTRAL_OCR_MAX_RETRIES", "5")
    monkeypatch.setenv("EULE_MISTRAL_OCR_RETRY_BASE_DELAY_SECONDS", "0.25")
    monkeypatch.setenv("EULE_MISTRAL_OCR_MAX_RETRY_DELAY_SECONDS", "45")
    monkeypatch.setenv("EULE_MISTRAL_OCR_MAX_PAGES", "25")
    monkeypatch.setenv("EULE_OCR_RENDER_DPI", "200")
    monkeypatch.setenv("EULE_FIGURE_CROP_DPI", "120")
    configured = Settings(_env_file=None)
    assert configured.mistral_api_key is not None
    assert configured.mistral_api_key.get_secret_value() == " configured-api-key "
    assert configured.mistral_ocr_model == "mistral-ocr-latest"
    assert configured.mistral_api_url == "https://mistral.example/prefix"
    assert configured.mistral_ocr_timeout_seconds == 12.5
    assert configured.mistral_ocr_max_response_bytes == 4096
    assert configured.mistral_ocr_max_retries == 5
    assert configured.mistral_ocr_retry_base_delay_seconds == 0.25
    assert configured.mistral_ocr_max_retry_delay_seconds == 45.0
    assert configured.mistral_ocr_max_pages == 25
    assert configured.ocr_render_dpi == 200
    assert configured.figure_crop_dpi == 120


@pytest.mark.parametrize("value", ["", "   "])
def test_blank_mistral_credentials_are_unset(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_MISTRAL_API_KEY", value)
    monkeypatch.setenv("EULE_MISTRAL_OCR_MODEL", value)

    settings = Settings(_env_file=None)

    assert settings.mistral_api_key is None
    assert settings.mistral_ocr_model is None


def test_mistral_api_key_is_not_in_settings_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_MISTRAL_API_KEY", "super-mistral-value")  # pragma: allowlist secret

    settings = Settings(_env_file=None)

    assert "super-mistral-value" not in repr(settings)
    assert "super-mistral-value" not in str(settings)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "localhost:8080",
        "ftp://mistral.example",
        "https://user:pass@mistral.example",  # pragma: allowlist secret
        "https://mistral.example?x=1",
        "https://mistral.example#fragment",
        "https://mistral.example/has space",
        "https://mistral.example:notaport",
    ],
)
def test_invalid_mistral_api_url_is_rejected(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_MISTRAL_API_URL", url)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("EULE_MISTRAL_OCR_TIMEOUT_SECONDS", "0"),
        ("EULE_MISTRAL_OCR_TIMEOUT_SECONDS", "-1"),
        ("EULE_MISTRAL_OCR_MAX_RESPONSE_BYTES", "0"),
        ("EULE_MISTRAL_OCR_MAX_RETRIES", "-1"),
        ("EULE_MISTRAL_OCR_RETRY_BASE_DELAY_SECONDS", "-1"),
        ("EULE_MISTRAL_OCR_MAX_RETRY_DELAY_SECONDS", "-1"),
        ("EULE_MISTRAL_OCR_MAX_PAGES", "0"),
        ("EULE_OCR_RENDER_DPI", "0"),
        ("EULE_FIGURE_CROP_DPI", "0"),
    ],
)
def test_invalid_mistral_ocr_and_figure_settings_are_rejected(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_chunking_defaults_and_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")

    defaults = Settings(_env_file=None)
    assert defaults.chunk_target_tokens == 500
    assert defaults.chunk_overlap_tokens == 75

    monkeypatch.setenv("EULE_CHUNK_TARGET_TOKENS", "640")
    monkeypatch.setenv("EULE_CHUNK_OVERLAP_TOKENS", "90")
    configured = Settings(_env_file=None)
    assert configured.chunk_target_tokens == 640
    assert configured.chunk_overlap_tokens == 90


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("EULE_CHUNK_TARGET_TOKENS", "0"),
        ("EULE_CHUNK_TARGET_TOKENS", "-1"),
        ("EULE_CHUNK_OVERLAP_TOKENS", "-1"),
    ],
)
def test_invalid_chunking_settings_are_rejected(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("overlap", ["500", "600"])
def test_chunk_overlap_must_be_less_than_target(
    overlap: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_CHUNK_TARGET_TOKENS", "500")
    monkeypatch.setenv("EULE_CHUNK_OVERLAP_TOKENS", overlap)

    with pytest.raises(ValidationError, match="chunk_overlap_tokens must be less"):
        Settings(_env_file=None)


def test_llm_settings_defaults_and_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")

    defaults = Settings(_env_file=None)
    assert defaults.llm_base_url is None
    assert defaults.llm_api_key is None
    assert defaults.llm_model is None
    assert defaults.llm_timeout_seconds == 60.0
    assert defaults.llm_max_output_tokens == 1024
    assert defaults.llm_max_retries == 2
    assert defaults.llm_supports_tools is None
    assert defaults.llm_supports_structured_output is None

    monkeypatch.setenv("EULE_LLM_BASE_URL", " https://llm.example/v1/ ")
    monkeypatch.setenv("EULE_LLM_API_KEY", " llm-key ")  # pragma: allowlist secret
    monkeypatch.setenv("EULE_LLM_MODEL", " test-model ")
    monkeypatch.setenv("EULE_LLM_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("EULE_LLM_MAX_OUTPUT_TOKENS", "512")
    monkeypatch.setenv("EULE_LLM_MAX_RETRIES", "4")
    monkeypatch.setenv("EULE_LLM_SUPPORTS_TOOLS", "false")
    monkeypatch.setenv("EULE_LLM_SUPPORTS_STRUCTURED_OUTPUT", "true")
    configured = Settings(_env_file=None)

    assert configured.llm_base_url == "https://llm.example/v1"
    assert configured.llm_api_key is not None
    assert configured.llm_api_key.get_secret_value() == " llm-key "
    assert configured.llm_model == "test-model"
    assert configured.llm_timeout_seconds == 12.5
    assert configured.llm_max_output_tokens == 512
    assert configured.llm_max_retries == 4
    assert configured.llm_supports_tools is False
    assert configured.llm_supports_structured_output is True


@pytest.mark.parametrize("value", ["", "   "])
def test_blank_llm_credentials_are_unset(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_LLM_API_KEY", value)
    monkeypatch.setenv("EULE_LLM_MODEL", value)
    monkeypatch.setenv("EULE_LLM_BASE_URL", value)

    settings = Settings(_env_file=None)

    assert settings.llm_api_key is None
    assert settings.llm_model is None
    assert settings.llm_base_url is None


def test_llm_api_key_is_not_in_settings_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_LLM_API_KEY", "super-llm-value")  # pragma: allowlist secret

    settings = Settings(_env_file=None)

    assert "super-llm-value" not in repr(settings)
    assert "super-llm-value" not in str(settings)


def test_blank_llm_capability_overrides_are_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_LLM_SUPPORTS_TOOLS", "")
    monkeypatch.setenv("EULE_LLM_SUPPORTS_STRUCTURED_OUTPUT", "   ")

    settings = Settings(_env_file=None)

    assert settings.llm_supports_tools is None
    assert settings.llm_supports_structured_output is None


@pytest.mark.parametrize(
    "url",
    [
        "localhost:8000",
        "ftp://llm.example",
        "https://user:pass@llm.example",  # pragma: allowlist secret
        "https://llm.example?x=1",
        "https://llm.example#fragment",
        "https://llm.example/has space",
        "https://llm.example:notaport",
    ],
)
def test_invalid_llm_base_url_is_rejected(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_LLM_BASE_URL", url)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("EULE_LLM_TIMEOUT_SECONDS", "0"),
        ("EULE_LLM_TIMEOUT_SECONDS", "-1"),
        ("EULE_LLM_MAX_OUTPUT_TOKENS", "0"),
        ("EULE_LLM_MAX_RETRIES", "-1"),
        ("EULE_LLM_MAX_RETRIES", "11"),
        ("EULE_LLM_SUPPORTS_TOOLS", "not-a-bool"),
        ("EULE_LLM_SUPPORTS_STRUCTURED_OUTPUT", "not-a-bool"),
    ],
)
def test_invalid_llm_settings_are_rejected(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)
