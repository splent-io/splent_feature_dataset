"""Clean the metadata deletions left behind (DL-2)

Revision ID: dataset0004_orphan_metadata
Revises: dataset0003_private_authorship
Create Date: 2026-10-24 14:00:00.000000

Deleting a dataset left its metadata, its authors and its metrics behind,
until dataset 0.3.0 deleted them with it. The rows without a DOI were
drafts that nothing points at, and they go. The rows with one stay: their
DOI still resolves to this hub, where it answers 404, and whether each
becomes a tombstone is the migrator's decision (DM-4 of the migration plan
of uvlhub.io).

The downgrade leaves them gone: they answered nothing, and nothing pointed
at them.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "dataset0004_orphan_metadata"
down_revision = "dataset0003_private_authorship"
branch_labels = None
depends_on = None


def _expanding(sql, name):
    return sa.text(sql).bindparams(sa.bindparam(name, expanding=True))


def upgrade():
    connection = op.get_bind()
    orphans = connection.execute(
        sa.text(
            "SELECT m.id, m.ds_metrics_id FROM ds_meta_data m "
            "LEFT JOIN datasets d ON d.ds_meta_data_id = m.id "
            "WHERE d.id IS NULL AND (m.dataset_doi IS NULL OR m.dataset_doi = '')"
        )
    ).all()
    if not orphans:
        return
    meta_ids = [row.id for row in orphans]
    metrics_ids = [row.ds_metrics_id for row in orphans if row.ds_metrics_id]
    connection.execute(
        _expanding("DELETE FROM author WHERE ds_meta_data_id IN :ids", "ids"),
        {"ids": meta_ids},
    )
    connection.execute(
        _expanding("DELETE FROM ds_meta_data WHERE id IN :ids", "ids"),
        {"ids": meta_ids},
    )
    if metrics_ids:
        connection.execute(
            _expanding("DELETE FROM ds_metrics WHERE id IN :ids", "ids"),
            {"ids": metrics_ids},
        )


def downgrade():
    pass
