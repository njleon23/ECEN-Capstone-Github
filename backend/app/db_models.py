from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)

from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class AgendaRecord(Base):
    __tablename__ = "agendas"

    agenda_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    meeting_title: Mapped[str | None] = mapped_column(Text, nullable=True)
    meeting_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    version_id: Mapped[str] = mapped_column(String(36), nullable=False)
    original_file_name: Mapped[str] = mapped_column(Text, nullable=False)
    uploader: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_version: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    parsing_status: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    warnings: Mapped[list[str]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )

    items: Mapped[list[AgendaItemRecord]] = relationship(
        back_populates="agenda",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="AgendaItemRecord.item_order",
    )


class AgendaItemRecord(Base):
    __tablename__ = "agenda_items"
    __table_args__ = (
        Index(
            "idx_agenda_items_agenda_id",
            "agenda_id",
            "item_order",
        ),
    )

    item_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    agenda_id: Mapped[str] = mapped_column(
        ForeignKey("agendas.agenda_id", ondelete="CASCADE"),
        nullable=False,
    )
    item_number: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    source_text: Mapped[str] = mapped_column(Text, nullable=False)
    item_order: Mapped[int] = mapped_column(Integer, nullable=False)
    review_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )

    agenda: Mapped[AgendaRecord] = relationship(
        back_populates="items",
    )

    source_links: Mapped[list[AgendaItemSourceRecord]] = relationship(
        back_populates="agenda_item",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class SourceRecord(Base):
    __tablename__ = "sources"

    source_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    text: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
    )
    source_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
    )
    source_url: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    file_name: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    approved: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    agenda_item_links: Mapped[list[AgendaItemSourceRecord]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

class AgendaItemSourceRecord(Base):
    __tablename__ = "agenda_item_sources"
    __table_args__ = (
        Index(
            "idx_agenda_item_sources_source_id",
            "source_id",
        ),
    )

    item_id: Mapped[str] = mapped_column(
        ForeignKey("agenda_items.item_id", ondelete="CASCADE"),
        primary_key=True,
    )
    source_id: Mapped[str] = mapped_column(
        ForeignKey("sources.source_id", ondelete="CASCADE"),
        primary_key=True,
    )
    attached_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    agenda_item: Mapped[AgendaItemRecord] = relationship(
        back_populates="source_links",
    )
    source: Mapped[SourceRecord] = relationship(
        back_populates="agenda_item_links",
    )


class BriefingRecord(Base):
    __tablename__ = "briefings"
    __table_args__ = (
        UniqueConstraint(
            "item_id",
            "revision",
            name="uq_briefings_item_revision",
        ),
        Index(
            "idx_briefings_item_generated_at",
            "item_id",
            "generated_at",
        ),
    )

    briefing_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )
    item_id: Mapped[str] = mapped_column(
        ForeignKey("agenda_items.item_id", ondelete="CASCADE"),
        nullable=False,
    )
    revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    summary: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    key_facts: Mapped[list[dict]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    concerns: Mapped[list[dict]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    anticipated_questions: Mapped[list[dict]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    talking_points: Mapped[list[dict]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    citations: Mapped[list[dict]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    source_ids: Mapped[list[str]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    warnings: Mapped[list[str]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    model_id: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
    )
    prompt_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
    )
    configuration_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
    )
    incomplete: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )


class AnalysisJobRecord(Base):
    __tablename__ = "analysis_jobs"
    __table_args__ = (
        Index(
            "idx_analysis_jobs_item_created_at",
            "item_id",
            "created_at",
        ),
    )

    job_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )
    item_id: Mapped[str] = mapped_column(
        ForeignKey("agenda_items.item_id", ondelete="CASCADE"),
        nullable=False,
    )
    state: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    progress_message: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
    )
    score: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )
    category: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    evidence_level: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    priority: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )
    error: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )
    idempotency_key: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    fingerprint: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    briefing_id: Mapped[str | None] = mapped_column(
        ForeignKey("briefings.briefing_id", ondelete="SET NULL"),
        nullable=True,
    )

class BriefingReviewRecord(Base):
    __tablename__ = "briefing_reviews"
    __table_args__ = (
        Index(
            "idx_briefing_reviews_briefing_reviewed_at",
            "briefing_id",
            "reviewed_at",
        ),
    )

    review_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )
    briefing_id: Mapped[str] = mapped_column(
        ForeignKey(
            "briefings.briefing_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    reviewer: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    comments: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
    )
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

class PriorityAdjustmentRecord(Base):
    """One reviewer override of a priority factor (FSR ANA-007).

    The analysis job keeps the current adjusted score. This table keeps every
    adjustment, who made it and why, so the history is never lost.
    """

    __tablename__ = "priority_adjustments"
    __table_args__ = (
        Index(
            "idx_priority_adjustments_item_created_at",
            "item_id",
            "created_at",
        ),
    )

    adjustment_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )
    item_id: Mapped[str] = mapped_column(
        ForeignKey("agenda_items.item_id", ondelete="CASCADE"),
        nullable=False,
    )
    job_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_jobs.job_id", ondelete="CASCADE"),
        nullable=False,
    )
    factor_key: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    old_value: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )
    new_value: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )
    old_score: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )
    new_score: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )
    new_category: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    reason: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    reviewer: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class UserRecord(Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint(
            "username",
            name="uq_users_username",
        ),
        CheckConstraint(
            "role IN ('admin', 'reviewer')",
            name="ck_users_role",
        ),
        CheckConstraint(
            "username = lower(trim(username))",
            name="ck_users_username_normalized",
        ),
    )

    user_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )
    username: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )
    display_name: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )
    password_hash: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    role: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="reviewer",
        server_default="reviewer",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    sessions: Mapped[list[AuthSessionRecord]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AuthSessionRecord(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        UniqueConstraint(
            "token_hash",
            name="uq_auth_sessions_token_hash",
        ),
        Index(
            "idx_auth_sessions_user_id",
            "user_id",
        ),
        Index(
            "idx_auth_sessions_expires_at",
            "expires_at",
        ),
        CheckConstraint(
            "expires_at > created_at",
            name="ck_auth_sessions_expiration",
        ),
    )

    session_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey(
            "users.user_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped[UserRecord] = relationship(
        back_populates="sessions",
    )


class LLMCallRecord(Base):
    """One call to the language model provider (FSR ANA-014). Holds no prompt text,
    no response text and no key: only what is needed to enforce the cost cap and to
    report usage."""

    __tablename__ = "llm_calls"
    __table_args__ = (
        Index("idx_llm_calls_created_at", "created_at"),
    )

    call_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
    )
    task: Mapped[str] = mapped_column(String(32), nullable=False)
    model_id: Mapped[str] = mapped_column(String(120), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    elapsed_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    estimated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
