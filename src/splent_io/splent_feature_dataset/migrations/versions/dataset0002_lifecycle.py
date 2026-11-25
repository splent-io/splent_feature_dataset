"""The lifecycle of a dataset (DL-1)

Revision ID: dataset0002_lifecycle
Revises: 7e2d3e88f41c
Create Date: 2026-10-24 10:00:00.000000

Whether a dataset was published was read off its DOI. The datasets table
now says it: ``status`` and ``visibility``, the record at the publisher
(``publisher_record_id``, neutral, Zenodo's deposition id today),
``published_at`` and ``updated_at``, and what a withdrawal records (DL-2).

The state of each row is derived from the columns it had, the rule
models.state_from_metadata applies to rows inserted without one:

    DOI, metadata in sync         published
    DOI, metadata not in sync     sync_pending
    a deposition and no DOI       failed (a publication that did not end)
    neither                       draft

and the visibility is anonymous where dataset_anonymous is 1. published_at
takes created_at, the date the API has always given as the publication
date; a migrator from version 2.12 takes the real one from Zenodo.

The downgrade writes the state back into those columns. A withdrawn dataset
has no shape there (it would read as published, and be served again), so
the downgrade refuses while there is one.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "dataset0002_lifecycle"
down_revision = "7e2d3e88f41c"
branch_labels = None
depends_on = None

TABLE = "datasets"
STATUS_INDEX = "ix_datasets_status"
WITHDRAWN_BY_FK = "fk_datasets_withdrawn_by_id_user"

NEW_COLUMNS = (
    "updated_at",
    "status",
    "visibility",
    "publisher_record_id",
    "published_at",
    "withdrawn_at",
    "withdrawal_reason",
    "withdrawal_note",
    "withdrawn_by_id",
)


class LifecycleNotReversible(RuntimeError):
    """The downgrade met a state the old columns cannot hold."""


def upgrade():
    op.add_column(TABLE, sa.Column("updated_at", sa.DateTime(), nullable=True))
    op.add_column(
        TABLE,
        sa.Column(
            "status", sa.String(length=20), nullable=False, server_default="draft"
        ),
    )
    op.add_column(
        TABLE,
        sa.Column(
            "visibility",
            sa.String(length=32),
            nullable=False,
            server_default="public",
        ),
    )
    op.add_column(
        TABLE, sa.Column("publisher_record_id", sa.String(length=255), nullable=True)
    )
    op.add_column(TABLE, sa.Column("published_at", sa.DateTime(), nullable=True))
    op.add_column(TABLE, sa.Column("withdrawn_at", sa.DateTime(), nullable=True))
    op.add_column(
        TABLE, sa.Column("withdrawal_reason", sa.String(length=32), nullable=True)
    )
    op.add_column(
        TABLE, sa.Column("withdrawal_note", sa.String(length=500), nullable=True)
    )
    op.add_column(TABLE, sa.Column("withdrawn_by_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        WITHDRAWN_BY_FK,
        TABLE,
        "user",
        ["withdrawn_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(STATUS_INDEX, TABLE, ["status"], unique=False)

    op.execute(
        """
        UPDATE datasets d
        JOIN ds_meta_data m ON m.id = d.ds_meta_data_id
        SET d.status = CASE
                WHEN m.dataset_doi IS NOT NULL AND m.dataset_doi <> ''
                     AND m.metadata_synced = 0 THEN 'sync_pending'
                WHEN m.dataset_doi IS NOT NULL AND m.dataset_doi <> ''
                     THEN 'published'
                WHEN m.deposition_id IS NOT NULL THEN 'failed'
                ELSE 'draft'
            END,
            d.visibility = CASE
                WHEN m.dataset_anonymous = 1 THEN 'anonymous'
                ELSE 'public'
            END,
            d.publisher_record_id = CAST(m.deposition_id AS CHAR),
            d.published_at = CASE
                WHEN m.dataset_doi IS NOT NULL AND m.dataset_doi <> ''
                     THEN d.created_at
            END
        """
    )
    op.execute("UPDATE datasets SET updated_at = created_at")
    op.alter_column(TABLE, "updated_at", existing_type=sa.DateTime(), nullable=False)


def downgrade():
    connection = op.get_bind()
    withdrawn = (
        connection.execute(
            sa.text("SELECT id FROM datasets WHERE status = 'withdrawn' ORDER BY id")
        )
        .scalars()
        .all()
    )
    if withdrawn:
        raise LifecycleNotReversible(
            "Datasets "
            + ", ".join(str(i) for i in withdrawn)
            + " are withdrawn, and before this revision a withdrawn dataset "
            "would read as published and be served again. Purge them, or "
            "keep this revision."
        )

    # What the old columns can hold goes back into them: the anonymity,
    # whether the metadata is in step with the publisher, and the
    # deposition of a publication.
    op.execute(
        """
        UPDATE ds_meta_data m
        JOIN datasets d ON d.ds_meta_data_id = m.id
        SET m.dataset_anonymous = (d.visibility = 'anonymous'),
            m.metadata_synced = CASE
                WHEN d.status = 'sync_pending' THEN 0
                WHEN d.status = 'published' THEN 1
                ELSE m.metadata_synced
            END,
            m.deposition_id = COALESCE(
                m.deposition_id,
                CASE WHEN d.publisher_record_id REGEXP '^[0-9]+$'
                     THEN CAST(d.publisher_record_id AS UNSIGNED) END
            )
        """
    )

    op.drop_index(STATUS_INDEX, table_name=TABLE)
    op.drop_constraint(WITHDRAWN_BY_FK, TABLE, type_="foreignkey")
    for column in reversed(NEW_COLUMNS):
        op.drop_column(TABLE, column)
