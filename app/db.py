"""Persistence for analysis results.

PostgreSQL in production (DATABASE_URL=postgresql+psycopg://...).
SQLite file for local development. Schema is portable (no PG-only types).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .schemas import AnalysisResult


class Base(DeclarativeBase):
    pass


class Analysis(Base):
    __tablename__ = "ai_analysis"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    source_image_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    original_filename: Mapped[str | None] = mapped_column(String(512), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="uncertain")
    confidence: Mapped[float] = mapped_column(default=0.0)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)  # validated AnalysisResult
    raw_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_parsed: Mapped[bool] = mapped_column(default=True)
    image_stored_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    review_status: Mapped[str] = mapped_column(String(16), default="pending")


class Database:
    def __init__(self, url: str) -> None:
        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        self.engine = create_engine(url, connect_args=connect_args, future=True)
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False, future=True)
        self.url = url

    def init(self) -> None:
        Base.metadata.create_all(self.engine)

    def session(self) -> Session:
        return self.SessionLocal()


def save_analysis(
    db: Database,
    *,
    result: AnalysisResult,
    raw_response: str | None,
    ai_parsed: bool,
    source_image_sha256: str | None,
    original_filename: str | None,
    model: str | None,
    image_stored_path: str | None,
) -> Analysis:
    rec = Analysis(
        id=str(uuid.uuid4()),
        source_image_sha256=source_image_sha256,
        original_filename=original_filename,
        model=model,
        status=result.accessibility_status,
        confidence=result.confidence,
        payload=result.model_dump(mode="json"),
        raw_response=raw_response,
        ai_parsed=ai_parsed,
        image_stored_path=image_stored_path,
        review_status="pending",
    )
    with db.session() as s:
        s.add(rec)
        s.commit()
        s.refresh(rec)
        return rec


def get_analysis(db: Database, analysis_id: str) -> Analysis | None:
    with db.session() as s:
        return s.execute(select(Analysis).where(Analysis.id == analysis_id)).scalar_one_or_none()
