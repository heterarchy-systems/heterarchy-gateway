"""SQLAlchemy ORM model for R2 pre-registered unified Console MCP servers."""

from sqlalchemy import BigInteger, Boolean, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.console.database.console_orm_base import JSON_COLUMN_TYPE, ConsoleOrmBase


class ConsoleMcpServerORM(ConsoleOrmBase):
    """Durable pre-registered MCP server catalog entry persisted without secret values."""

    __tablename__ = "console_mcp_servers"

    server_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    transport: Mapped[str] = mapped_column(String(32), nullable=False)
    command: Mapped[str | None] = mapped_column(String(512), nullable=True)
    args_json: Mapped[list[str]] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    env_keys_json: Mapped[list[str]] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    pinned_tools_json: Mapped[list[dict[str, str]]] = mapped_column(
        JSON_COLUMN_TYPE,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    access_class: Mapped[str] = mapped_column(String(32), nullable=False)
    scope: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="global",
        server_default=text("'global'"),
    )
    workspace_ids_json: Mapped[list[str]] = mapped_column(
        JSON_COLUMN_TYPE,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
