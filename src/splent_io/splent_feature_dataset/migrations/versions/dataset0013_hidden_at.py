"""A dataset its owner took out of the listings

Revision ID: dataset0013_hidden_at
Revises: dataset0012_pid_exact
Create Date: 2026-11-02 14:00:00.000000

datasets.hidden_at says since when. Anyone with its address still reads it, so
it says nothing about who may, which is the status's and the visibility's.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "dataset0013_hidden_at"
down_revision = "dataset0012_pid_exact"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("datasets") as batch_op:
        batch_op.add_column(sa.Column("hidden_at", sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table("datasets") as batch_op:
        batch_op.drop_column("hidden_at")
