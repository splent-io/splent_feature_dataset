"""The private authorship of an anonymous dataset (DS-3)

Revision ID: dataset0003_private_authorship
Revises: dataset0002_lifecycle
Create Date: 2026-10-24 12:00:00.000000

An anonymous dataset kept its authors as Author rows, and every output had
to remember not to read them. They move to ds_meta_data.private_authors, a
JSON list of {name, affiliation, orcid} in the order the rows had, which no
output reads; DSMetaData.reveal_authors moves them back when the dataset
names them. The downgrade turns the list into Author rows again.
"""

import json

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "dataset0003_private_authorship"
down_revision = "dataset0002_lifecycle"
branch_labels = None
depends_on = None

TABLE = "ds_meta_data"
COLUMN = "private_authors"


def upgrade():
    op.add_column(TABLE, sa.Column(COLUMN, sa.JSON(), nullable=True))

    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            "SELECT a.id, a.ds_meta_data_id, a.name, a.affiliation, a.orcid "
            "FROM author a JOIN ds_meta_data m ON m.id = a.ds_meta_data_id "
            "WHERE m.dataset_anonymous = 1 ORDER BY a.ds_meta_data_id, a.id"
        )
    ).all()
    concealed = {}
    for row in rows:
        concealed.setdefault(row.ds_meta_data_id, []).append(
            {"name": row.name, "affiliation": row.affiliation, "orcid": row.orcid}
        )
    for meta_id, authors in concealed.items():
        connection.execute(
            sa.text(f"UPDATE {TABLE} SET {COLUMN} = :authors WHERE id = :id"),
            {"authors": json.dumps(authors), "id": meta_id},
        )
    if rows:
        connection.execute(
            sa.text("DELETE FROM author WHERE id IN :ids").bindparams(
                sa.bindparam("ids", expanding=True)
            ),
            {"ids": [row.id for row in rows]},
        )


def downgrade():
    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            f"SELECT id, {COLUMN} FROM {TABLE} WHERE {COLUMN} IS NOT NULL ORDER BY id"
        )
    ).all()
    for row in rows:
        value = row[1]
        authors = json.loads(value) if isinstance(value, (str, bytes)) else value
        for author in authors or []:
            connection.execute(
                sa.text(
                    "INSERT INTO author (name, affiliation, orcid, ds_meta_data_id) "
                    "VALUES (:name, :affiliation, :orcid, :meta)"
                ),
                {
                    "name": author.get("name"),
                    "affiliation": author.get("affiliation"),
                    "orcid": author.get("orcid"),
                    "meta": row[0],
                },
            )
    op.drop_column(TABLE, COLUMN)
