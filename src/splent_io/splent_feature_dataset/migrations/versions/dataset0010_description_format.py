"""The format of a dataset's description: Markdown, or the HTML version 2.12
stored (D21, DS-1)

Revision ID: dataset0010_description_format
Revises: dataset0009_public_ids
Create Date: 2026-10-25 18:00:00.000000

ds_meta_data.description_format, NOT NULL: html_legacy for every row there
is, and the default of a row written without it (the migration from 2.12
loads its descriptions so), markdown for those the models write. The
descriptions there are cleaned again, with the allowlist they are shown
with today (descriptions.py), and the search index takes them once explore
reindexes.

The downgrade writes each Markdown description as the HTML it renders to,
cleaned, which is what a release before 0.13.0 shows, and drops the column.
What the cleaning took out does not come back.
"""

import nh3
import sqlalchemy as sa
from alembic import op
from markdown_it import MarkdownIt

# revision identifiers, used by Alembic.
revision = "dataset0010_description_format"
down_revision = "dataset0009_public_ids"
branch_labels = None
depends_on = None

TABLE = "ds_meta_data"
COLUMN = "description_format"
MARKDOWN = "markdown"
HTML_LEGACY = "html_legacy"

# descriptions.py's default allowlist, as it is today: a migration keeps its
# own copy of the rule it applies.
TAGS = {
    "p",
    "br",
    "hr",
    "h4",
    "h5",
    "h6",
    "blockquote",
    "pre",
    "ul",
    "ol",
    "li",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "a",
    "strong",
    "em",
    "b",
    "i",
    "u",
    "s",
    "del",
    "code",
}
ATTRIBUTES = {"a": {"href", "title"}, "ol": {"start"}}
DROPPED_WITH_CONTENT = {
    "script",
    "style",
    "iframe",
    "noscript",
    "template",
    "textarea",
    "title",
    "object",
}


def _clean(html: str) -> str:
    for _ in range(4):
        cleaned = nh3.clean(
            html,
            tags=TAGS,
            clean_content_tags=DROPPED_WITH_CONTENT,
            attributes=ATTRIBUTES,
            url_schemes={"http", "https", "mailto"},
            link_rel="nofollow ugc noopener",
            strip_comments=True,
        )
        if cleaned == html:
            return cleaned
        html = cleaned
    return nh3.clean(html, tags=set())


def _rendered(markdown: str) -> str:
    renderer = MarkdownIt("commonmark", {"html": True, "linkify": True}).enable(
        ["table", "strikethrough", "linkify"]
    )
    renderer.linkify.set({"fuzzy_link": False, "fuzzy_email": False})

    def demote(state):
        for token in state.tokens:
            if token.type in ("heading_open", "heading_close"):
                token.tag = f"h{min(int(token.tag[1]) + 3, 6)}"

    renderer.core.ruler.push("demote_headings", demote)
    return _clean(renderer.render(markdown))


def _rewrite(connection, rows, write):
    updates = [
        {"id": row.id, "description": new}
        for row in rows
        if (new := write(row.description or "")) != (row.description or "")
    ]
    if updates:
        connection.execute(
            sa.text(f"UPDATE {TABLE} SET description = :description WHERE id = :id"),
            updates,
        )


def upgrade():
    op.add_column(
        TABLE,
        sa.Column(
            COLUMN,
            sa.String(16),
            nullable=False,
            server_default=HTML_LEGACY,
        ),
    )
    connection = op.get_bind()
    rows = connection.execute(sa.text(f"SELECT id, description FROM {TABLE}")).all()
    _rewrite(connection, rows, lambda html: _clean(html).strip())


def downgrade():
    connection = op.get_bind()
    rows = connection.execute(
        sa.text(f"SELECT id, description FROM {TABLE} WHERE {COLUMN} = :markdown"),
        {"markdown": MARKDOWN},
    ).all()
    _rewrite(connection, rows, lambda markdown: _rendered(markdown).strip())
    op.drop_column(TABLE, COLUMN)
