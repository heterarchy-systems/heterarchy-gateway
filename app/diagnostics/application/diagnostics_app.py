"""Diagnostics use-case coordinator for contract catalog, trace lookup, and daemon log tails."""

import stat
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, TypeAdapter, ValidationError

from app.diagnostics.exceptions.diagnostics_exceptions import diagnostics_not_found_error
from app.diagnostics.schema.diagnostics_schema import (
    ContractIssue,
    ContractValidationResponse,
    DaemonLogFileSnapshot,
    DaemonLogsResponse,
    SchemaCatalogResponse,
    ValidationPayload,
)
from app.shared.ingredient_element.gateway.request_trace_enums import (
    ContractName,
    DaemonServiceEnum,
    DiagnosticsBudgetEnum,
)
from app.shared.tracing.request_trace import TraceSnapshot, TraceStore
from app.shared.types.base_types import JsonObject
from app.shared.types.json_contract import encode_json
from app.shared.utils.file_safety import read_bounded_tail_lines

_DEFAULT_ORCHESTRATION_LOG_FILENAME = "orchestration.log"
_ORCHESTRATION_LOG_FALLBACK_FILENAMES: tuple[str, ...] = (
    _DEFAULT_ORCHESTRATION_LOG_FILENAME,
    "orchestration-managed.err.log",
    "orchestration-managed.log",
)
_SCHEMA_ADAPTER = TypeAdapter(JsonObject)
_DAEMON_SERVICES: tuple[tuple[DaemonServiceEnum, str], ...] = (
    (DaemonServiceEnum.GATEWAY, "gateway.log"),
    (DaemonServiceEnum.FORGE, "forge.log"),
    (DaemonServiceEnum.ORCHESTRATION, _DEFAULT_ORCHESTRATION_LOG_FILENAME),
    (DaemonServiceEnum.RUNNER, "runner.log"),
)


def _regular_file_size(*, path: Path) -> int | None:
    """Return byte size for an existing regular non-symlink file, else None.

    Args:
        path: Candidate log file path inside the daemon log directory.
    Return:
        Non-negative byte size for a regular non-symlink file, or None when absent/unsafe.
    """
    try:
        file_stat = path.lstat()
    except OSError:
        missing: int | None = None
        return missing
    if stat.S_ISLNK(file_stat.st_mode) or not stat.S_ISREG(file_stat.st_mode):
        unsafe: int | None = None
        return unsafe
    result: int | None = max(0, file_stat.st_size)
    return result


def _resolve_orchestration_log_path(
    *,
    log_dir: Path,
    configured_filename: str | None,
) -> Path:
    """Resolve the Orchestration log path with LaunchAgent managed log fallback.

    Args:
        log_dir: Base directory containing local daemon log files.
        configured_filename: Optional explicit filename override from configuration.
    Return:
        Explicit log path when configured, else preferred existing non-empty or existing file.
    """
    if configured_filename is not None:
        explicit = log_dir / configured_filename
        return explicit

    first_existing: Path | None = None
    for filename in _ORCHESTRATION_LOG_FALLBACK_FILENAMES:
        candidate = log_dir / filename
        size_bytes = _regular_file_size(path=candidate)
        if size_bytes is None:
            continue
        if size_bytes > 0:
            return candidate
        if first_existing is None:
            first_existing = candidate

    fallback = (
        first_existing
        if first_existing is not None
        else (log_dir / _DEFAULT_ORCHESTRATION_LOG_FILENAME)
    )
    return fallback


@dataclass(frozen=True, slots=True, kw_only=True)
class ContractCatalog:
    """Composition-supplied mapping of contract identities to Pydantic response schemas."""

    schemas: dict[ContractName, type[BaseModel]]


@dataclass(frozen=True, slots=True, kw_only=True)
class DiagnosticsLogConfig:
    """Resolved local daemon log path configuration provided at composition root."""

    log_dir: Path
    gateway_log_file: Path | None
    orchestration_log_filename: str | None


class DiagnosticsApplication:
    """Serve bound schema catalog, contract validation, trace lookup, and daemon log tails."""

    def __init__(
        self,
        *,
        catalog: ContractCatalog,
        log_config: DiagnosticsLogConfig,
        trace_store: TraceStore,
    ) -> None:
        """Bind composition-supplied contract schemas, log locations, and trace storage.

        Args:
            catalog: Composition-bound map of public response contracts.
            log_config: Configured local daemon log directory and overrides.
            trace_store: Shared bounded in-memory request trace store.
        Return:
            None.
        """
        self._schemas = dict(catalog.schemas)
        self._log_config = log_config
        self._log_dir = log_config.log_dir
        self._log_paths = self._build_log_paths(log_config=log_config)
        self._trace_store = trace_store

    @staticmethod
    def _build_log_paths(*, log_config: DiagnosticsLogConfig) -> dict[DaemonServiceEnum, Path]:
        """Resolve per-daemon log file paths from base directory and explicit overrides.

        Args:
            log_config: Configured daemon log directory and optional overrides.
        Return:
            Mapping from DaemonServiceEnum to resolved candidate log file path.
        """
        log_paths = {
            service: log_config.log_dir / filename for service, filename in _DAEMON_SERVICES
        }
        if log_config.gateway_log_file is not None:
            log_paths[DaemonServiceEnum.GATEWAY] = log_config.gateway_log_file
        log_paths[DaemonServiceEnum.ORCHESTRATION] = _resolve_orchestration_log_path(
            log_dir=log_config.log_dir,
            configured_filename=log_config.orchestration_log_filename,
        )
        result = log_paths
        return result

    @staticmethod
    def _read_service_log_tail(
        *,
        log_path: Path,
        service: str,
        tail_lines: int,
    ) -> DaemonLogFileSnapshot:
        """Read a bounded symlink-safe tail snapshot for one daemon log file.

        Args:
            log_path: Candidate daemon log path.
            service: Daemon service identifier label.
            tail_lines: Maximum trailing lines to include.
        Return:
            DaemonLogFileSnapshot describing availability, size, and tail lines.
        """
        available, size_bytes, lines = read_bounded_tail_lines(
            path=log_path,
            max_tail_bytes=int(DiagnosticsBudgetEnum.MAX_LOG_TAIL_BYTES),
            tail_lines=tail_lines,
        )
        result = DaemonLogFileSnapshot(
            service=service,
            log_path=str(log_path),
            available=available,
            size_bytes=size_bytes,
            lines=lines,
        )
        return result

    def read_catalog(self) -> SchemaCatalogResponse:
        """Return JSON Schemas for all composition-bound public contracts.

        Args:
            None.
        Return:
            SchemaCatalogResponse containing registered JSON Schema contracts.
        """
        schemas: JsonObject = {
            name.value: _SCHEMA_ADAPTER.validate_python(model.model_json_schema())
            for name, model in self._schemas.items()
        }
        result = SchemaCatalogResponse(schemas=schemas)
        return result

    def validate_contract(
        self,
        *,
        contract: ContractName,
        payload: ValidationPayload,
    ) -> ContractValidationResponse:
        """Validate an untrusted JSON payload against one bound public contract.

        Args:
            contract: Public operation response identity in the diagnostics catalog.
            payload: Untrusted JSON payload envelope to validate.
        Return:
            ContractValidationResponse detailing validity and any validation issues.
        """
        model = self._schemas.get(contract)
        if model is None:
            raise diagnostics_not_found_error(detail="Contract is not bound")
        try:
            model.model_validate_json(encode_json(value=payload.value))
            result = ContractValidationResponse(contract=contract, valid=True, errors=[])
        except ValidationError as error:
            issues = [
                ContractIssue(
                    loc=[str(part) for part in item["loc"]],
                    message=item["msg"],
                    type=item["type"],
                )
                for item in error.errors()
            ]
            result = ContractValidationResponse(contract=contract, valid=False, errors=issues)
        return result

    def read_trace(self, *, trace_id: str) -> TraceSnapshot:
        """Look up one retained request trace snapshot by trace identifier.

        Args:
            trace_id: Unique request trace identifier.
        Return:
            Matching TraceSnapshot from bounded memory retention.
        """
        snapshot = self._trace_store.find(trace_id=trace_id)
        if snapshot is None:
            raise diagnostics_not_found_error(detail="Trace not found or expired")
        result = snapshot
        return result

    def read_daemon_logs(self, *, tail_lines: int) -> DaemonLogsResponse:
        """Read bounded daemon log tails and recent BFF request trace snapshots.

        Args:
            tail_lines: Maximum trailing lines to include per daemon log file.
        Return:
            DaemonLogsResponse containing per-daemon log tails and recent traces.
        """
        resolved_paths = self._build_log_paths(log_config=self._log_config)
        services = [
            self._read_service_log_tail(
                log_path=log_path,
                service=service_name.value,
                tail_lines=tail_lines,
            )
            for service_name, log_path in resolved_paths.items()
        ]
        recent_traces = self._trace_store.list_recent(
            limit=int(DiagnosticsBudgetEnum.RECENT_TRACES_LIMIT)
        )
        result = DaemonLogsResponse(
            log_directory=str(self._log_dir),
            services=services,
            recent_traces=recent_traces,
        )
        return result
