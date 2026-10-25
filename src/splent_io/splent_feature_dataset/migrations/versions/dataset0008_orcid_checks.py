"""What orcid.org said of each ORCID iD credited (DL-5)

Revision ID: dataset0008_orcid_checks
Revises: dataset0007_authors
Create Date: 2026-10-25 10:30:00.000000

An iD is checked offline as it is credited, and whether orcid.org knows it
after the commit, in the background (authors.check_later): the answer is
kept here, by iD, so the edit form warns about an iD orcid.org does not
know and the same iD is not looked up again for a while. A cache: the
downgrade drops it, and the next credit looks the iDs up again.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "dataset0008_orcid_checks"
down_revision = "dataset0007_authors"
branch_labels = None
depends_on = None

TABLE = "dataset_orcid_check"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("orcid", sa.String(length=19), nullable=False),
        sa.Column("found", sa.Boolean(), nullable=True),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("orcid"),
    )


def downgrade():
    op.drop_table(TABLE)
