"""dataset0010_description_format against the test database, up, down and
up again (D21, DS-1).

The tables as dataset0009 left them, with the descriptions version 2.12
stored: TinyMCE's HTML, one with a script in it. The tables go back to what
the models say when the test ends (legacy_tables).
"""

import pytest
import sqlalchemy as sa
from splent_framework.db import db

from splent_io.splent_feature_dataset.tests.integration.test_lifecycle_migration import (
    MIGRATION as LIFECYCLE,
)
from splent_io.splent_feature_dataset.tests.integration.test_lifecycle_migration import (
    _execute,
    _insert,
    _load,
    _run,
    legacy_tables,  # noqa: F401 - the fixture, used by name
)

PRIVATE_AUTHORSHIP = _load("dataset0003_private_authorship.py")
ORPHANS = _load("dataset0004_orphan_metadata.py")
NEUTRAL_PID = _load("dataset0005_neutral_pid.py")
KEYS = _load("dataset0006_idempotency_keys.py")
AUTHORS = _load("dataset0007_authors.py")
CHECKS = _load("dataset0008_orcid_checks.py")
PUBLIC_IDS = _load("dataset0009_public_ids.py")
MIGRATION = _load("dataset0010_description_format.py")

TINYMCE = (
    '<p>Some <strong>models</strong> and <a href="https://example.org">a link</a></p>'
)
HOSTILE = '<p>Kept</p><script>alert(1)</script><p onclick="x()">words</p>'


def _set(title, description):
    _execute(
        "UPDATE ds_meta_data SET description = :d WHERE title = :t",
        d=description,
        t=title,
    )


def _rows():
    with db.engine.connect() as connection:
        return {
            row.title: dict(row._mapping)
            for row in connection.execute(sa.text("SELECT * FROM ds_meta_data"))
        }


def _columns():
    return {c["name"]: c for c in sa.inspect(db.engine).get_columns("ds_meta_data")}


@pytest.fixture
def tables(legacy_tables):  # noqa: F811 - the fixture above
    """What dataset0009 left, with 2.12's descriptions."""
    for table in (KEYS.TABLE, CHECKS.TABLE):
        _execute(f"DROP TABLE IF EXISTS `{table}`")
    for title in ("tinymce", "hostile", "plain"):
        _insert(title, doi=f"10.5281/zenodo.{title}")
    _set("tinymce", TINYMCE)
    _set("hostile", HOSTILE)
    _set("plain", "Just words")
    for migration in (
        LIFECYCLE,
        PRIVATE_AUTHORSHIP,
        ORPHANS,
        NEUTRAL_PID,
        KEYS,
        AUTHORS,
        CHECKS,
        PUBLIC_IDS,
    ):
        _run(migration, "upgrade")
    yield


def test_every_description_there_is_is_inherited_html(tables):
    _run(MIGRATION, "upgrade")

    rows = _rows()
    assert {row["description_format"] for row in rows.values()} == {"html_legacy"}
    column = _columns()["description_format"]
    assert column["nullable"] is False
    # A row written without the format, as the migration from 2.12 writes
    # them, is inherited HTML too.
    _execute(
        "INSERT INTO ds_meta_data (title, description, metadata_synced) "
        "VALUES ('written by the migrator', '<p>2.12</p>', 1)"
    )
    assert _rows()["written by the migrator"]["description_format"] == "html_legacy"


def test_the_descriptions_are_cleaned_again_and_keep_their_markup(tables):
    _run(MIGRATION, "upgrade")

    rows = _rows()
    assert rows["tinymce"]["description"] == TINYMCE.replace(
        '">a link', '" rel="nofollow ugc noopener">a link'
    )
    assert rows["hostile"]["description"] == "<p>Kept</p><p>words</p>"
    assert rows["plain"]["description"] == "Just words"


def test_the_downgrade_writes_markdown_as_its_html_and_the_upgrade_comes_back(
    tables,
):
    _run(MIGRATION, "upgrade")
    _execute(
        "UPDATE ds_meta_data SET description = :d, description_format = 'markdown' "
        "WHERE title = 'plain'",
        d="Some **models**\n\n- one",
    )

    _run(MIGRATION, "downgrade")
    rows = _rows()
    assert "description_format" not in _columns()
    # What a release before 0.13.0 shows, as HTML.
    assert rows["plain"]["description"] == (
        "<p>Some <strong>models</strong></p>\n<ul>\n<li>one</li>\n</ul>"
    )
    assert rows["tinymce"]["description"].startswith("<p>Some <strong>models")

    _run(MIGRATION, "upgrade")
    assert _rows()["plain"]["description_format"] == "html_legacy"


def test_the_models_write_markdown(tables, test_app):
    from splent_io.splent_feature_dataset.models import DSMetaData

    _run(MIGRATION, "upgrade")
    meta = DSMetaData(title="by the models", description="**d**")
    db.session.add(meta)
    db.session.commit()

    assert _rows()["by the models"]["description_format"] == "markdown"
