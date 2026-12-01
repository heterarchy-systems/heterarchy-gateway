"""Durable chat evidence must agree with the response and commit with its messages."""

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.console.application.console_chat_app import persist_chat_result
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatErrorCodeEnum,
    ConsoleChatExecutionStatusEnum,
)
from tests.shared.gateway_test_builder import GatewaySettingsBuilder


@pytest.mark.asyncio
async def test_chat_turn_receipt_survives_reopen_with_real_outcome(tmp_path: Path) -> None:
    """Scheduler evidence identifies the exact turn, including failed provider outcomes."""
    settings = (
        GatewaySettingsBuilder()
        .with_database_url(f"sqlite+aiosqlite:///{tmp_path / 'receipts.sqlite3'}")
        .build_database()
    )
    database = ConsoleDatabase.from_settings(settings=settings)
    await database.ensure_schema()
    cases = {
        "success": (ConsoleChatExecutionStatusEnum.COMPLETED, None),
        "failure": (
            ConsoleChatExecutionStatusEnum.FAILED,
            ConsoleChatErrorCodeEnum.CLI_FAILED,
        ),
    }
    receipt_ids: dict[str, str] = {}
    try:
        for name, (execution_status, error_code) in cases.items():
            async with database.create_session() as session:
                result = await persist_chat_result(
                    session=session,
                    request=ConsoleChatRequest(
                        thread_id=f"thread-{name}", workspace_id="workspace-a", message="Check"
                    ),
                    reply="actual reply",
                    execution_status=execution_status,
                    latency_ms=7,
                    error_code=error_code,
                )
                receipt_ids[name] = result.turn_id
    finally:
        await database.dispose()

    reopened = ConsoleDatabase.from_settings(settings=settings)
    try:
        await reopened.ensure_schema()
        async with reopened.create_session() as session:
            for name, (execution_status, error_code) in cases.items():
                row = (
                    await session.execute(
                        text(
                            "SELECT thread_id, workspace_id, execution_status, error_code "
                            "FROM console_chat_turn_receipts WHERE turn_id = :turn_id"
                        ),
                        {"turn_id": receipt_ids[name]},
                    )
                ).one()
                assert tuple(row) == (
                    f"thread-{name}",
                    "workspace-a",
                    execution_status.value,
                    error_code.value if error_code is not None else None,
                )
    finally:
        await reopened.dispose()


@pytest.mark.asyncio
async def test_receipt_write_failure_does_not_commit_chat_messages(tmp_path: Path) -> None:
    """A receipt failure cannot leave messages that appear to prove a committed turn."""
    database = ConsoleDatabase.from_settings(
        settings=(
            GatewaySettingsBuilder()
            .with_database_url(f"sqlite+aiosqlite:///{tmp_path / 'atomic.sqlite3'}")
            .build_database()
        )
    )
    try:
        await database.ensure_schema()
        async with database.create_session() as session:
            await session.execute(
                text(
                    "CREATE TRIGGER reject_chat_receipt BEFORE INSERT "
                    "ON console_chat_turn_receipts BEGIN "
                    "SELECT RAISE(ABORT, 'receipt unavailable'); END"
                )
            )
            await session.commit()
            with pytest.raises(IntegrityError, match="receipt unavailable"):
                await persist_chat_result(
                    session=session,
                    request=ConsoleChatRequest(thread_id="thread-atomic", message="Check"),
                    reply="actual reply",
                    execution_status=ConsoleChatExecutionStatusEnum.COMPLETED,
                    latency_ms=1,
                )
            await session.rollback()
            count = await session.scalar(text("SELECT count(*) FROM chat_messages"))
            assert count == 0
    finally:
        await database.dispose()
