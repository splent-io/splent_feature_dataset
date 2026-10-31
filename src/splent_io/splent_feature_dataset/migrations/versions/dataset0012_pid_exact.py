"""The identifier a dataset was published under compares byte for byte (DM-15)

Revision ID: dataset0012_pid_exact
Revises: dataset0011_transfers_moved
Create Date: 2026-10-31 19:00:00.000000

datasets.pid took the database's collation, case and accent insensitive,
while concept_pid compares exactly (utf8mb4_bin). Two identifiers that
differ only in case are two identifiers; the lookup by a DOI, which is case
insensitive by its own rules, goes through ds_meta_data and is unchanged.
SQLite compares bytes already, so only MariaDB and MySQL change.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

# revision identifiers, used by Alembic.
revision = "dataset0012_pid_exact"
down_revision = "dataset0011_transfers_moved"
branch_labels = None
depends_on = None


def _is_mysql() -> bool:
    return op.get_bind().dialect.name in ("mysql", "mariadb")


def upgrade():
    if not _is_mysql():
        return
    op.alter_column(
        "datasets",
        "pid",
        existing_type=sa.String(255),
        type_=mysql.VARCHAR(255, charset="utf8mb4", collation="utf8mb4_bin"),
        existing_nullable=True,
    )


def downgrade():
    if not _is_mysql():
        return
    op.alter_column(
        "datasets",
        "pid",
        existing_type=mysql.VARCHAR(255, charset="utf8mb4", collation="utf8mb4_bin"),
        type_=mysql.VARCHAR(255, charset="utf8mb4", collation="utf8mb4_unicode_ci"),
        existing_nullable=True,
    )
