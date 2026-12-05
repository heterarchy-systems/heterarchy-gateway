"""Shared SQLAlchemy 2.0 declarative base and PostgreSQL column types for Console persistence."""

from sqlalchemy import BigInteger
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase

JSON_COLUMN_TYPE = JSONB()
AUTOINCREMENT_BIGINT = BigInteger()


class ConsoleOrmBase(DeclarativeBase):
    """Declarative base class for all Console SQLAlchemy ORM tables."""
