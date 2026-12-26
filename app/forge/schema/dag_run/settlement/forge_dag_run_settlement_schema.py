"""Strict Forge DAG-run settlement schema contracts."""

from typing import Annotated, Literal

from pydantic import Field

from app.forge.schema.envelope.forge_envelope_schema import (
    ForgeCommandRequest,
    ForgeSessionActor,
    ForgeSuccessEnvelope,
    ForgeWorkspaceScope,
)
from app.forge.schema.types.forge_types import ForgeUUID, SettlementJournalState
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.forge.forge_enums import ForgeCommandOpEnum
from app.shared.types.wire_scalar_types import Int64, UInt64


class ForgeDagRunSettlementReceiptResult(StrictSchemaModel):
    """Durable receipt for a committed DAG-run settlement."""

    settlement_id: Annotated[str, Field(description="Settlement identity.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    state: Annotated[SettlementJournalState, Field(description="Settlement journal state.")]
    settled_at_ms: Annotated[
        Int64,
        Field(description="Settlement time in Unix milliseconds."),
    ]
    baseline_commit_oid: Annotated[str, Field(description="Baseline commit identity.")]
    converged_commit_oid: Annotated[str, Field(description="Converged commit identity.")]
    baseline_tree_blake3: Annotated[str, Field(description="Baseline tree digest.")]
    settled_tree_blake3: Annotated[str, Field(description="Settled tree digest.")]
    converged_diff_digest: Annotated[str, Field(description="Converged diff digest.")]
    settled_file_count: Annotated[
        UInt64,
        Field(description="Number of settled files."),
    ]
    upserted_paths: Annotated[list[str], Field(description="Paths written by settlement.")]
    deleted_paths: Annotated[list[str], Field(description="Paths deleted by settlement.")]


class ForgeDagRunSettledEffectFactResult(StrictSchemaModel):
    """Kind-six DAG-run settled effect fact carried by an outbox entry."""

    kind: Annotated[
        Literal["dag_run_settled"], Field(description="Effect fact kind discriminator.")
    ]
    settlement_id: Annotated[ForgeUUID, Field(description="Settlement identity.")]
    workspace_id: Annotated[ForgeUUID, Field(description="Workspace identity.")]
    activity_id: Annotated[
        ForgeUUID | None, Field(description="Associated Activity identity when present.")
    ]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    settled_file_count: Annotated[
        UInt64,
        Field(description="Number of settled files."),
    ]
    settled_tree_digest: Annotated[str, Field(description="Hexadecimal settled tree digest.")]
    converged_diff_digest: Annotated[str, Field(description="Hexadecimal converged diff digest.")]
    coordinator_agent_id: Annotated[ForgeUUID, Field(description="Coordinator Agent identity.")]
    coordinator_session_id: Annotated[
        ForgeUUID | None,
        Field(description="Coordinator Session identity when available."),
    ]
    settled_at_ms: Annotated[
        Int64,
        Field(description="Settlement time in Unix milliseconds."),
    ]


class ForgeDagRunSettledOutboxEntryResult(StrictSchemaModel):
    """Effect fact outbox row created for a DAG-run settlement."""

    sequence: Annotated[UInt64, Field(description="Monotonic outbox sequence.")]
    migration_id: Annotated[ForgeUUID, Field(description="Migration identity.")]
    destination_id: Annotated[ForgeUUID, Field(description="Destination identity.")]
    workspace_id: Annotated[ForgeUUID, Field(description="Workspace identity.")]
    fact: Annotated[
        ForgeDagRunSettledEffectFactResult,
        Field(description="Typed DAG-run settled effect fact."),
    ]


class ForgeDagRunSettleRequest(StrictSchemaModel):
    """Settle one converged DAG run."""

    scope: Annotated[ForgeWorkspaceScope, Field(description="Revision-pinned Workspace scope.")]
    activity_id: Annotated[
        ForgeUUID, Field(description="Required Activity identity attributing settlement.")
    ]
    actor: Annotated[ForgeSessionActor, Field(description="Authenticated Forge session actor.")]
    coordinator_agent_id: Annotated[ForgeUUID, Field(description="Coordinator Agent identity.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    settlement_id: Annotated[ForgeUUID, Field(description="Stable settlement request identity.")]
    converged_commit_oid: Annotated[str, Field(description="Converged commit identity.")]
    expected_diff_digest: Annotated[
        str, Field(min_length=1, description="Required expected hexadecimal diff digest.")
    ]
    settled_at_ms: Annotated[
        Int64,
        Field(description="Settlement time in Unix milliseconds."),
    ]


class ForgeDagRunSettleResult(StrictSchemaModel):
    """Settlement receipt and optional durable outbox sequence."""

    receipt: Annotated[
        ForgeDagRunSettlementReceiptResult, Field(description="Committed settlement receipt.")
    ]
    outbox_sequence: Annotated[
        UInt64 | None,
        Field(
            description="Outbox sequence, omitted by Forge when no entry was emitted.",
        ),
    ]


class ForgeDagRunSettlementGetRequest(StrictSchemaModel):
    """Read the durable DAG-run settlement and outbox projection."""

    scope: Annotated[ForgeWorkspaceScope, Field(description="Revision-pinned Workspace scope.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]


class ForgeDagRunSettlementGetResult(StrictSchemaModel):
    """Settlement and outbox lookup with source-presence normalization."""

    workspace_id: Annotated[ForgeUUID, Field(description="Workspace identity.")]
    dag_run_id: Annotated[ForgeUUID, Field(description="DAG-run identity.")]
    receipt: Annotated[
        ForgeDagRunSettlementReceiptResult | None,
        Field(description="Settlement receipt, omitted by Forge when absent."),
    ]
    outbox_entry: Annotated[
        ForgeDagRunSettledOutboxEntryResult | None,
        Field(description="Outbox entry, omitted by Forge when absent."),
    ]


class ForgeDagRunSettleResponse(ForgeSuccessEnvelope[ForgeDagRunSettleResult]):
    """Successful envelope for settling one DAG run."""


class ForgeDagRunSettlementGetResponse(ForgeSuccessEnvelope[ForgeDagRunSettlementGetResult]):
    """Successful envelope for reading DAG-run settlement state."""


class ForgeDagRunSettleCommandRequest(ForgeCommandRequest[ForgeDagRunSettleRequest]):
    """Versioned settlement request with its route operation fixed."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.DAG_RUN_SETTLE],
        Field(description="Forge operation selected by this route."),
    ]


class ForgeDagRunSettlementGetCommandRequest(ForgeCommandRequest[ForgeDagRunSettlementGetRequest]):
    """Versioned settlement lookup request with its route operation fixed."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.DAG_RUN_SETTLEMENT_GET],
        Field(description="Forge operation selected by this route."),
    ]
