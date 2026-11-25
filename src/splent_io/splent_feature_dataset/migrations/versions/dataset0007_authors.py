"""The authors of a dataset: their place, their names, their account, and
the declaration of the co-authors (DL-5, DL-6)

Revision ID: dataset0007_authors
Revises: dataset0006_idempotency_keys
Create Date: 2026-10-25 10:00:00.000000

author:

- the rows an edit of the authors left with no metadata (A10-04) go, and
  ds_meta_data_id becomes NOT NULL, deleted with its metadata (ON DELETE
  CASCADE);
- position, the author's place in the credit, from 0 in the order of the
  ids, the order the credit had;
- given_name and family_name, read off a name written "Family, Given",
  and empty for any other: a name is never split on a guess;
- user_id, the account the credit belongs to (ON DELETE SET NULL), empty:
  the forms and the API fill it in from now on, and the migration of
  version 2.12 links its credits by the ORCID their accounts signed in with;
- indexes on orcid, on user_id and on (ds_meta_data_id, position).

ds_meta_data: authors_declared_at and authors_declared_by_id (ON DELETE SET
NULL), the depositor's declaration that the co-authors know (D18), empty
for everything made before.

The downgrade drops them, and leaves the foreign key as 7e2d3e88f41c made
it, nullable and without a cascade. The rows the upgrade deleted had no
dataset to belong to, and do not come back.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "dataset0007_authors"
down_revision = "dataset0006_idempotency_keys"
branch_labels = None
depends_on = None

FK_META = "fk_author_ds_meta_data_id_ds_meta_data"
FK_USER = "fk_author_user_id_user"
FK_DECLARED = "fk_ds_meta_data_authors_declared_by_id_user"
INDEXES = {
    "ix_author_orcid": ["orcid"],
    "ix_author_user_id": ["user_id"],
    "ix_author_ds_meta_data_id_position": ["ds_meta_data_id", "position"],
}
AUTHOR_COLUMNS = ("position", "given_name", "family_name", "user_id")
META_COLUMNS = ("authors_declared_at", "authors_declared_by_id")


def _foreign_key(table, column):
    """The name of the foreign key on ``table``.``column``, which
    7e2d3e88f41c left to the database to name."""
    for key in sa.inspect(op.get_bind()).get_foreign_keys(table):
        if key["constrained_columns"] == [column]:
            return key["name"]
    return None


def _names(name):
    """(given, family) of a name written "Family, Given", else (None, None),
    as authors.names_of reads them."""
    family, comma, given = (name or "").partition(",")
    if not comma or "," in given or not family.strip() or not given.strip():
        return None, None
    return given.strip(), family.strip()


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text("DELETE FROM author WHERE ds_meta_data_id IS NULL"))

    existing = _foreign_key("author", "ds_meta_data_id")
    if existing:
        op.drop_constraint(existing, "author", type_="foreignkey")
    op.alter_column(
        "author", "ds_meta_data_id", existing_type=sa.Integer(), nullable=False
    )
    op.create_foreign_key(
        FK_META,
        "author",
        "ds_meta_data",
        ["ds_meta_data_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.add_column(
        "author",
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("author", sa.Column("given_name", sa.String(120), nullable=True))
    op.add_column("author", sa.Column("family_name", sa.String(120), nullable=True))
    op.add_column("author", sa.Column("user_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        FK_USER, "author", "user", ["user_id"], ["id"], ondelete="SET NULL"
    )
    for name, columns in INDEXES.items():
        op.create_index(name, "author", columns)

    rows = connection.execute(
        sa.text("SELECT id, ds_meta_data_id, name FROM author ORDER BY id")
    ).all()
    places = {}
    updates = []
    for row in rows:
        position = places.get(row.ds_meta_data_id, 0)
        places[row.ds_meta_data_id] = position + 1
        given, family = _names(row.name)
        updates.append(
            {"id": row.id, "position": position, "given": given, "family": family}
        )
    if updates:
        connection.execute(
            sa.text(
                "UPDATE author SET position = :position, given_name = :given, "
                "family_name = :family WHERE id = :id"
            ),
            updates,
        )

    op.add_column(
        "ds_meta_data", sa.Column("authors_declared_at", sa.DateTime(), nullable=True)
    )
    op.add_column(
        "ds_meta_data",
        sa.Column("authors_declared_by_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        FK_DECLARED,
        "ds_meta_data",
        "user",
        ["authors_declared_by_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade():
    op.drop_constraint(FK_DECLARED, "ds_meta_data", type_="foreignkey")
    for column in META_COLUMNS:
        op.drop_column("ds_meta_data", column)

    # A foreign key goes before the index it stands on.
    op.drop_constraint(FK_USER, "author", type_="foreignkey")
    op.drop_constraint(FK_META, "author", type_="foreignkey")
    for name in INDEXES:
        op.drop_index(name, table_name="author")
    for column in AUTHOR_COLUMNS:
        op.drop_column("author", column)
    op.alter_column(
        "author", "ds_meta_data_id", existing_type=sa.Integer(), nullable=True
    )
    op.create_foreign_key(None, "author", "ds_meta_data", ["ds_meta_data_id"], ["id"])
