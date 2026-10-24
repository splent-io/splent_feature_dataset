"""The identifier of a dataset, whatever its scheme (F5-3)

Revision ID: dataset0005_neutral_pid
Revises: dataset0004_orphan_metadata
Create Date: 2026-10-24 18:00:00.000000

A published dataset was identified by its DOI, in ds_meta_data, and its
record at Zenodo by the deposition id next to it. The provider is now one
of several (publication.py), so the datasets table says which one it
reached (``provider``) and what it was published under (``pid`` and
``pid_scheme``), next to ``publisher_record_id``, which dataset0002 added.
``publication_error`` keeps why the last publication did not end.

Every row there is was published on Zenodo, if at all, the only provider
uvlhub had: a DOI becomes the pid, with scheme "doi", and a row with a DOI
or a deposition is zenodo's. ds_meta_data keeps its DOI, which the /doi
landings and API v1 read.

The downgrade drops the columns: the DOIs are still in ds_meta_data. A
dataset published under an identifier that is no DOI (local_publication's)
has no shape there (it would read as a draft while it is public), so the
downgrade refuses while there is one.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "dataset0005_neutral_pid"
down_revision = "dataset0004_orphan_metadata"
branch_labels = None
depends_on = None

TABLE = "datasets"
PID_INDEX = "ix_datasets_pid"

NEW_COLUMNS = ("provider", "pid", "pid_scheme", "publication_error")


class NeutralPidNotReversible(RuntimeError):
    """The downgrade met an identifier the old columns cannot hold."""


def upgrade():
    op.add_column(TABLE, sa.Column("provider", sa.String(length=32), nullable=True))
    op.add_column(TABLE, sa.Column("pid", sa.String(length=255), nullable=True))
    op.add_column(TABLE, sa.Column("pid_scheme", sa.String(length=16), nullable=True))
    op.add_column(TABLE, sa.Column("publication_error", sa.JSON(), nullable=True))
    op.create_index(PID_INDEX, TABLE, ["pid"], unique=False)

    op.execute(
        """
        UPDATE datasets d
        JOIN ds_meta_data m ON m.id = d.ds_meta_data_id
        SET d.pid = CASE
                WHEN m.dataset_doi IS NOT NULL AND m.dataset_doi <> ''
                     THEN m.dataset_doi
            END,
            d.pid_scheme = CASE
                WHEN m.dataset_doi IS NOT NULL AND m.dataset_doi <> ''
                     THEN 'doi'
            END,
            d.provider = CASE
                WHEN (m.dataset_doi IS NOT NULL AND m.dataset_doi <> '')
                     OR m.deposition_id IS NOT NULL
                     OR d.publisher_record_id IS NOT NULL THEN 'zenodo'
            END
        """
    )


def downgrade():
    connection = op.get_bind()
    local = (
        connection.execute(
            sa.text(
                "SELECT id FROM datasets WHERE pid IS NOT NULL "
                "AND pid_scheme <> 'doi' ORDER BY id"
            )
        )
        .scalars()
        .all()
    )
    if local:
        raise NeutralPidNotReversible(
            "Datasets "
            + ", ".join(str(i) for i in local)
            + " are published under an identifier that is no DOI, and before "
            "this revision they would read as drafts while they are public. "
            "Keep this revision."
        )

    # A DOI that only the new column holds goes back to where the landings
    # read it.
    op.execute(
        """
        UPDATE ds_meta_data m
        JOIN datasets d ON d.ds_meta_data_id = m.id
        SET m.dataset_doi = d.pid
        WHERE d.pid_scheme = 'doi'
          AND (m.dataset_doi IS NULL OR m.dataset_doi = '')
        """
    )
    op.drop_index(PID_INDEX, table_name=TABLE)
    for column in reversed(NEW_COLUMNS):
        op.drop_column(TABLE, column)
