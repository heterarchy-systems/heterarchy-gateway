"""Shared SQLAlchemy 2.0 declarative base and portable column types for Console persistence."""

from sqlalchemy import BigInteger, Integer
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import JSON

JSON_COLUMN_TYPE = JSON().with_variant(JSONB(), "postgresql")
AUTOINCREMENT_BIGINT = BigInteger().with_variant(Integer(), "sqlite")


class ConsoleOrmBase(DeclarativeBase):
    """Declarative base class for all Console SQLAlchemy ORM tables."""
