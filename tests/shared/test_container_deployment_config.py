"""Contract tests for the Gateway Docker Compose build and runtime inputs."""

import re
from pathlib import Path

_GATEWAY_ROOT = Path(__file__).resolve().parents[2]


def test_compose_keeps_gateway_on_host_and_infrastructure_on_loopback() -> None:
    """Pin the local container infrastructure services and their stable host bindings."""
    compose_text = (_GATEWAY_ROOT / "compose.yml").read_text(encoding="utf-8")
    services_section = compose_text.partition("services:\n")[2].partition("\nvolumes:\n")[0]
    service_names = set(re.findall(r"(?m)^  ([a-z][a-z0-9_-]*):\s*$", services_section))
    assert service_names == {"postgres", "broker", "redis"}

    assert "127.0.0.1:${GATEWAY_POSTGRES_PORT:-5433}:5432" in services_section
    assert "127.0.0.1:${AGENT_BROKER_PORT:-8811}:8811" in services_section
    assert "127.0.0.1:${AGENT_BROKER_OPERATIONS_PORT:-9811}:9811" in services_section
    assert "127.0.0.1:${GATEWAY_REDIS_PORT:-6379}:6379" in services_section
    assert "console-postgres-data:/var/lib/postgresql/data" in services_section
    assert "console-redis-data:/data" in services_section
    assert "broker-data:/var/lib/agent-broker" in services_section


def test_docker_context_allowlist_includes_application_and_migrations() -> None:
    """Keep Docker's positive context allowlist complete for Gateway startup."""
    dockerignore_lines = set(
        (_GATEWAY_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    )
    required_build_inputs = {
        "!Dockerfile",
        "!pyproject.toml",
        "!uv.lock",
        "!alembic.ini",
        "!alembic/",
        "!alembic/**",
        "!app/",
        "!app/**",
    }
    assert required_build_inputs <= dockerignore_lines
