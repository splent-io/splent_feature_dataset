"""dataset0007_authors and dataset0008_orcid_checks against the test database,
up, down and up again.

The tables as dataset0006 left them, with what a migrated hub has in them: authors
in the order of their ids, a name written "Family, Given" and others that
are not, and the rows an edit of the authors left with no metadata at all
(A10-04). The tables go back to what the models say when the test ends
(legacy_tables).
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
    _owner,
    _run,
    legacy_tables,  # noqa: F401 - the fixture, used by name
)

PRIVATE_AUTHORSHIP = _load("dataset0003_private_authorship.py")
ORPHANS = _load("dataset0004_orphan_metadata.py")
NEUTRAL_PID = _load("dataset0005_neutral_pid.py")
KEYS = _load("dataset0006_idempotency_keys.py")
MIGRATION = _load("dataset0007_authors.py")
CHECKS = _load("dataset0008_orcid_checks.py")


def _meta_id(title):
    return _execute("SELECT id FROM ds_meta_data WHERE title = :t", t=title).scalar()


def _author(name, title=None):
    _execute(
        "INSERT INTO author (name, ds_meta_data_id) VALUES (:name, :meta)",
        name=name,
        meta=_meta_id(title) if title else None,
    )


def _authors(title):
    return [
        tuple(row)
        for row in _execute(
            "SELECT name, position, given_name, family_name FROM author "
            "WHERE ds_meta_data_id = :m ORDER BY position",
            m=_meta_id(title),
        )
    ]


def _columns(table):
    return {c["name"]: c for c in sa.inspect(db.engine).get_columns(table)}


def _foreign_keys(table):
    return {key["name"]: key for key in sa.inspect(db.engine).get_foreign_keys(table)}


@pytest.fixture
def tables(legacy_tables):  # noqa: F811 - the fixture above
    """What dataset0006 left, with a migrated hub's kinds of authors."""
    for table in (KEYS.TABLE, CHECKS.TABLE):
        _execute(f"DROP TABLE IF EXISTS `{table}`")
    _insert("models", doi="10.5281/zenodo.1", deposition_id=1)
    _insert("other", doi="10.5281/zenodo.2", deposition_id=2)
    _author("Lovelace, Ada", "models")
    _author("Grace Hopper", "models")
    _author("Analytical Engine, Inc, Ltd", "models")
    _author("Turing, Alan", "other")
    # What an edit of the authors left behind: no metadata at all.
    _author("Lovelace, Ada")
    _author("Hopper, Grace")
    for migration in (LIFECYCLE, PRIVATE_AUTHORSHIP, ORPHANS, NEUTRAL_PID, KEYS):
        _run(migration, "upgrade")
    yield


def test_the_upgrade_places_the_authors_and_reads_their_names_apart(tables):
    _run(MIGRATION, "upgrade")

    assert _authors("models") == [
        ("Lovelace, Ada", 0, "Ada", "Lovelace"),
        ("Grace Hopper", 1, None, None),
        ("Analytical Engine, Inc, Ltd", 2, None, None),
    ]
    assert _authors("other") == [("Turing, Alan", 0, "Alan", "Turing")]


def test_the_upgrade_drops_the_authors_without_metadata_and_ties_them_to_it(tables):
    _run(MIGRATION, "upgrade")

    assert (
        _execute("SELECT COUNT(*) FROM author WHERE ds_meta_data_id IS NULL").scalar()
        == 0
    )
    assert _execute("SELECT COUNT(*) FROM author").scalar() == 4
    assert _columns("author")["ds_meta_data_id"]["nullable"] is False
    key = _foreign_keys("author")[MIGRATION.FK_META]
    assert key["referred_table"] == "ds_meta_data"
    assert key["options"].get("ondelete") == "CASCADE"
    # An author without metadata cannot be written any more.
    with pytest.raises(sa.exc.DBAPIError):
        _author("Nobody's")
    # And the metadata takes its authors with it.
    meta = _meta_id("other")
    _execute("DELETE FROM datasets WHERE ds_meta_data_id = :m", m=meta)
    _execute("DELETE FROM ds_meta_data WHERE id = :m", m=meta)
    assert _execute("SELECT COUNT(*) FROM author").scalar() == 3


def test_the_upgrade_adds_the_account_and_the_declaration(tables):
    _run(MIGRATION, "upgrade")

    assert {"position", "given_name", "family_name", "user_id"} <= set(
        _columns("author")
    )
    assert (
        _foreign_keys("author")[MIGRATION.FK_USER]["options"].get("ondelete")
        == "SET NULL"
    )
    indexes = {index["name"] for index in sa.inspect(db.engine).get_indexes("author")}
    assert set(MIGRATION.INDEXES) <= indexes
    assert set(MIGRATION.META_COLUMNS) <= set(_columns("ds_meta_data"))
    # Nobody declared anything for what was there.
    assert (
        _execute(
            "SELECT COUNT(*) FROM ds_meta_data WHERE authors_declared_at IS NOT NULL"
        ).scalar()
        == 0
    )
    # Nothing is linked to an account yet: the migrator of version 2.12 links
    # its credits by ORCID, and the forms the new ones.
    assert (
        _execute("SELECT COUNT(*) FROM author WHERE user_id IS NOT NULL").scalar() == 0
    )
    _execute("UPDATE author SET user_id = :u", u=_owner())


def test_the_downgrade_leaves_the_authors_as_dataset0006_had_them(tables):
    _run(MIGRATION, "upgrade")

    _run(MIGRATION, "downgrade")

    assert not {"position", "given_name", "family_name", "user_id"} & set(
        _columns("author")
    )
    assert not set(MIGRATION.META_COLUMNS) & set(_columns("ds_meta_data"))
    assert _columns("author")["ds_meta_data_id"]["nullable"] is True
    assert [
        row.name
        for row in _execute(
            "SELECT name FROM author WHERE ds_meta_data_id = :m ORDER BY id",
            m=_meta_id("models"),
        )
    ] == ["Lovelace, Ada", "Grace Hopper", "Analytical Engine, Inc, Ltd"]

    _run(MIGRATION, "upgrade")
    assert _authors("other") == [("Turing, Alan", 0, "Alan", "Turing")]


def test_the_orcid_checks_come_and_go(tables):
    _run(MIGRATION, "upgrade")

    _run(CHECKS, "upgrade")
    assert set(_columns(CHECKS.TABLE)) == {"orcid", "found", "checked_at"}
    _execute(
        f"INSERT INTO {CHECKS.TABLE} (orcid, found, checked_at) "
        "VALUES ('0000-0002-1825-0097', 1, NOW())"
    )

    _run(CHECKS, "downgrade")
    assert CHECKS.TABLE not in sa.inspect(db.engine).get_table_names()
    _run(CHECKS, "upgrade")
