"""SQLAlchemy ORM models for Console OAuth 2.0 clients, codes, and tokens."""

from sqlalchemy import BigInteger, Boolean, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.console.database.console_orm_base import JSON_COLUMN_TYPE, ConsoleOrmBase


class OAuthClientORM(ConsoleOrmBase):
    """Dynamically registered OAuth 2.0 client metadata and hashed secret."""

    __tablename__ = "oauth_clients"

    client_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    client_name: Mapped[str] = mapped_column(String(255), nullable=False)
    redirect_uris: Mapped[list[str]] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    grant_types: Mapped[list[str]] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    response_types: Mapped[list[str]] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    token_endpoint_auth_method: Mapped[str] = mapped_column(String(64), nullable=False)
    client_secret_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    client_id_issued_at: Mapped[int] = mapped_column(BigInteger, nullable=False)


class OAuthCodeORM(ConsoleOrmBase):
    """Single-use PKCE-bound OAuth 2.0 authorization code."""

    __tablename__ = "oauth_codes"

    code_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    redirect_uri: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    code_challenge: Mapped[str] = mapped_column(String(256), nullable=False)
    code_challenge_method: Mapped[str] = mapped_column(String(32), nullable=False)
    expires_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    used: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)


class OAuthTokenORM(ConsoleOrmBase):
    """Hashed OAuth 2.0 bearer access and refresh token records."""

    __tablename__ = "oauth_tokens"

    token_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    token_kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    client_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
