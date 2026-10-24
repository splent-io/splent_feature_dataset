"""The Idempotency-Key of API v1 (PB-2)

Revision ID: dataset0006_idempotency_keys
Revises: dataset0005_neutral_pid
Create Date: 2026-10-24 18:30:00.000000

What an API client sent with an Idempotency-Key and what the hub answered,
so the same call sent again gets the same answer instead of a second draft
or a second DOI (idempotency.py). A row lives a day; the downgrade drops
them, and with them only the memory of calls already answered.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "dataset0006_idempotency_keys"
down_revision = "dataset0005_neutral_pid"
branch_labels = None
depends_on = None

TABLE = "dataset_idempotency_key"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_body", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user.id"],
            name="fk_dataset_idempotency_key_user_id_user",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "key", name="uq_dataset_idempotency_key_user_key"
        ),
    )


def downgrade():
    op.drop_table(TABLE)
