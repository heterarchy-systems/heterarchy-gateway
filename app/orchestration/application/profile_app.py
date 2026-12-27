"""Pure request forwarding and normalization for Agent Profile contracts."""

from functools import partial
from uuid import UUID

from fastapi import status

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.profile_inner_dto import (
    CreateProfileCommandDto,
    ProfileLifecycleCommandDto,
    UpdateProfileConfigCommandDto,
)
from app.orchestration.application.inner_dto.types.profile_types import (
    ProfileCreateOutcomeDict,
    ProfileDict,
    ProfileMutationDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.orchestration.application.profile_parsers import (
    parse_profile_create_result,
    parse_profile_list_result,
    parse_profile_result,
    parse_profile_retire_result,
    parse_profile_update_result,
    profile_configuration_from_request,
)
from app.orchestration.schema.profile.orchestration_profile_schema import (
    CreateProfileRequest,
    ProfileLifecycleRequest,
    UpdateProfileConfigRequest,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.filter_module.orchestration_filter import (
    MAX_PROFILE_LIST_LIMIT,
    ProfileListFilter,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind

_MAX_PROFILE_CATALOGUE_PAGES = 256


class ProfileApplication:
    """Forward Profile operations and parse source-owned JSON contracts."""

    def __init__(self, orchestration_calling: OrchestrationCalling) -> None:
        """Initialize the application with the request-scoped caller.

        Args:
            orchestration_calling: Request-scoped Orchestration transport.
        Return:
            None.
        """
        self._orchestration_calling = orchestration_calling

    async def create_profile(
        self,
        request: CreateProfileRequest,
    ) -> OrchestrationOutcomeDto[ProfileCreateOutcomeDict]:
        """Create or exactly replay one Profile request.

        Args:
            request: Validated Profile create contract.
        Return:
            Source status with the typed Profile create outcome.
        """
        command: CreateProfileCommandDto = request.to_inner_dto()
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="POST",
            path="/internal/v1/agent-profiles",
            parse_result=partial(
                parse_profile_create_result,
                expected_request_id=request.request_id,
            ),
            body=command.to_dict(),
            result_statuses=(status.HTTP_200_OK, status.HTTP_201_CREATED),
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def fetch_profiles(
        self,
        filters: ProfileListFilter,
    ) -> OrchestrationOutcomeDto[list[ProfileDict]]:
        """Fetch the bounded root-array Profile catalogue.

        Args:
            filters: Optional source limit and page cursor query.
        Return:
            Source status with typed Profile result dictionaries.
        """
        result_limit = filters.limit or MAX_PROFILE_LIST_LIMIT
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="GET",
            path="/internal/v1/agent-profiles",
            parse_result=partial(parse_profile_list_result, result_limit=result_limit),
            params=filters.to_query_params(),
            body=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def fetch_every_profile(self) -> OrchestrationOutcomeDto[list[ProfileDict]]:
        """Fetch the whole Profile catalogue, newest first, page by page.

        Args:
            None.
        Return:
            Source status with every Profile, or the unchanged rejection of a page.
        Raises:
            OrchestrationExcept: The source never answered a last page within the page bound.
        """
        profiles: list[ProfileDict] = []
        after: UUID | None = None
        for _ in range(_MAX_PROFILE_CATALOGUE_PAGES):
            outcome = await self.fetch_profiles(
                filters=ProfileListFilter(limit=MAX_PROFILE_LIST_LIMIT, after=after)
            )
            page = outcome.response
            if not isinstance(page, list):
                return outcome
            profiles.extend(page)
            if len(page) < MAX_PROFILE_LIST_LIMIT:
                catalogue = OrchestrationOutcomeDto[list[ProfileDict]](
                    status_code=outcome.status_code,
                    body_kind=UpstreamReplyKind.RESULT,
                    response=profiles,
                )
                return catalogue
            after = page[-1]["profileId"]
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="orchestration_invalid_payload",
            message="Upstream orchestration Profile list did not end within the page bound",
            retryable=False,
            workspace_id=None,
        )

    async def fetch_profile(
        self,
        profile_id: UUID,
    ) -> OrchestrationOutcomeDto[ProfileDict]:
        """Fetch one Profile and require its source identity echo.

        Args:
            profile_id: Profile UUID from the route path.
        Return:
            Source status with the typed Profile result.
        """
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="GET",
            path=f"/internal/v1/agent-profiles/{profile_id}",
            parse_result=partial(parse_profile_result, expected_profile_id=profile_id),
            body=None,
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def update_profile_config(
        self,
        profile_id: UUID,
        request: UpdateProfileConfigRequest,
    ) -> OrchestrationOutcomeDto[ProfileMutationDict]:
        """Update mutable Profile configuration at an expected revision.

        Args:
            profile_id: Profile UUID from the route path.
            request: Validated configuration update.
        Return:
            Source status with the typed mutation receipt.
        """
        command: UpdateProfileConfigCommandDto = request.to_inner_dto()
        expected_configuration = profile_configuration_from_request(command=command)
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="PUT",
            path=f"/internal/v1/agent-profiles/{profile_id}/configuration",
            parse_result=partial(
                parse_profile_update_result,
                expected_request_id=request.request_id,
                expected_profile_id=profile_id,
                expected_revision=request.expected_revision,
                expected_configuration=expected_configuration,
            ),
            body=command.to_dict(),
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result

    async def retire_profile(
        self,
        profile_id: UUID,
        request: ProfileLifecycleRequest,
    ) -> OrchestrationOutcomeDto[ProfileMutationDict]:
        """Retire one Profile at an expected revision.

        Args:
            profile_id: Profile UUID from the route path.
            request: Validated lifecycle mutation request.
        Return:
            Source status with the typed mutation receipt.
        """
        command: ProfileLifecycleCommandDto = request.to_inner_dto()
        result = await execute_orchestration_operation(
            calling=self._orchestration_calling,
            method="POST",
            path=f"/internal/v1/agent-profiles/{profile_id}/retire",
            parse_result=partial(
                parse_profile_retire_result,
                expected_request_id=request.request_id,
                expected_profile_id=profile_id,
                expected_revision=request.expected_revision,
            ),
            body=command.to_dict(),
            params=None,
            validate_result_status=None,
            workspace_id=None,
        )
        return result
