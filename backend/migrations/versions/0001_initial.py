"""initial schema

Revision ID: 0001
Revises:
Create Date: 2025-01-01 00:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _id():
    return sa.Column("id", sa.Integer(), primary_key=True)


def upgrade() -> None:
    op.create_table(
        "projects", _id(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("source_ref", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("monitor_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("monitor_interval_hours", sa.Integer(), nullable=False, server_default="24"),
        sa.Column("next_monitor_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("source_type", "source_ref", name="uq_project_source"),
    )
    op.create_table(
        "packages", _id(),
        sa.Column("ecosystem", sa.String(10), nullable=False),
        sa.Column("normalized_name", sa.String(300), nullable=False),
        sa.Column("display_name", sa.String(300), nullable=False),
        sa.Column("latest_version", sa.String(100)),
        sa.Column("description", sa.Text()),
        sa.Column("repo_url", sa.String(500)),
        sa.Column("signals", sa.JSON()),
        sa.Column("health", sa.JSON()),
        sa.Column("dvi", sa.Integer()),
        sa.Column("classification", sa.String(20)),
        sa.Column("confidence", sa.Integer()),
        sa.Column("deterioration_level", sa.String(10)),
        sa.Column("fetched_at", sa.DateTime()),
        sa.Column("fetch_error", sa.Text()),
        sa.UniqueConstraint("ecosystem", "normalized_name", name="uq_package_identity"),
    )
    op.create_index("ix_packages_classification", "packages", ["classification"])
    op.create_index("ix_packages_dvi", "packages", ["dvi"])
    op.create_table(
        "health_snapshots", _id(),
        sa.Column("package_id", sa.Integer(), sa.ForeignKey("packages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("observed_at", sa.DateTime(), nullable=False),
        sa.Column("dvi", sa.Integer(), nullable=False),
        sa.Column("classification", sa.String(20), nullable=False),
        sa.Column("confidence", sa.Integer(), nullable=False),
        sa.Column("deterioration_level", sa.String(10), nullable=False),
        sa.Column("components", sa.JSON()),
        sa.Column("model_version", sa.String(20), nullable=False),
    )
    op.create_index("ix_snapshot_package_observed", "health_snapshots", ["package_id", "observed_at"])
    op.create_table(
        "vulnerabilities", _id(),
        sa.Column("osv_id", sa.String(100), nullable=False, unique=True),
        sa.Column("data", sa.JSON()),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "scans", _id(),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("stage", sa.String(30)),
        sa.Column("progress_done", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("progress_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime()),
        sa.Column("finished_at", sa.DateTime()),
        sa.Column("error", sa.Text()),
        sa.Column("warnings", sa.JSON()),
        sa.Column("manifests", sa.JSON()),
        sa.Column("input", sa.JSON()),
        sa.Column("summary", sa.JSON()),
    )
    op.create_index("ix_scans_project", "scans", ["project_id"])
    op.create_index("ix_scans_status", "scans", ["status"])
    op.create_table(
        "project_dependencies", _id(),
        sa.Column("scan_id", sa.Integer(), sa.ForeignKey("scans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("package_id", sa.Integer(), sa.ForeignKey("packages.id", ondelete="SET NULL")),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("ecosystem", sa.String(10), nullable=False),
        sa.Column("constraint", sa.String(300)),
        sa.Column("resolved_version", sa.String(100)),
        sa.Column("dep_type", sa.String(10), nullable=False, server_default="prod"),
        sa.Column("source_files", sa.JSON()),
        sa.Column("direct", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("depth", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("blast_radius", sa.Integer()),
        sa.Column("skipped_reason", sa.String(30)),
    )
    op.create_index("ix_dep_scan", "project_dependencies", ["scan_id"])
    op.create_index("ix_dep_project", "project_dependencies", ["project_id"])
    op.create_table(
        "dependency_edges", _id(),
        sa.Column("scan_id", sa.Integer(), sa.ForeignKey("scans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_package_id", sa.Integer(), sa.ForeignKey("packages.id", ondelete="CASCADE")),
        sa.Column("child_package_id", sa.Integer(), sa.ForeignKey("packages.id", ondelete="CASCADE"), nullable=False),
    )
    op.create_index("ix_edge_scan", "dependency_edges", ["scan_id"])
    op.create_table(
        "notifications", _id(),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("package_id", sa.Integer(), sa.ForeignKey("packages.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("read", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_notification_project", "notifications", ["project_id"])
    op.create_table(
        "alternative_cache", _id(),
        sa.Column("package_id", sa.Integer(), sa.ForeignKey("packages.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("items", sa.JSON()),
        sa.Column("computed_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    for t in ("alternative_cache", "notifications", "dependency_edges", "project_dependencies", "scans",
              "vulnerabilities", "health_snapshots", "packages", "projects"):
        op.drop_table(t)
