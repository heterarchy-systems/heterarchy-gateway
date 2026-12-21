"""Strict response contract for on-demand DAG-run usage."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from app.orchestration.schema.types.dag_run_types import DagRunUUID
from app.orchestration.schema.types.orchestration_types import UInt64
from app.shared.base_schema import StrictSchemaModel


class DagRunUsageTotalSchema(StrictSchemaModel):
    """Token subtotal over receipts that actually reported the field."""

    total: Annotated[
        UInt64 | None,
        Field(description="Observed token subtotal, or null when no receipt reported it."),
    ]
    receipt_count: Annotated[
        UInt64,
        Field(alias="receiptCount", description="Receipts contributing to this subtotal."),
    ]

    @model_validator(mode="after")
    def validate_total_and_count(self) -> Self:
        """Validate agreement between total presence and receipt count.

        Args:
            None.
        Return:
            Validated token subtotal.
        """
        if (self.receipt_count == 0) != (self.total is None):
            raise ValueError("Token subtotal presence must match receiptCount")
        return self


class DagRunUsageContextSchema(StrictSchemaModel):
    """One latest trustworthy provider-thread context observation."""

    thread_id: Annotated[str, Field(alias="threadId", description="Observed provider thread ID.")]
    turn_id: Annotated[str, Field(alias="turnId", description="Observed provider turn ID.")]
    last_total_tokens: Annotated[
        UInt64,
        Field(alias="lastTotalTokens", description="Last observed context token count."),
    ]
    model_context_window: Annotated[
        UInt64,
        Field(alias="modelContextWindow", description="Positive observed model context window."),
    ]
    observed_at_ms: Annotated[
        UInt64,
        Field(alias="observedAtMs", description="Provider observation time in Unix milliseconds."),
    ]

    @model_validator(mode="after")
    def validate_context_observation(self) -> Self:
        """Validate identity and bounds on a provider context observation.

        Args:
            None.
        Return:
            Validated context observation.
        """
        if (
            not self.thread_id.strip()
            or not self.turn_id.strip()
            or self.last_total_tokens <= 0
            or self.model_context_window <= 0
            or self.last_total_tokens > self.model_context_window
            or self.observed_at_ms <= 0
        ):
            raise ValueError(
                "Context usage must identify a valid provider turn within its model window"
            )
        return self


class DagRunUsageSnapshotSchema(StrictSchemaModel):
    """Usage fields tied to one deduplicated execution snapshot ID."""

    snapshot_id: Annotated[
        DagRunUUID, Field(alias="snapshotId", description="Execution snapshot ID.")
    ]
    observed_result_captured: Annotated[
        bool,
        Field(
            alias="observedResultCaptured", description="Whether a terminal result was retained."
        ),
    ]
    usage_receipt_captured: Annotated[
        bool,
        Field(alias="usageReceiptCaptured", description="Whether the Runner supplied usage data."),
    ]
    input_tokens: Annotated[
        UInt64 | None,
        Field(alias="inputTokens", description="Observed uncached-plus-cached input tokens."),
    ]
    cached_input_tokens: Annotated[
        UInt64 | None,
        Field(alias="cachedInputTokens", description="Observed cached input token subset."),
    ]
    output_tokens: Annotated[
        UInt64 | None,
        Field(alias="outputTokens", description="Observed output tokens."),
    ]

    @model_validator(mode="after")
    def validate_cached_input_subset(self) -> Self:
        """Validate cached input totals and captured-result dependencies.

        Args:
            None.
        Return:
            Validated usage snapshot.
        """
        if self.cached_input_tokens is not None and (
            self.input_tokens is None or self.cached_input_tokens > self.input_tokens
        ):
            raise ValueError("Cached input tokens must be included in reported input tokens")
        if self.usage_receipt_captured and not self.observed_result_captured:
            raise ValueError("Usage receipts require a captured terminal result")
        return self


class DagRunUsageTotalsSchema(StrictSchemaModel):
    """Per-field totals with coverage counts."""

    input_tokens: Annotated[
        DagRunUsageTotalSchema,
        Field(alias="inputTokens", description="Observed input token total."),
    ]
    cached_input_tokens: Annotated[
        DagRunUsageTotalSchema,
        Field(alias="cachedInputTokens", description="Observed cached input token total."),
    ]
    output_tokens: Annotated[
        DagRunUsageTotalSchema,
        Field(alias="outputTokens", description="Observed output token total."),
    ]


class DagRunUsageResponse(StrictSchemaModel):
    """Bounded usage projection for one authorized Workspace DAG run."""

    workspace_id: Annotated[
        DagRunUUID, Field(alias="workspaceId", description="Authorized Workspace ID.")
    ]
    dag_run_id: Annotated[DagRunUUID, Field(alias="dagRunId", description="Selected DAG-run ID.")]
    snapshot_count: Annotated[
        UInt64,
        Field(alias="snapshotCount", description="Deduplicated snapshots in the run scope."),
    ]
    scanned_snapshot_count: Annotated[
        UInt64,
        Field(
            alias="scannedSnapshotCount", description="Snapshots read under the per-request cap."
        ),
    ]
    unavailable_snapshot_count: Annotated[
        UInt64,
        Field(
            alias="unavailableSnapshotCount",
            description="Scanned snapshots without a retained exact result.",
        ),
    ]
    usage_receipt_count: Annotated[
        UInt64,
        Field(alias="usageReceiptCount", description="Snapshots with captured usage receipts."),
    ]
    receipts: Annotated[
        list[DagRunUsageSnapshotSchema],
        Field(description="Per-snapshot usage, with missing captures explicit."),
    ]
    totals: Annotated[
        DagRunUsageTotalsSchema, Field(description="Observed token subtotals and coverage.")
    ]
    current_context_usage: Annotated[
        DagRunUsageContextSchema | None,
        Field(
            alias="currentContextUsage",
            description="Latest trustworthy context observation, when present.",
        ),
    ]


class UpstreamDagRunUsageTotalsSchema(StrictSchemaModel):
    """Flat token totals emitted directly by Orchestration GET /usage."""

    input_tokens: Annotated[
        UInt64 | None,
        Field(alias="inputTokens", description="Observed input token total, or null if absent."),
    ]
    input_receipt_count: Annotated[
        UInt64,
        Field(alias="inputReceiptCount", description="Receipts contributing to inputTokens."),
    ]
    cached_input_tokens: Annotated[
        UInt64 | None,
        Field(
            alias="cachedInputTokens",
            description="Observed cached input token total, or null if absent.",
        ),
    ]
    cached_input_receipt_count: Annotated[
        UInt64,
        Field(
            alias="cachedInputReceiptCount",
            description="Receipts contributing to cachedInputTokens.",
        ),
    ]
    output_tokens: Annotated[
        UInt64 | None,
        Field(alias="outputTokens", description="Observed output token total, or null if absent."),
    ]
    output_receipt_count: Annotated[
        UInt64,
        Field(alias="outputReceiptCount", description="Receipts contributing to outputTokens."),
    ]

    @model_validator(mode="after")
    def validate_upstream_totals(self) -> Self:
        """Validate count/total agreement and cached input bound on flat totals.

        Args:
            None.
        Return:
            Validated upstream flat token totals.
        """
        pairs = (
            ("inputTokens", self.input_tokens, self.input_receipt_count),
            ("cachedInputTokens", self.cached_input_tokens, self.cached_input_receipt_count),
            ("outputTokens", self.output_tokens, self.output_receipt_count),
        )
        for field_name, total, count in pairs:
            if (count == 0) != (total is None):
                raise ValueError(f"{field_name} presence must match its receipt count")
        if self.cached_input_tokens is not None and (
            self.input_tokens is None or self.cached_input_tokens > self.input_tokens
        ):
            raise ValueError("Cached input tokens must be included in reported input tokens")
        return self


class UpstreamDagRunUsageResponse(StrictSchemaModel):
    """Strict wire contract emitted by Orchestration GET /usage."""

    workspace_id: Annotated[
        DagRunUUID, Field(alias="workspaceId", description="Authorized Workspace ID.")
    ]
    dag_run_id: Annotated[DagRunUUID, Field(alias="dagRunId", description="Selected DAG-run ID.")]
    snapshot_count: Annotated[
        UInt64,
        Field(alias="snapshotCount", description="Deduplicated snapshots in the run scope."),
    ]
    scanned_snapshot_count: Annotated[
        UInt64,
        Field(
            alias="scannedSnapshotCount", description="Snapshots read under the per-request cap."
        ),
    ]
    unavailable_snapshot_count: Annotated[
        UInt64,
        Field(
            alias="unavailableSnapshotCount",
            description="Scanned snapshots without a retained exact result.",
        ),
    ]
    usage_receipt_count: Annotated[
        UInt64,
        Field(alias="usageReceiptCount", description="Snapshots with captured usage receipts."),
    ]
    receipts: Annotated[
        list[DagRunUsageSnapshotSchema],
        Field(description="Per-snapshot usage, with missing captures explicit."),
    ]
    totals: Annotated[
        UpstreamDagRunUsageTotalsSchema,
        Field(description="Flat token subtotals and receipt counts from Orchestration."),
    ]
    current_context_usage: Annotated[
        DagRunUsageContextSchema | None,
        Field(
            alias="currentContextUsage",
            description="Latest trustworthy context observation, when present.",
        ),
    ]

    def to_public_response(self) -> DagRunUsageResponse:
        """Project Orchestration's flat totals into the nested Gateway/Page contract.

        Args:
            None.
        Return:
            Validated public DagRunUsageResponse with nested token totals.
        """
        payload = {
            "workspaceId": str(self.workspace_id),
            "dagRunId": str(self.dag_run_id),
            "snapshotCount": self.snapshot_count,
            "scannedSnapshotCount": self.scanned_snapshot_count,
            "unavailableSnapshotCount": self.unavailable_snapshot_count,
            "usageReceiptCount": self.usage_receipt_count,
            "receipts": [item.model_dump(by_alias=True, mode="json") for item in self.receipts],
            "totals": {
                "inputTokens": {
                    "total": self.totals.input_tokens,
                    "receiptCount": self.totals.input_receipt_count,
                },
                "cachedInputTokens": {
                    "total": self.totals.cached_input_tokens,
                    "receiptCount": self.totals.cached_input_receipt_count,
                },
                "outputTokens": {
                    "total": self.totals.output_tokens,
                    "receiptCount": self.totals.output_receipt_count,
                },
            },
            "currentContextUsage": (
                self.current_context_usage.model_dump(by_alias=True, mode="json")
                if self.current_context_usage is not None
                else None
            ),
        }
        result = DagRunUsageResponse.model_validate(payload)
        return result
