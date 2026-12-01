"""Header filter schema for upstream Orchestration realtime event subscriptions."""

from typing import Annotated

from pydantic import ConfigDict, Field

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.orchestration.realtime_enums import RealtimeHeaderNameEnum


class RealtimeStreamHeaderFilter(BaseFilter):
    """Serialize optional Orchestration realtime stream request headers."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    authorization: Annotated[
        str | None,
        Field(
            alias=RealtimeHeaderNameEnum.AUTHORIZATION.value,
            description="Optional request-scoped bearer credential for Orchestration.",
        ),
    ] = None
    last_event_id: Annotated[
        str | None,
        Field(
            alias=RealtimeHeaderNameEnum.LAST_EVENT_ID.value,
            description="Optional source resume cursor epoch:sequence.",
        ),
    ] = None
    session_id: Annotated[
        str | None,
        Field(
            alias=RealtimeHeaderNameEnum.SESSION_ID.value,
            description="Optional source workspace-read selector.",
        ),
    ] = None
