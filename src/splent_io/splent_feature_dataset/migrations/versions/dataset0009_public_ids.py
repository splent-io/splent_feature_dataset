"""The public id of a dataset, its lineage's root and its concept (CO-5, D6,
CT-4, DL-9)

Revision ID: dataset0009_public_ids
Revises: dataset0008_orcid_checks
Create Date: 2026-10-25 14:00:00.000000

datasets:

- public_id, a ULID (public_ids.py) for /records/<public_id>/: the time of
  each row's created_at and 80 random bits, unique and NOT NULL. The
  sequential id stays, for the addresses of version 2.12 (D6);
- lineage_root_id, the first version of each lineage, its own id for an
  original, found by walking dataset_origin_id up; a row whose origins run
  in a circle is its own root. Indexed, with no foreign key: an original
  names itself, and the key would refuse its deletion, while
  dataset_origin_id already keeps a root from going under its versions;
- concept_pid, the lineage's identifier in the scheme of pid, from
  ds_meta_data's dataset_concept_doi where there is one, compared byte for
  byte (utf8mb4_bin, DM-15). Indexed.

The downgrade drops them. The public ids are not kept anywhere else: an
upgrade after a downgrade mints others, and the /records/ addresses given
out before lead nowhere.
"""

import secrets
from datetime import timezone

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

# revision identifiers, used by Alembic.
revision = "dataset0009_public_ids"
down_revision = "dataset0008_orcid_checks"
branch_labels = None
depends_on = None

TABLE = "datasets"
UNIQUE_PUBLIC_ID = "uq_datasets_public_id"
INDEXES = {
    "ix_datasets_lineage_root_id": ["lineage_root_id"],
    "ix_datasets_concept_pid": ["concept_pid"],
}
NEW_COLUMNS = ("public_id", "lineage_root_id", "concept_pid")

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

EXACT_255 = sa.String(255).with_variant(
    mysql.VARCHAR(255, charset="utf8mb4", collation="utf8mb4_bin"), "mysql", "mariadb"
)


def _public_id(created_at) -> str:
    """public_ids.new_public_id, as it is today: a migration keeps its own
    copy of the rule it applies."""
    milliseconds = int(created_at.replace(tzinfo=timezone.utc).timestamp() * 1000)
    value = (milliseconds & (2**48 - 1)) << 80 | secrets.randbits(80)
    return "".join(ALPHABET[(value >> shift) & 31] for shift in range(125, -1, -5))


def _roots(origins: dict[int, int | None]) -> dict[int, int]:
    """The root of each row's lineage, by walking its origins up."""
    roots = {}
    for row_id in origins:
        seen, node = [row_id], origins[row_id]
        while node is not None and node in origins and node not in seen:
            seen.append(node)
            node = origins[node]
        if node is not None and node in seen:
            # Its origins run in a circle: it is its own root.
            roots[row_id] = row_id
        else:
            roots[row_id] = seen[-1]
    return roots


def upgrade():
    op.add_column(TABLE, sa.Column("public_id", sa.String(26), nullable=True))
    op.add_column(TABLE, sa.Column("lineage_root_id", sa.Integer(), nullable=True))
    op.add_column(TABLE, sa.Column("concept_pid", EXACT_255, nullable=True))

    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            "SELECT d.id, d.created_at, d.dataset_origin_id, m.dataset_concept_doi "
            f"FROM {TABLE} d LEFT JOIN ds_meta_data m ON m.id = d.ds_meta_data_id "
            "ORDER BY d.id"
        )
    ).all()
    roots = _roots({row.id: row.dataset_origin_id for row in rows})
    updates = [
        {
            "id": row.id,
            "public_id": _public_id(row.created_at),
            "root": roots[row.id],
            "concept": (row.dataset_concept_doi or "").strip() or None,
        }
        for row in rows
    ]
    if updates:
        connection.execute(
            sa.text(
                f"UPDATE {TABLE} SET public_id = :public_id, lineage_root_id = :root, "
                "concept_pid = :concept WHERE id = :id"
            ),
            updates,
        )

    op.alter_column(TABLE, "public_id", existing_type=sa.String(26), nullable=False)
    op.create_unique_constraint(UNIQUE_PUBLIC_ID, TABLE, ["public_id"])
    for name, columns in INDEXES.items():
        op.create_index(name, TABLE, columns)


def downgrade():
    for name in INDEXES:
        op.drop_index(name, table_name=TABLE)
    op.drop_constraint(UNIQUE_PUBLIC_ID, TABLE, type_="unique")
    for column in reversed(NEW_COLUMNS):
        op.drop_column(TABLE, column)
