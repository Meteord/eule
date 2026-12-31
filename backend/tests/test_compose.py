"""Static checks for the local Podman compose stack (no container required)."""

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_PATH = REPO_ROOT / "infra" / "compose.yaml"


def _compose() -> dict[str, Any]:
    with COMPOSE_PATH.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    assert isinstance(data, dict)
    return data


def test_compose_has_s3_service_and_one_shot_bucket_init() -> None:
    compose = _compose()
    services = compose["services"]

    assert {"neo4j", "grobid", "rustfs", "rustfs-init"} <= set(services)
    assert "minio" not in COMPOSE_PATH.read_text(encoding="utf-8").lower()
    assert services["rustfs"]["image"] == "docker.io/rustfs/rustfs:1.1.0"
    assert services["rustfs-init"]["image"] == "docker.io/amazon/aws-cli:2.44.11"
    for name in ("rustfs", "rustfs-init"):
        assert not services[name]["image"].endswith(":latest")
        assert "preview" not in services[name]["image"]
        assert "rc" not in services[name]["image"].split(":")[-1].split(".")


def test_all_published_ports_bind_to_localhost_only() -> None:
    for name, service in _compose()["services"].items():
        for published in service.get("ports", []):
            assert isinstance(published, str), f"{name} uses non-string port syntax"
            assert published.startswith("127.0.0.1:"), f"{name} publishes {published}"


def test_rustfs_uses_named_volume_healthcheck_and_env_credentials() -> None:
    compose = _compose()
    rustfs = compose["services"]["rustfs"]

    assert "rustfs_data" in compose["volumes"]
    assert "rustfs_data:/data" in rustfs["volumes"]
    assert "127.0.0.1:9000:9000" in rustfs["ports"]
    assert "127.0.0.1:9001:9001" in rustfs["ports"]
    healthcheck = rustfs["healthcheck"]
    assert healthcheck["test"][1] == "curl -fsS http://localhost:9000/health/ready || exit 1"
    assert healthcheck["retries"] > 0
    environment = rustfs["environment"]
    assert "EULE_BLOB_S3_ACCESS_KEY:?" in environment["RUSTFS_ACCESS_KEY"]
    assert "EULE_BLOB_S3_SECRET_KEY:?" in environment["RUSTFS_SECRET_KEY"]
    assert "rustfsadmin" not in str(environment)
    assert environment["RUSTFS_CONSOLE_ENABLE"] == "true"


def test_rustfs_init_waits_for_health_and_creates_bucket_idempotently() -> None:
    init = _compose()["services"]["rustfs-init"]
    environment = init["environment"]

    assert init["restart"] == "no"
    assert init["depends_on"]["rustfs"]["condition"] == "service_healthy"
    assert "EULE_BLOB_S3_ACCESS_KEY:?" in environment["AWS_ACCESS_KEY_ID"]
    assert "EULE_BLOB_S3_SECRET_KEY:?" in environment["AWS_SECRET_ACCESS_KEY"]
    assert "EULE_BLOB_S3_BUCKET:?" in environment["EULE_BLOB_S3_BUCKET"]
    assert environment["AWS_EC2_METADATA_DISABLED"] == "true"
    script = "\n".join(init["command"])
    assert "head-bucket" in script
    assert "create-bucket" in script
    assert "http://rustfs:9000" in script
    assert "EULE_BLOB_S3_BUCKET" in script


def test_compose_commands_and_docs_use_podman_not_docker() -> None:
    compose_text = COMPOSE_PATH.read_text(encoding="utf-8")
    assert "docker compose" not in compose_text.lower()
    assert "docker run" not in compose_text.lower()
    assert "podman compose --env-file .env -f infra/compose.yaml" in compose_text


def test_env_example_defines_backend_and_s3_settings() -> None:
    lines = (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    values = {
        line.split("=", 1)[0]: line.split("=", 1)[1]
        for line in lines
        if line and not line.startswith("#") and "=" in line
    }

    assert values["EULE_BLOB_BACKEND"] == "s3"
    assert values["EULE_BLOB_S3_ENDPOINT_URL"] == "http://localhost:9000"
    assert values["EULE_BLOB_S3_BUCKET"]
    assert values["EULE_BLOB_S3_REGION"]
    assert values["EULE_BLOB_S3_ACCESS_KEY"]
    assert values["EULE_BLOB_S3_SECRET_KEY"]
