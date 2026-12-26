"""Closed wire dictionaries owned by the corresponding internal DTOs."""

from typing_extensions import TypedDict

from app.orchestration.schema.types.autonomy_types import PositiveInt64


class WorkspaceQueryScopeDict(TypedDict, total=True, closed=True):
    """Complete camelCase scope request dictionary."""

    workspaceId: str
    locationId: str
    locationRevision: PositiveInt64
    workspaceRevision: PositiveInt64
    locator: str
