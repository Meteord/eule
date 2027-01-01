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


def test_compose_builds_api_worker_and_frontend_with_internal_endpoints() -> None:
    compose = _compose()
    services = compose["services"]

    assert {"api", "worker", "frontend"} <= set(services)
    assert "eule_data" in compose["volumes"]

    for name in ("api", "worker"):
        service = services[name]
        assert service["build"] == {"context": "../backend", "dockerfile": "Containerfile"}
        assert service["image"] == "eule-backend:local"
        assert service["env_file"] == ["../.env"]
        assert "eule_data:/data" in service["volumes"]
        environment = service["environment"]
        assert environment["EULE_NEO4J_URI"] == "bolt://neo4j:7687"
        assert environment["EULE_GROBID_URL"] == "http://grobid:8070"
        assert environment["EULE_BLOB_S3_ENDPOINT_URL"] == "http://rustfs:9000"
        assert environment["EULE_QUEUE_DB_PATH"] == "/data/queue.db"
        assert environment["EULE_BLOB_DIR"] == "/data/blobs"
        depends_on = service["depends_on"]
        assert depends_on["neo4j"]["condition"] == "service_healthy"
        assert depends_on["rustfs"]["condition"] == "service_healthy"
        assert depends_on["rustfs-init"]["condition"] == "service_completed_successfully"

    assert services["api"]["ports"] == ["127.0.0.1:8000:8000"]
    assert "healthcheck" in services["api"]
    assert services["worker"]["command"] == [
        "huey_consumer",
        "app.workers.huey.huey",
        "-w",
        "2",
    ]
    assert services["worker"]["depends_on"]["grobid"]["condition"] == "service_healthy"
    assert services["worker"]["healthcheck"] == {"disable": True}

    frontend = services["frontend"]
    assert frontend["build"] == {"context": "../frontend", "dockerfile": "Containerfile"}
    assert frontend["image"] == "eule-frontend:local"
    assert frontend["ports"] == ["127.0.0.1:5173:8080"]
    assert frontend["depends_on"]["api"]["condition"] == "service_healthy"
    assert "healthcheck" in frontend
    assert frontend["healthcheck"]["test"][1] == (
        "wget -qO- http://127.0.0.1:8080/ >/dev/null || exit 1"
    )


def test_container_files_build_backend_api_worker_and_spa() -> None:
    backend_containerfile = (REPO_ROOT / "backend" / "Containerfile").read_text(encoding="utf-8")
    assert "uv sync --frozen --no-dev --no-install-project" in backend_containerfile
    assert "USER eule" in backend_containerfile
    assert "HEALTHCHECK" in backend_containerfile
    assert "http://127.0.0.1:8000/api/v1/health" in backend_containerfile
    assert 'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]' in (
        backend_containerfile
    )
    assert ":latest" not in backend_containerfile
    assert (REPO_ROOT / "backend" / ".containerignore").is_file()

    frontend_containerfile = (REPO_ROOT / "frontend" / "Containerfile").read_text(encoding="utf-8")
    assert "corepack pnpm install --frozen-lockfile" in frontend_containerfile
    assert "corepack pnpm build" in frontend_containerfile
    assert "caddy" in frontend_containerfile
    assert "USER caddy" in frontend_containerfile
    assert "chown -R caddy:caddy /config /data" in frontend_containerfile
    assert "HEALTHCHECK" in frontend_containerfile
    assert "http://127.0.0.1:8080/" in frontend_containerfile
    assert "EXPOSE 8080" in frontend_containerfile
    assert ":latest" not in frontend_containerfile
    assert (REPO_ROOT / "frontend" / ".containerignore").is_file()

    caddyfile = (REPO_ROOT / "frontend" / "Caddyfile").read_text(encoding="utf-8")
    assert caddyfile.startswith(":8080 {")
    assert "reverse_proxy api:8000" in caddyfile
    assert "try_files {path} /index.html" in caddyfile
    assert "root * /srv" in caddyfile

    for path in (
        REPO_ROOT / "backend" / "Containerfile",
        REPO_ROOT / "frontend" / "Containerfile",
    ):
        assert path.name == "Containerfile"
