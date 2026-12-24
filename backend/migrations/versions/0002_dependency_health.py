"""health of the version each project really uses

A package's vulnerabilities depend on its version, so two projects on different versions of one package need
different scores. The columns are nullable: scans made before this revision fall back to the package's score.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-24 00:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_COLUMNS = (("dvi", sa.Integer()), ("classification", sa.String(20)), ("confidence", sa.Integer()),
            ("deterioration_level", sa.String(10)), ("vulns", sa.JSON()), ("locked", sa.Boolean()))


def upgrade() -> None:
    for name, type_ in _COLUMNS:
        op.add_column("project_dependencies", sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("project_dependencies") as t:
        for name, _ in reversed(_COLUMNS):
            t.drop_column(name)
