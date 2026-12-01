"""SQLAlchemy ORM model for persistent Console chat history."""

from sqlalchemy import BigInteger, Boolean, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.console.database.console_orm_base import (
    AUTOINCREMENT_BIGINT,
    JSON_COLUMN_TYPE,
    ConsoleOrmBase,
)


class ChatMessageORM(ConsoleOrmBase):
    """Durable user and CLI assistant turns keyed by thread_id and chronological order."""

    __tablename__ = "chat_messages"
    __table_args__ = (
        Index("ix_chat_messages_thread_created", "thread_id", "created_at_ms", "seq_id"),
    )

    seq_id: Mapped[int] = mapped_column(
        AUTOINCREMENT_BIGINT,
        primary_key=True,
        autoincrement=True,
    )
    message_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    thread_id: Mapped[str] = mapped_column(String(200), nullable=False)
    workspace_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[str] = mapped_column(String(160), nullable=False)
    effect: Mapped[str] = mapped_column(String(32), nullable=False)
    fast_mode: Mapped[bool] = mapped_column(Boolean, nullable=False)
    attached_skills: Mapped[list[str]] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)


class ChatTurnReceiptORM(ConsoleOrmBase):
    """Actual terminal chat outcome committed atomically with its history messages."""

    __tablename__ = "console_chat_turn_receipts"

    turn_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    workspace_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    execution_status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
