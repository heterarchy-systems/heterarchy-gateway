"""Shared synchronous helper promoting legacy hub_meta scope_alias and scope_intent rows."""

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.console.utils.json_field_utils import (
    as_json_object,
    optional_non_empty_str,
    optional_strict_int,
)
from app.shared.types.json_contract import decode_json

_SCOPE_ALIAS_PREFIX = "scope_alias:"
_SCOPE_INTENT_PREFIX = "scope_intent:"


def promote_legacy_hub_meta_rows_sync(*, connection: Connection) -> None:
    """Promote legacy hub_meta scope_alias/scope_intent keys and remove governance seed markers.

    Args:
        connection: Active synchronous SQLAlchemy connection.
    Return:
        None.
    """
    legacy_rows = connection.execute(
        text(
            "SELECT key, value FROM hub_meta "
            "WHERE key LIKE 'scope_alias:%' "
            "OR key LIKE 'scope_intent:%' "
            "OR key LIKE 'governance_seeded_v1:%' "
            "ORDER BY key ASC"
        )
    ).all()
    if not legacy_rows:
        return

    for raw_key, raw_value in legacy_rows:
        key_str = str(raw_key)
        val_str = str(raw_value)
        if key_str.startswith(_SCOPE_ALIAS_PREFIX):
            key_project_id = key_str[len(_SCOPE_ALIAS_PREFIX) :]
            if not key_project_id:
                continue
            try:
                decoded = decode_json(payload=val_str.encode("utf-8"))
            except ValueError:
                continue
            obj = as_json_object(value=decoded)
            workspace_id = (
                optional_non_empty_str(value=obj.get("workspace_id")) if obj is not None else None
            )
            if workspace_id is not None and workspace_id != key_project_id:
                connection.execute(
                    text(
                        "UPDATE console_projects "
                        "SET adopted_workspace_id = :workspace_id "
                        "WHERE project_id = :project_id AND adopted_workspace_id IS NULL"
                    ),
                    {"project_id": key_project_id, "workspace_id": workspace_id},
                )
        elif key_str.startswith(_SCOPE_INTENT_PREFIX):
            remainder = key_str[len(_SCOPE_INTENT_PREFIX) :]
            project_id, sep, attempt_id = remainder.partition(":")
            if not sep or not project_id or not attempt_id or ":" in attempt_id:
                continue
            try:
                decoded = decode_json(payload=val_str.encode("utf-8"))
                obj = as_json_object(value=decoded)
            except ValueError:
                obj = None
            raw_status = (
                optional_non_empty_str(value=obj.get("status")) if obj is not None else None
            )
            status_value = raw_status[:32] if raw_status is not None else "UNCERTAIN"
            raw_updated = (
                optional_strict_int(value=obj.get("updated_at_ms")) if obj is not None else None
            )
            updated_at_ms = raw_updated if raw_updated is not None and raw_updated >= 0 else 0
            connection.execute(
                text(
                    "INSERT INTO console_scope_intents "
                    "(project_id, attempt_id, status, updated_at_ms, payload_json) "
                    "VALUES (:project_id, :attempt_id, :status, :updated_at_ms, :payload_json) "
                    "ON CONFLICT (project_id, attempt_id) DO NOTHING"
                ),
                {
                    "project_id": project_id,
                    "attempt_id": attempt_id,
                    "status": status_value,
                    "updated_at_ms": updated_at_ms,
                    "payload_json": val_str,
                },
            )

    connection.execute(text("DELETE FROM hub_meta WHERE key LIKE 'scope_alias:%'"))
    connection.execute(text("DELETE FROM hub_meta WHERE key LIKE 'scope_intent:%'"))
    connection.execute(text("DELETE FROM hub_meta WHERE key LIKE 'governance_seeded_v1:%'"))
