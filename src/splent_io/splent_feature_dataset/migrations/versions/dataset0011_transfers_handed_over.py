"""The transfer offers leave dataset for dataset_transfer (DL-17)

Revision ID: dataset0011_transfers_handed_over
Revises: dataset0010_description_format
Create Date: 2026-10-25 21:00:00.000000

7e2d3e88f41c made dataset_transfer_request, and no model of this feature
reads it since 0.14.0: the offers, and the table, are
splent_feature_dataset_transfer's, whose first revision takes the table
over where it finds it and makes it where it does not.

So the upgrade drops the table only when nothing is lost and nobody else
has it: no offer in it, and only the columns 7e2d3e88f41c gave it (a column
of dataset_transfer's says that feature took it over already, whichever
feature migrated first). A table with offers stays, for dataset_transfer to
take over with them; until a product installs it, nothing reads them, and
an account that made or received one cannot be deleted.

The downgrade makes the table again, as 7e2d3e88f41c made it, when it is
not there, for a dataset before 0.14.0 to read; a table that is there,
dataset_transfer's or the one the upgrade kept, stays as it is.
"""

import logging

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "dataset0011_transfers_handed_over"
down_revision = "dataset0010_description_format"
branch_labels = None
depends_on = None

TABLE = "dataset_transfer_request"

#: What 7e2d3e88f41c gave the table.
COLUMNS = {
    "id",
    "dataset_id",
    "from_user_id",
    "to_user_id",
    "status",
    "message",
    "created_at",
    "resolved_at",
}

logger = logging.getLogger("alembic.runtime.migration")


def _has_table() -> bool:
    return sa.inspect(op.get_bind()).has_table(TABLE)


def _offers() -> int:
    query = sa.select(sa.func.count()).select_from(sa.table(TABLE))
    return op.get_bind().execute(query).scalar() or 0


def upgrade():
    if not _has_table():
        return
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}
    if columns != COLUMNS:
        # dataset_transfer has it already.
        return
    offers = _offers()
    if offers:
        logger.warning(
            "dataset0011: %s holds %s transfer offers, which this feature no "
            "longer reads, so it stays. splent_feature_dataset_transfer takes "
            "it over, with them, once the product installs it.",
            TABLE,
            offers,
        )
        return
    # Its indexes go with it: MariaDB keeps the one of the foreign key to
    # datasets, and refuses to drop it on its own (G14-034).
    op.drop_table(TABLE)


def downgrade():
    if _has_table():
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dataset_id", sa.Integer(), nullable=False),
        sa.Column("from_user_id", sa.Integer(), nullable=False),
        sa.Column("to_user_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "ACCEPTED",
                "DECLINED",
                "CANCELLED",
                name="datasettransferstatus",
            ),
            nullable=False,
        ),
        sa.Column("message", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["from_user_id"], ["user.id"]),
        sa.ForeignKeyConstraint(["to_user_id"], ["user.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("dataset_id", "from_user_id", "to_user_id"):
        op.create_index(op.f(f"ix_{TABLE}_{column}"), TABLE, [column], unique=False)
