"""SQLAlchemy ORM models for Console organization teams, elections, and proposals."""

from sqlalchemy import BigInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.console.database.console_orm_base import ConsoleOrmBase


class OrgTeamORM(ConsoleOrmBase):
    """Serialized team document indexed by workspace_id and creation order."""

    __tablename__ = "org_teams"

    team_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    doc_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)


class LeaderElectionORM(ConsoleOrmBase):
    """Serialized 5-minute SLA leader election document."""

    __tablename__ = "leader_elections"

    election_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    team_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    doc_json: Mapped[str] = mapped_column(Text, nullable=False)
    opened_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)


class GovernanceProposalORM(ConsoleOrmBase):
    """Serialized workspace architecture/governance proposal document."""

    __tablename__ = "governance_proposals"

    proposal_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    doc_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
