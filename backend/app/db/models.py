"""SQLAlchemy 2 models. Datetimes are stored as UTC and always returned tz-aware."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, List, Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Stores naive UTC, returns tz-aware UTC (SQLite drops tzinfo)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: Optional[datetime], dialect: Dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: Optional[datetime], dialect: Dialect):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class Base(DeclarativeBase):
    pass


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("source_type", "source_ref", name="uq_project_source"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    source_type: Mapped[str] = mapped_column(String(20))  # github | upload
    source_ref: Mapped[str] = mapped_column(String(500))  # canonical repo URL, or "upload:<uuid>"
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    monitor_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    monitor_interval_hours: Mapped[int] = mapped_column(Integer, default=24)
    next_monitor_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)


class Package(Base):
    __tablename__ = "packages"
    __table_args__ = (
        UniqueConstraint("ecosystem", "normalized_name", name="uq_package_identity"),
        Index("ix_packages_classification", "classification"),
        Index("ix_packages_dvi", "dvi"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ecosystem: Mapped[str] = mapped_column(String(10))
    normalized_name: Mapped[str] = mapped_column(String(300))
    display_name: Mapped[str] = mapped_column(String(300))
    latest_version: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    repo_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    signals: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    health: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    dvi: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    classification: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    confidence: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    deterioration_level: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    fetched_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)
    fetch_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class HealthSnapshot(Base):
    __tablename__ = "health_snapshots"
    __table_args__ = (Index("ix_snapshot_package_observed", "package_id", "observed_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    package_id: Mapped[int] = mapped_column(ForeignKey("packages.id", ondelete="CASCADE"))
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    dvi: Mapped[int] = mapped_column(Integer)
    classification: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[int] = mapped_column(Integer)
    deterioration_level: Mapped[str] = mapped_column(String(10))
    components: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    model_version: Mapped[str] = mapped_column(String(20))


class Vulnerability(Base):
    """Cache of OSV advisory documents."""

    __tablename__ = "vulnerabilities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    osv_id: Mapped[str] = mapped_column(String(100), unique=True)
    data: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Scan(Base):
    __tablename__ = "scans"
    __table_args__ = (Index("ix_scans_project", "project_id"), Index("ix_scans_status", "status"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(30), default="queued")
    stage: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    progress_done: Mapped[int] = mapped_column(Integer, default=0)
    progress_total: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    started_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    warnings: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    manifests: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    input: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    # Per-scan health summary used for diffs/history:
    # {"overall_dvi": int|None, "packages": {"<eco>:<name>": SnapshotSummary-as-dict}}
    summary: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)


class ProjectDependency(Base):
    __tablename__ = "project_dependencies"
    __table_args__ = (Index("ix_dep_scan", "scan_id"), Index("ix_dep_project", "project_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scan_id: Mapped[int] = mapped_column(ForeignKey("scans.id", ondelete="CASCADE"))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    package_id: Mapped[Optional[int]] = mapped_column(ForeignKey("packages.id", ondelete="SET NULL"), nullable=True)
    name: Mapped[str] = mapped_column(String(300))
    ecosystem: Mapped[str] = mapped_column(String(10))
    constraint: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    resolved_version: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    dep_type: Mapped[str] = mapped_column(String(10), default="prod")
    source_files: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    direct: Mapped[bool] = mapped_column(Boolean, default=True)
    depth: Mapped[int] = mapped_column(Integer, default=1)
    blast_radius: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    skipped_reason: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    # Health at ``resolved_version`` when the scan ran. ``Package`` holds the health of the latest version.
    # NULL on scans made before migration 0002.
    dvi: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    classification: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    confidence: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    deterioration_level: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    vulns: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    # True: resolved_version came from a lock file. False: it is the newest version the constraint allows.
    locked: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)


class DependencyEdge(Base):
    __tablename__ = "dependency_edges"
    __table_args__ = (Index("ix_edge_scan", "scan_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scan_id: Mapped[int] = mapped_column(ForeignKey("scans.id", ondelete="CASCADE"))
    parent_package_id: Mapped[Optional[int]] = mapped_column(ForeignKey("packages.id", ondelete="CASCADE"), nullable=True)
    child_package_id: Mapped[int] = mapped_column(ForeignKey("packages.id", ondelete="CASCADE"))


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notification_project", "project_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    package_id: Mapped[Optional[int]] = mapped_column(ForeignKey("packages.id", ondelete="SET NULL"), nullable=True)
    kind: Mapped[str] = mapped_column(String(30))
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    read: Mapped[bool] = mapped_column(Boolean, default=False)


class AlternativeCache(Base):
    __tablename__ = "alternative_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    package_id: Mapped[int] = mapped_column(ForeignKey("packages.id", ondelete="CASCADE"), unique=True)
    items: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
