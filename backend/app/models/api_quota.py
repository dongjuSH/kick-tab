from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, Integer, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ApiQuotaDay(Base):
    """Shared API-Football budget per UTC day and bucket (migration 0026). `used` is the
    budget reserved for requests, raised to the provider's own count when that is higher."""

    __tablename__ = "api_quota_days"
    __table_args__ = (
        CheckConstraint(
            "bucket IN ('total', 'live', 'scheduled', 'view', 'backfill')", name="bucket_allowed"
        ),
        CheckConstraint(
            "used >= 0 AND denied_cap >= 0 AND denied_line >= 0 "
            "AND (provider_used IS NULL OR provider_used >= 0)",
            name="counts_non_negative",
        ),
    )

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    bucket: Mapped[str] = mapped_column(Text, primary_key=True)
    used: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    denied_cap: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    denied_line: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    first_denied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_used: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ApiSendPace(Base):
    """The earliest time the next API-Football request may leave, shared by every process."""

    __tablename__ = "api_send_pace"
    __table_args__ = (CheckConstraint("provider = 'api_football'", name="provider"),)

    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
