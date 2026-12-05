"""Trace, auth check, deadline, and error handling for Mixed workspace-skills route."""

import asyncio
from pathlib import Path
from time import perf_counter

from fastapi import HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_app import find_console_project_host_path
from app.mixed_module.application.inner_dto.mixed_dependency_failure_inner_dto import (
    MixedDependencyFailureSetDto,
)
from app.mixed_module.application.mixed_workspace_skills_app import (
    MixedWorkspaceNotFoundError,
    MixedWorkspaceSkillsApplication,
)
from app.mixed_module.exceptions.mixed_exceptions import MixedDependencyFailureResponse
from app.mixed_module.schema.mixed_workspace_skills_schema import MixedWorkspaceSkillsResponse
from app.mixed_module.utils.mixed_route_utils import (
    build_mixed_failure_response,
    build_mixed_timeout_response,
    checked_traced_query_filter,
    enforce_failure_simulation_enabled,
    record_mixed_trace,
    start_mixed_trace,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.filter_module.mixed_module_filter import MixedWorkspaceSkillsFilter
from app.shared.ingredient_element.gateway.request_trace_enums import FailureScenario
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.tracing.request_trace import RequestTrace, TraceStore
from app.shared.types.upstream_payload import model_to_json_value


class MixedSkillsRouteExecutor:
    """Own tracing, Forge auth gating, deadline, and responses for workspace-skills."""

    def __init__(
        self,
        *,
        forge_calling: ForgeCalling,
        runtime_settings: GatewayRuntimeSettings,
        trace_store: TraceStore,
        session: AsyncSession,
        cache_store: RedisCacheStore | None = None,
    ) -> None:
        """Bind request-scoped Forge caller, database session, and shared runtime configuration.

        Args:
            forge_calling: Request-scoped Forge caller carrying optional auth.
            runtime_settings: Configured timeouts, simulation policy, and skill roots.
            trace_store: Bounded request trace store.
            session: Open async console database session for local project lookup.
            cache_store: Optional shared RedisCacheStore for mtime-keyed skill catalog caching.
        Return:
            None.
        """
        self._forge_calling = forge_calling
        self._runtime_settings = runtime_settings
        self._trace_store = trace_store
        self._session = session
        self._cache_store = cache_store

    async def _resolve_console_fallback_root(
        self,
        *,
        filters: MixedWorkspaceSkillsFilter,
    ) -> Path | None:
        """Look up a persisted Console local project path when ``workspaceId`` is supplied.

        Args:
            filters: Validated query parameters containing optional workspaceId.
        Return:
            Safe local directory Path when found in ``console_projects``, otherwise None.
        """
        if filters.workspace_id is None:
            return None
        result = await find_console_project_host_path(
            session=self._session,
            project_id=str(filters.workspace_id),
        )
        return result

    def _require_forge_auth_if_scoped(
        self,
        *,
        filters: MixedWorkspaceSkillsFilter,
        forge_authorization: str | None,
        fallback_workspace_root: Path | None,
        trace: RequestTrace,
    ) -> bool:
        """Require Forge authorization when resolving a non-Console scoped workspaceId.

        Args:
            filters: Validated query parameters containing optional workspaceId.
            forge_authorization: Optional ``X-Forge-Authorization`` header.
            fallback_workspace_root: Optional Console-registered local project root.
            trace: Current request trace.
        Return:
            True when non-blank ``X-Forge-Authorization`` is present, otherwise False.
        """
        has_auth = forge_authorization is not None and bool(forge_authorization.strip())
        needs_strict_auth = (
            filters.workspace_id is not None and not has_auth and fallback_workspace_root is None
        )
        if needs_strict_auth:
            trace.finish(
                status=status.HTTP_401_UNAUTHORIZED,
                inner_dto=None,
                public_response=None,
            )
            record_mixed_trace(trace_store=self._trace_store, trace=trace)
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                detail="X-Forge-Authorization header is required when workspaceId is provided",
                headers={"X-Trace-ID": trace.trace_id},
            )
        result = has_auth
        return result

    async def execute_workspace_skills(
        self,
        *,
        request: Request,
        response: Response,
        filters: MixedWorkspaceSkillsFilter,
        forge_authorization: str | None,
        failure_scenario: FailureScenario | None,
    ) -> MixedWorkspaceSkillsResponse | MixedDependencyFailureResponse:
        """Validate query/auth, resolve optional workspace via Forge or Console, and scan skills.

        Args:
            request: Incoming HTTP request retaining raw query parameters.
            response: HTTP response for trace and upstream failure status.
            filters: Validated query filter carrying optional ``workspaceId``.
            forge_authorization: Optional ``X-Forge-Authorization`` header.
            failure_scenario: Optional development failure injection scenario.
        Return:
            Validated skills catalog or preserved dependency failure response.
        """
        trace = start_mixed_trace(response=response)
        enforce_failure_simulation_enabled(
            runtime_settings=self._runtime_settings,
            trace_store=self._trace_store,
            failure_scenario=failure_scenario,
            trace=trace,
        )
        checked = checked_traced_query_filter(
            request=request,
            filters=filters,
            trace_store=self._trace_store,
            trace=trace,
        )
        fallback_root = await self._resolve_console_fallback_root(filters=checked)
        has_forge_auth = self._require_forge_auth_if_scoped(
            filters=checked,
            forge_authorization=forge_authorization,
            fallback_workspace_root=fallback_root,
            trace=trace,
        )
        result = await self._run_catalog(
            response=response,
            filters=checked,
            fallback_workspace_root=fallback_root,
            has_forge_auth=has_forge_auth,
            failure_scenario=failure_scenario,
            trace=trace,
        )
        return result

    async def _run_catalog(
        self,
        *,
        response: Response,
        filters: MixedWorkspaceSkillsFilter,
        fallback_workspace_root: Path | None,
        has_forge_auth: bool,
        failure_scenario: FailureScenario | None,
        trace: RequestTrace,
    ) -> MixedWorkspaceSkillsResponse | MixedDependencyFailureResponse:
        """Execute bounded Forge/Console resolution and local filesystem skill scanning.

        Args:
            response: HTTP response receiving trace headers and dependency failure status.
            filters: Validated query parameters containing optional ``workspaceId``.
            fallback_workspace_root: Optional Console-registered project directory.
            has_forge_auth: Whether caller supplied ``X-Forge-Authorization``.
            failure_scenario: Optional development failure injection header.
            trace: Bounded request trace recording upstream outcomes and stage status.
        Return:
            Validated skills catalog or preserved dependency failure response.
        """
        effective_cache_store = None if failure_scenario is not None else self._cache_store
        application = MixedWorkspaceSkillsApplication(
            forge_calling=self._forge_calling.with_trace(
                trace=trace,
                failure_scenario=failure_scenario,
            ),
            cache_store=effective_cache_store,
        )
        stage_started = perf_counter()
        try:
            async with asyncio.timeout(self._runtime_settings.http_timeout_seconds):
                outcome = await application.execute(
                    workspace_id=filters.workspace_id,
                    global_skill_roots=tuple(self._runtime_settings.global_skill_roots),
                    plugin_skill_roots=tuple(self._runtime_settings.plugin_skill_roots),
                    fallback_workspace_root=fallback_workspace_root,
                    has_forge_auth=has_forge_auth,
                )
        except MixedWorkspaceNotFoundError as error:
            trace.record_stage(name="BFF compose", started=stage_started, status="failed")
            trace.finish(status=status.HTTP_404_NOT_FOUND, inner_dto=None, public_response=None)
            record_mixed_trace(trace_store=self._trace_store, trace=trace)
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                detail="Requested Workspace was not found in Forge inventory",
                headers={"X-Trace-ID": trace.trace_id},
            ) from error
        except TimeoutError:
            result = build_mixed_timeout_response(
                trace_store=self._trace_store,
                response=response,
                trace=trace,
                stage_started=stage_started,
            )
            return result

        if isinstance(outcome, MixedDependencyFailureSetDto):
            failure_result = build_mixed_failure_response(
                trace_store=self._trace_store,
                failure=outcome,
                response=response,
                trace=trace,
                stage_started=stage_started,
            )
            return failure_result

        catalog = MixedWorkspaceSkillsResponse.model_validate(outcome.to_dict())
        trace.record_stage(name="BFF compose", started=stage_started, status="success")
        public_json = model_to_json_value(model=catalog)
        trace.finish(status=status.HTTP_200_OK, inner_dto=public_json, public_response=public_json)
        record_mixed_trace(trace_store=self._trace_store, trace=trace)
        return catalog
