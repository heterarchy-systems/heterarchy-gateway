"""SQLAlchemy ORM model for G5 DAG settlement memory admission receipts and Decision Inbox queue."""

from sqlalchemy import BigInteger, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.console.database.console_orm_base import ConsoleOrmBase


class DagMemoryAdmissionORM(ConsoleOrmBase):
    """Durable idempotent receipt and Decision Inbox staging row for settled DAG memory candidates."""

    __tablename__ = "dag_memory_admissions"
    __table_args__ = (
        Index("ix_dag_memory_admissions_decision_id", "deferred_decision_id", unique=True),
        Index("ix_dag_memory_admissions_deferred_status", "disposition", "deferred_status"),
        Index("ix_dag_memory_admissions_workspace", "workspace_id", "updated_at_ms"),
    )

    dag_run_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    candidate_slug: Mapped[str] = mapped_column(String(128), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    disposition: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    content_fingerprint_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    deferred_decision_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    deferred_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    provenance_json: Mapped[str] = mapped_column(Text, nullable=False)
    candidate_json: Mapped[str] = mapped_column(Text, nullable=False)
    alexandria_receipt_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
