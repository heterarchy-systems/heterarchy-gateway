"""Orchestration wire aliases with strict scalar and enum parsing."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator, Field

from app.shared.ingredient_element.orchestration.principal_enums import PrincipalKindEnum
from app.shared.ingredient_element.orchestration.profile_enums import (
    CliEngineEnum,
    ProfileCreationOriginEnum,
    ProfileLifecycleStateEnum,
    ProfileMutationKindEnum,
    ProfileProviderFamilyEnum,
)
from app.shared.types.wire_scalar_types import (
    Int64 as WireInt64,
)
from app.shared.types.wire_scalar_types import (
    NonNilWireUUID,
    WireUUID,
    parse_wire_enum,
)
from app.shared.types.wire_scalar_types import (
    UInt32 as WireUInt32,
)
from app.shared.types.wire_scalar_types import (
    UInt64 as WireUInt64,
)

type ProfileUUID = WireUUID
type McpGrant = WireUUID
Int64 = WireInt64
type ProfileRevision = Annotated[Int64, Field(ge=1)]
UInt32 = WireUInt32
UInt64 = WireUInt64
type TimestampMs = Annotated[Int64, Field(ge=0)]
type ExecutionTimeoutMs = Annotated[int, Field(ge=1, le=86_400_000)]

type ExecutionPreference = Annotated[
    CliEngineEnum,
    BeforeValidator(partial(parse_wire_enum, CliEngineEnum)),
]
type ProfileLifecycleState = Annotated[
    ProfileLifecycleStateEnum,
    BeforeValidator(partial(parse_wire_enum, ProfileLifecycleStateEnum)),
]
type ProfileProviderFamily = Annotated[
    ProfileProviderFamilyEnum,
    BeforeValidator(partial(parse_wire_enum, ProfileProviderFamilyEnum)),
]
type ProfileCreationOrigin = Annotated[
    ProfileCreationOriginEnum,
    BeforeValidator(partial(parse_wire_enum, ProfileCreationOriginEnum)),
]
type ProfileMutationKind = Annotated[
    ProfileMutationKindEnum,
    BeforeValidator(partial(parse_wire_enum, ProfileMutationKindEnum)),
]
type PrincipalKind = Annotated[
    PrincipalKindEnum,
    BeforeValidator(partial(parse_wire_enum, PrincipalKindEnum)),
]


type ProfileIdentity = NonNilWireUUID
