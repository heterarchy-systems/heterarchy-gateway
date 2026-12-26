"""Diagnostics bind the concrete contracts implemented by the Gateway."""

from pathlib import Path

from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.fastapi import FastapiProvider
from fastapi import status
from fastapi.testclient import TestClient

from app.bootstrap import build_gateway_app
from app.bootstrap_providers import SharedProvider
from app.diagnostics.application.diagnostics_app import (
    ContractCatalog,
    DiagnosticsLogConfig,
)
from app.shared.types.base_types import JsonValue
from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewaySettingsBuilder, GatewayTestClientBuilder


class _EmptyCatalogProvider(Provider):
    @provide(scope=Scope.APP)
    def provide_empty_catalog(self) -> ContractCatalog:
        return ContractCatalog(schemas={})


class _CustomLogConfigProvider(Provider):
    def __init__(
        self,
        *,
        log_dir: Path,
        gateway_log_file: Path | None,
        orchestration_log_filename: str | None,
    ) -> None:
        super().__init__()
        self._config = DiagnosticsLogConfig(
            log_dir=log_dir,
            gateway_log_file=gateway_log_file,
            orchestration_log_filename=orchestration_log_filename,
        )

    @provide(scope=Scope.APP)
    def provide_log_config(self) -> DiagnosticsLogConfig:
        return self._config


def test_diagnostics_validate_concrete_envelopes_root_arrays_and_reject_fake_contracts() -> None:
    cases: dict[str, tuple[str, JsonValue, bool, str | None]] = {
        "forge_success": (
            "forge.location_list",
            {
                "forge_api": 1,
                "request_id": "11111111-1111-1111-1111-111111111111",
                "ok": True,
                "result": {"entries": []},
            },
            True,
            None,
        ),
        "forge_numeric_boolean": (
            "forge.location_list",
            {
                "forge_api": 1,
                "request_id": "11111111-1111-1111-1111-111111111111",
                "ok": 1,
                "result": {"entries": []},
            },
            False,
            "ok",
        ),
        "profile_array": ("orchestration.profile_list", [], True, None),
        "profile_wrong_root": ("orchestration.profile_list", {}, False, None),
    }
    with GatewayTestClientBuilder().build_client() as client:
        for contract, value, valid, invalid_field in cases.values():
            response = client.post(
                f"/diagnostics/contracts/{contract}/validate", json={"value": value}
            )
            assert response.status_code == status.HTTP_200_OK
            payload = decode_json(response.content)
            assert isinstance(payload, dict)
            assert payload["valid"] is valid
            errors = payload["errors"]
            assert isinstance(errors, list)
            assert bool(errors) is not valid
            if invalid_field is not None:
                assert any(
                    isinstance(error, dict) and error["loc"] == [invalid_field] for error in errors
                )
        for retired in ("forge", "orchestration"):
            response = client.post(f"/diagnostics/contracts/{retired}/validate", json={"value": {}})
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert client.get("/mixed/forge-1/tasks/task-1").status_code == status.HTTP_404_NOT_FOUND


def test_diagnostics_unbound_contract_and_missing_trace_return_404_detail_contract() -> None:
    settings = GatewaySettingsBuilder().build()
    container = make_async_container(
        SharedProvider(settings),
        _EmptyCatalogProvider(),
        FastapiProvider(),
    )
    with TestClient(build_gateway_app(settings=settings, container=container)) as client:
        unbound = client.post(
            "/diagnostics/contracts/forge.location_list/validate",
            json={"value": {}},
        )
        assert unbound.status_code == status.HTTP_404_NOT_FOUND
        assert decode_json(unbound.content) == {"detail": "Contract is not bound"}

        missing_trace = client.get("/diagnostics/traces/missing-trace-id")
        assert missing_trace.status_code == status.HTTP_404_NOT_FOUND
        assert decode_json(missing_trace.content) == {"detail": "Trace not found or expired"}

        openapi = decode_json(client.get("/openapi.json").content)
        assert isinstance(openapi, dict)
        paths = openapi["paths"]
        assert isinstance(paths, dict)
        for path, method in (
            ("/diagnostics/contracts/{contract}/validate", "post"),
            ("/diagnostics/traces/{trace_id}", "get"),
        ):
            path_item = paths[path]
            assert isinstance(path_item, dict)
            operation = path_item[method]
            assert isinstance(operation, dict)
            responses = operation["responses"]
            assert isinstance(responses, dict)
            not_found = responses["404"]
            assert isinstance(not_found, dict)
            content = not_found["content"]
            assert isinstance(content, dict)
            app_json = content["application/json"]
            assert isinstance(app_json, dict)
            schema = app_json["schema"]
            assert isinstance(schema, dict)
            assert schema["$ref"] == "#/components/schemas/DiagnosticsErrorDetailResponse"


def test_diagnostics_daemon_logs_reads_bounded_tails_rejects_symlinks_and_validates_query(
    tmp_path: Path,
) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    gateway_log = tmp_path / "custom-gateway.log"
    gateway_log.write_text("line1\nline2\nline3\nline4\n", encoding="utf-8")
    (log_dir / "forge.log").write_text("forge-ready\n", encoding="utf-8")
    external_secret = tmp_path / "secret.log"
    external_secret.write_text("SECRET_DO_NOT_READ\n", encoding="utf-8")
    (log_dir / "runner.log").symlink_to(external_secret)

    settings = GatewaySettingsBuilder().build()
    container = make_async_container(
        SharedProvider(settings),
        _CustomLogConfigProvider(
            log_dir=log_dir,
            gateway_log_file=gateway_log,
            orchestration_log_filename="orchestration-managed.log",
        ),
        FastapiProvider(),
    )
    with TestClient(build_gateway_app(settings=settings, container=container)) as client:
        ok_resp = client.get("/diagnostics/daemon-logs", params={"tailLines": 2})
        assert ok_resp.status_code == status.HTTP_200_OK
        body = decode_json(ok_resp.content)
        assert isinstance(body, dict)
        assert body["log_directory"] == str(log_dir)
        services_raw = body["services"]
        assert isinstance(services_raw, list)
        by_service: dict[str, dict[str, JsonValue]] = {}
        for item in services_raw:
            assert isinstance(item, dict)
            service_name = item["service"]
            assert isinstance(service_name, str)
            by_service[service_name] = item

        assert by_service["gateway"]["available"] is True
        assert by_service["gateway"]["lines"] == ["line3", "line4"]
        assert by_service["gateway"]["size_bytes"] == len(gateway_log.read_bytes())
        assert by_service["forge"]["available"] is True
        assert by_service["forge"]["lines"] == ["forge-ready"]
        assert by_service["orchestration"]["available"] is False
        assert by_service["orchestration"]["lines"] == []
        assert by_service["runner"]["available"] is False
        assert by_service["runner"]["size_bytes"] == 0
        assert by_service["runner"]["lines"] == []

        for bad_query in ("tailLines=0", "tailLines=501", "tailLines=2&tailLines=3", "extra=1"):
            bad = client.get(f"/diagnostics/daemon-logs?{bad_query}")
            assert bad.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


def test_diagnostics_daemon_logs_falls_back_to_managed_orchestration_logs(
    tmp_path: Path,
) -> None:
    secret_target = tmp_path / "external-secret.log"
    secret_target.write_text("SECRET\n", encoding="utf-8")

    cases: dict[
        str,
        tuple[str | None, dict[str, str], str | None, str, bool, list[str]],
    ] = {
        "empty_err_prefers_nonempty_managed_log": (
            None,
            {
                "orchestration-managed.err.log": "",
                "orchestration-managed.log": "boot-1\nboot-2\n",
            },
            None,
            "orchestration-managed.log",
            True,
            ["boot-1", "boot-2"],
        ),
        "empty_default_falls_back_to_nonempty_err_log": (
            None,
            {
                "orchestration.log": "",
                "orchestration-managed.err.log": "err-line\n",
                "orchestration-managed.log": "",
            },
            None,
            "orchestration-managed.err.log",
            True,
            ["err-line"],
        ),
        "existing_empty_managed_file_preferred_over_missing_default": (
            None,
            {"orchestration-managed.err.log": ""},
            None,
            "orchestration-managed.err.log",
            True,
            [],
        ),
        "symlink_managed_file_ignored_for_real_managed_log": (
            None,
            {"orchestration-managed.log": "real-managed\n"},
            "orchestration-managed.err.log",
            "orchestration-managed.log",
            True,
            ["real-managed"],
        ),
        "explicit_filename_does_not_fall_back": (
            "orchestration.log",
            {"orchestration-managed.log": "managed-present\n"},
            None,
            "orchestration.log",
            False,
            [],
        ),
    }

    settings = GatewaySettingsBuilder().build()
    for case_name, (
        configured_name,
        files,
        symlink_name,
        expected_filename,
        expected_available,
        expected_lines,
    ) in cases.items():
        log_dir = tmp_path / case_name
        log_dir.mkdir()
        for filename, content in files.items():
            (log_dir / filename).write_text(content, encoding="utf-8")
        if symlink_name is not None:
            (log_dir / symlink_name).symlink_to(secret_target)

        container = make_async_container(
            SharedProvider(settings),
            _CustomLogConfigProvider(
                log_dir=log_dir,
                gateway_log_file=None,
                orchestration_log_filename=configured_name,
            ),
            FastapiProvider(),
        )
        with TestClient(build_gateway_app(settings=settings, container=container)) as client:
            resp = client.get("/diagnostics/daemon-logs", params={"tailLines": 10})
            assert resp.status_code == status.HTTP_200_OK, case_name
            payload = decode_json(resp.content)
            assert isinstance(payload, dict)
            services_raw = payload["services"]
            assert isinstance(services_raw, list)
            orch_entry = next(
                item
                for item in services_raw
                if isinstance(item, dict) and item.get("service") == "orchestration"
            )
            assert orch_entry["log_path"] == str(log_dir / expected_filename), case_name
            assert orch_entry["available"] is expected_available, case_name
            assert orch_entry["lines"] == expected_lines, case_name

            if case_name == "existing_empty_managed_file_preferred_over_missing_default":
                (log_dir / "orchestration-managed.log").write_text(
                    "late-managed\n", encoding="utf-8"
                )
                refreshed = decode_json(
                    client.get("/diagnostics/daemon-logs", params={"tailLines": 10}).content
                )
                assert isinstance(refreshed, dict)
                refreshed_services = refreshed["services"]
                assert isinstance(refreshed_services, list)
                refreshed_orch = next(
                    item
                    for item in refreshed_services
                    if isinstance(item, dict) and item.get("service") == "orchestration"
                )
                assert refreshed_orch["log_path"] == str(log_dir / "orchestration-managed.log")
                assert refreshed_orch["available"] is True
                assert refreshed_orch["lines"] == ["late-managed"]
