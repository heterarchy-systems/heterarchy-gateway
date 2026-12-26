"""Schemas for local Codex, agy, and Claude Code CLI console chat turns and thread history."""

import re
from typing import Annotated

from pydantic import AliasChoices, Field, field_validator

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.common.console_mcp_receipt_schema import (
    MountedMcpReceiptItemSchema,
    RunMcpExecutionReceiptSchema,
)
from app.console.utils.media_staging_utils import validate_staged_image_paths
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatActionKindEnum,
    ConsoleChatApprovalModeEnum,
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
    ConsoleCliProviderEnum,
)
from app.shared.types.wire_scalar_types import (
    reject_control_chars,
    require_clean_absolute_path,
)
from app.shared.utils.model_policy import is_valid_effect_key, require_active_model

_MODEL_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,119}\Z")


class ConsoleChatMessage(StrictSchemaModel):
    """One persisted user or assistant chat message."""

    message_id: Annotated[str, Field(description="Stable message identifier.")]
    role: Annotated[str, Field(description="Message author role: user or assistant.")]
    content: Annotated[str, Field(description="Message text.")]
    model_id: Annotated[str, Field(description="Model selected for this turn.")]
    effect: Annotated[str, Field(description="Native reasoning effect for this turn.")]
    fast_mode: Annotated[bool, Field(description="Whether Fast Mode was enabled.")]
    attached_skills: Annotated[list[str], Field(description="Attached $skill triggers.")]
    created_at_ms: Annotated[int, Field(description="Creation epoch milliseconds.", ge=0)]


class ConsoleChatEvent(StrictSchemaModel):
    """Bounded metadata from an event actually emitted by a local CLI."""

    sequence: Annotated[int, Field(description="One-based order in this CLI output.", ge=1)]
    event_type: Annotated[str, Field(description="CLI event type emitted in the JSON stream.")]
    item_type: Annotated[
        str | None,
        Field(description="CLI item or agy step type when the event contains one."),
    ]
    status: Annotated[
        str | None,
        Field(description="Status value explicitly emitted by the CLI event."),
    ]


class ConsoleChatRequest(ConsoleInputModel):
    """Send one user message to a local Codex, agy, or Claude Code CLI chat thread."""

    thread_id: Annotated[
        str, Field(description="Target chat thread identifier.", min_length=1, max_length=160)
    ]
    workspace_id: Annotated[
        str | None,
        Field(
            description=(
                "Owning workspace identifier; required, null when the chat belongs to no workspace."
            )
        ),
    ]
    workspace_name: Annotated[
        str, Field(description="Display name of the target workspace.", max_length=200)
    ] = "workspace-0"
    workspace_path: Annotated[
        str | None,
        Field(
            description="Optional absolute local project directory bound as the CLI working directory.",
            max_length=1024,
        ),
    ] = None
    message: Annotated[str, Field(description="User message prompt.", min_length=1)]
    model_id: Annotated[
        str, Field(description="CLI model token.", min_length=1, max_length=120)
    ] = "gpt-6.2-astra"
    provider: Annotated[ConsoleCliProviderEnum, Field(description="Selected local CLI.")] = (
        ConsoleCliProviderEnum.CODEX
    )
    effect: Annotated[
        str, Field(description="Lowercase catalog reasoning effect key.", max_length=32)
    ] = "high"
    fast_mode: Annotated[bool, Field(description="Whether Fast Mode was selected.")] = False
    enable_web_search: Annotated[
        bool,
        Field(description="Allow the selected CLI's native live web search tool during this turn."),
    ] = False
    approval_mode: Annotated[
        ConsoleChatApprovalModeEnum,
        Field(
            validation_alias=AliasChoices("approval_mode", "approvalMode"),
            serialization_alias="approval_mode",
            description="Selected CLI execution permission mode.",
        ),
    ] = ConsoleChatApprovalModeEnum.READ_ONLY
    attached_skills: Annotated[
        tuple[str, ...], Field(description="Optional attached $skill identifiers.")
    ] = ()
    image_paths: Annotated[
        tuple[str, ...],
        Field(
            validation_alias=AliasChoices("image_paths", "imagePaths"),
            serialization_alias="image_paths",
            description="Optional staged local raster image paths (max 4) attached to this turn.",
        ),
    ] = ()

    @field_validator("image_paths")
    @classmethod
    def validate_image_paths(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Verify attached staged image paths stay inside canonical media staging with raster magic.

        Args:
            value: Candidate staged local image paths.
        Return:
            Canonical validated tuple of staged image paths.
        """
        validated = validate_staged_image_paths(raw_paths=value, label="image_paths")
        result = tuple(validated)
        return result

    @field_validator("model_id")
    @classmethod
    def validate_model_id(cls, value: str) -> str:
        """Reject model identifiers outside the CLI's safe single-token syntax.

        Args:
            value: Selected model identifier.
        Return:
            Validated identifier passed as one argv value.
        Raises:
            ValueError: Identifier contains characters outside the supported token set.
        """
        if _MODEL_ID_PATTERN.fullmatch(value) is None:
            raise ValueError("model_id must be a bounded CLI model token")
        result = require_active_model(model=value, label="model_id")
        return result

    @field_validator("effect")
    @classmethod
    def validate_effect(cls, value: str) -> str:
        """Require bounded lowercase ASCII effect keys matching the model catalog grammar.

        Args:
            value: Selected reasoning effect.
        Return:
            Validated effect token.
        Raises:
            ValueError: Effect does not match ``^[a-z][a-z0-9_]{0,31}$``.
        """
        if not is_valid_effect_key(effect=value):
            raise ValueError(
                "effect must match the catalog effect key grammar ^[a-z][a-z0-9_]{0,31}$"
            )
        return value

    @field_validator("message")
    @classmethod
    def reject_null_message_bytes(cls, value: str) -> str:
        """Reject NUL bytes that subprocess argument vectors cannot represent.

        Args:
            value: Current user prompt.
        Return:
            Validated prompt.
        Raises:
            ValueError: Prompt contains a NUL byte.
        """
        result = reject_control_chars(value=value, allow_newlines=True, label="message")
        return result

    @field_validator("workspace_path")
    @classmethod
    def validate_workspace_path(cls, value: str | None) -> str | None:
        """Ensure optional workspace_path is a clean absolute filesystem path.

        Args:
            value: Optional local project directory path.
        Return:
            Trimmed absolute path string or None when omitted/blank.
        Raises:
            ValueError: Path contains control characters or is not absolute.
        """
        cleaned = "" if value is None else value.strip()
        if not cleaned:
            return None
        result = require_clean_absolute_path(value=cleaned, label="workspace_path")
        return result


class ConsoleChatResponse(StrictSchemaModel):
    """Actual CLI reply, run telemetry, and the persisted thread after one turn."""

    thread_id: Annotated[str, Field(description="Chat thread identifier.")]
    turn_id: Annotated[str, Field(description="Identifier of this request/reply turn.")]
    reply: Annotated[str, Field(description="Actual assistant reply or actionable CLI error.")]
    model_id: Annotated[str, Field(description="Model selected for the turn.")]
    provider: Annotated[
        ConsoleCliProviderEnum, Field(description="Local CLI selected for the turn.")
    ]
    effect: Annotated[str, Field(description="Native effect selected for the turn.")]
    fast_mode: Annotated[bool, Field(description="Whether Fast Mode was selected.")]
    execution_status: Annotated[
        ConsoleChatExecutionStatusEnum,
        Field(description="Whether the selected local CLI completed this turn."),
    ]
    error_code: Annotated[
        ConsoleChatErrorCodeEnum | None,
        Field(description="Stable actionable error category when the CLI did not complete."),
    ]
    reasoning_summary: Annotated[
        str | None,
        Field(description="A summary explicitly emitted by the selected CLI, when present."),
    ]
    events: Annotated[
        list[ConsoleChatEvent], Field(description="Bounded event metadata emitted by the CLI.")
    ]
    latency_ms: Annotated[int, Field(description="CLI invocation latency.", ge=0)]
    created_at_ms: Annotated[int, Field(description="Reply epoch milliseconds.", ge=0)]
    messages: Annotated[list[ConsoleChatMessage], Field(description="Thread history.")]
    mcp_receipt: Annotated[
        RunMcpExecutionReceiptSchema | None,
        Field(description="Verified per-run MCP connection and tool-call receipt from Runner."),
    ]


class ConsoleChatHistoryResponse(StrictSchemaModel):
    """Persisted messages of one console chat thread."""

    thread_id: Annotated[str, Field(description="Chat thread identifier.")]
    messages: Annotated[list[ConsoleChatMessage], Field(description="Thread history.")]


class ConsoleChatDeleteResponse(StrictSchemaModel):
    """Receipt after deleting one console chat thread from PostgreSQL storage."""

    thread_id: Annotated[str, Field(description="Deleted chat thread identifier.")]
    deleted_messages: Annotated[
        int, Field(description="Number of persisted messages deleted.", ge=0)
    ]


class ConsoleChatStreamStartedEvent(StrictSchemaModel):
    """Initial SSE event emitted immediately before a local CLI process begins streaming."""

    thread_id: Annotated[str, Field(description="Target chat thread identifier.")]
    provider: Annotated[ConsoleCliProviderEnum, Field(description="Selected local CLI.")]
    model_id: Annotated[str, Field(description="Selected CLI model token.")]
    effect: Annotated[str, Field(description="Selected reasoning effect token.")]
    workspace_bound: Annotated[
        bool,
        Field(description="True when a verified local project directory is bound as cwd."),
    ]
    web_search_enabled: Annotated[
        bool,
        Field(description="True when native live web search is enabled for this turn."),
    ]
    mounted_mcp_servers: Annotated[
        list[MountedMcpReceiptItemSchema],
        Field(description="Verified MCP server mount receipts emitted by Runner at turn start."),
    ]


class ConsoleChatLiveEvent(StrictSchemaModel):
    """One live CLI activity event streamed over SSE while a turn is executing."""

    sequence: Annotated[int, Field(description="One-based streamed event order.", ge=1)]
    event_type: Annotated[str, Field(description="CLI event type emitted in the JSON stream.")]
    item_type: Annotated[
        str | None,
        Field(description="CLI item or agy step type when present."),
    ]
    status: Annotated[
        str | None,
        Field(description="Status value explicitly emitted by the CLI event."),
    ]
    action_kind: Annotated[
        ConsoleChatActionKindEnum,
        Field(description="Normalized live activity category."),
    ]
    action_label: Annotated[
        str,
        Field(description="Human-readable status label derived strictly from CLI events."),
    ]
    detail: Annotated[
        str | None,
        Field(description="Optional bounded non-secret action detail such as a search query."),
    ]
    reasoning_summary: Annotated[
        str | None,
        Field(description="Explicit summary field emitted by the CLI, when present."),
    ]
    text_preview: Annotated[
        str | None,
        Field(description="Bounded preview of intermediate assistant response text, when emitted."),
    ]
