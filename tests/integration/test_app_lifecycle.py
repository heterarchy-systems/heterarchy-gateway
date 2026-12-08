import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.bootstrap import create_app
from app.shared.ingredient_element.gateway.settings_module_enums import SettingsModule
from tests.shared.module_env_builder import MODULE_ENV_PAYLOADS, ModuleEnvWorkspaceBuilder
from tests.shared.postgres_test_schema import IsolatedPostgresSchema


def test_app_boots_across_env_modes_without_gil(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    with IsolatedPostgresSchema() as pg_schema:
        db_payload = dict(MODULE_ENV_PAYLOADS[SettingsModule.DATABASE]) | {
            "GATEWAY_DATABASE_URL": pg_schema.database_url,
        }
        process_env = (
            MODULE_ENV_PAYLOADS[SettingsModule.FORGE]
            | MODULE_ENV_PAYLOADS[SettingsModule.ORCHESTRATION]
            | MODULE_ENV_PAYLOADS[SettingsModule.GATEWAY]
            | db_payload
        )
        boot_modes: dict[str, ModuleEnvWorkspaceBuilder] = {
            "process_env": ModuleEnvWorkspaceBuilder(
                monkeypatch, tmp_path / "proc"
            ).with_process_env(
                process_env,
            ),
            "module_env_files": ModuleEnvWorkspaceBuilder(
                monkeypatch,
                tmp_path / "files",
            )
            .with_all_modules()
            .with_module_env(SettingsModule.DATABASE, db_payload),
        }

        assert not sys._is_gil_enabled()
        for builder in boot_modes.values():
            builder.apply()
            if "GATEWAY_FORGE_BASE_URL" not in os.environ:
                assert list((Path.cwd() / "module_setting_envs").glob("*_settings.env"))
            with TestClient(create_app()) as client:
                response = client.get("/healthz")
            assert response.status_code == 200
            payload = response.json()
            assert payload["status"] == "alive"
            assert isinstance(payload["request_id"], str)
            assert len(payload["request_id"]) > 0


@pytest.mark.parametrize("database_available", [True, False])
def test_health_probes_distinguish_process_and_database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    database_available: bool,
) -> None:
    with IsolatedPostgresSchema() as pg_schema:
        database_url = (
            pg_schema.database_url
            if database_available
            else "postgresql+asyncpg://heterarchy:heterarchy@127.0.0.1:1/heterarchy_console_test"
        )
        ModuleEnvWorkspaceBuilder(
            monkeypatch, tmp_path / "health"
        ).with_all_modules().with_process_env(
            {"GATEWAY_DATABASE_URL": database_url},
        ).apply()

        with TestClient(create_app()) as client:
            assert client.get("/health/live").json() == {"status": "ok"}
            readiness = client.get("/health/ready")
            heartbeat = client.get("/health/heartbeat")
            expected_status = 200 if database_available else 503
            assert readiness.status_code == heartbeat.status_code == expected_status
            assert readiness.json() == {"status": "ready" if database_available else "not_ready"}
            assert heartbeat.json() == {
                **readiness.json(),
                "checks": {"database": "ok" if database_available else "unavailable"},
            }


def test_access_logs_keep_failed_health_checks_and_other_requests(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    daemon_dir = tmp_path / "daemon-logs"
    daemon_dir.mkdir()
    (daemon_dir / "forge.log").write_text("Forge started\n", encoding="utf-8")
    (daemon_dir / "orchestration-managed.log").write_text(
        "Orchestration started\n", encoding="utf-8"
    )
    (daemon_dir / "runner.log").write_text("Runner started\n", encoding="utf-8")
    with IsolatedPostgresSchema() as pg_schema:
        ModuleEnvWorkspaceBuilder(
            monkeypatch, tmp_path / "env"
        ).with_all_modules().with_process_env(
            {
                "GATEWAY_DATABASE_URL": pg_schema.database_url,
                "GATEWAY_RUNTIME_LOG_DIR": str(daemon_dir),
                "GATEWAY_RUNTIME_LOG_FILE": str(tmp_path / "gateway.log"),
                "GATEWAY_ORCHESTRATION_LOG_FILENAME": "orchestration-managed.log",
            },
        ).apply()
        logger = logging.getLogger("uvicorn.access")
        stdout_handler = logging.StreamHandler(sys.stdout)
        logger.addHandler(stdout_handler)
        try:
            with (
                TestClient(create_app()) as client,
                caplog.at_level(logging.INFO, logger=logger.name),
            ):
                rotating_handlers = [
                    handler
                    for handler in logger.handlers
                    if isinstance(handler, RotatingFileHandler)
                ]
                assert len(rotating_handlers) == 1
                assert rotating_handlers[0].maxBytes == 10 * 1024 * 1024
                assert rotating_handlers[0].backupCount == 3
                assert stdout_handler not in logger.handlers
                for method, path, code in (
                    ("GET", "/health", 200),
                    ("HEAD", "/health", 200),
                    ("GET", "/health/live", 200),
                    ("GET", "/health/ready", 200),
                    ("GET", "/healthz?probe=test", 200),
                    ("GET", "/diagnostics/console/broker", 200),
                    ("GET", "/diagnostics/console/cli/quotas", 200),
                    ("GET", "/diagnostics/console/schedule-runs/pending?limit=10", 200),
                    ("GET", "/v1/discussion-completions?limit=200", 200),
                    ("GET", "/health/ready", 503),
                    ("GET", "/diagnostics/console/broker", 403),
                    ("GET", "/diagnostics/console/cli/quotas", 502),
                    ("GET", "/v1/discussion-completions?limit=200", 401),
                    ("POST", "/diagnostics/console/broker", 200),
                    ("GET", "/diagnostics/daemon-logs", 200),
                ):
                    logger.info('%s - "%s %s HTTP/%s" %d', "local", method, path, "1.1", code)
                response = client.get("/diagnostics/daemon-logs", params={"tailLines": 10})
            assert stdout_handler in logger.handlers
        finally:
            logger.removeHandler(stdout_handler)
        expected_messages = [
            'local - "GET /health/ready HTTP/1.1" 503',
            'local - "GET /diagnostics/console/broker HTTP/1.1" 403',
            'local - "GET /diagnostics/console/cli/quotas HTTP/1.1" 502',
            'local - "GET /v1/discussion-completions?limit=200 HTTP/1.1" 401',
            'local - "POST /diagnostics/console/broker HTTP/1.1" 200',
            'local - "GET /diagnostics/daemon-logs HTTP/1.1" 200',
        ]
        assert [
            record.getMessage() for record in caplog.records if record.name == logger.name
        ] == expected_messages
        assert response.status_code == 200
        logs = {entry["service"]: entry["lines"] for entry in response.json()["services"]}
        assert len(logs["gateway"]) == len(expected_messages)
        for line, expected in zip(logs["gateway"], expected_messages, strict=True):
            assert line.endswith(expected)
        assert logs["forge"] == ["Forge started"]
        assert logs["orchestration"] == ["Orchestration started"]
        assert logs["runner"] == ["Runner started"]
