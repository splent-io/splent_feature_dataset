"""dataset0005_neutral_pid and dataset0006_idempotency_keys against the test
database, up, down and up again.

The tables as dataset0004 left them (a DOI and a deposition in ds_meta_data,
the lifecycle on the dataset), filled with what a migrated hub has: published
records of Zenodo, one out of sync, a publication that stopped with its
deposition, drafts. The tables go back to what the models say when the test
ends (legacy_tables).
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
    _rows,
    _run,
    legacy_tables,  # noqa: F401 - the fixture, used by name
)

PRIVATE_AUTHORSHIP = _load("dataset0003_private_authorship.py")
ORPHANS = _load("dataset0004_orphan_metadata.py")
MIGRATION = _load("dataset0005_neutral_pid.py")
KEYS = _load("dataset0006_idempotency_keys.py")
AUTHORS = _load("dataset0007_authors.py")
CHECKS = _load("dataset0008_orcid_checks.py")
PUBLIC_IDS = _load("dataset0009_public_ids.py")
DESCRIPTION_FORMAT = _load("dataset0010_description_format.py")
HIDDEN_AT = _load("dataset0013_hidden_at.py")


def _columns():
    return {c["name"] for c in sa.inspect(db.engine).get_columns("datasets")}


@pytest.fixture
def tables(legacy_tables):  # noqa: F811 - the fixture above
    """What dataset0004 left, with a migrated hub's kinds of rows."""
    # The test database has the table the models declare; dataset0006 makes
    # it, so it goes first.
    for table in (KEYS.TABLE, CHECKS.TABLE):
        _execute(f"DROP TABLE IF EXISTS `{table}`")
    _insert("published", doi="10.5281/zenodo.1", deposition_id=1)
    _insert("out of sync", doi="10.5281/zenodo.2", deposition_id=2, synced=False)
    _insert("half way", deposition_id=4)
    _insert("draft")
    _run(LIFECYCLE, "upgrade")
    _run(PRIVATE_AUTHORSHIP, "upgrade")
    _run(ORPHANS, "upgrade")
    yield


def test_the_upgrade_names_each_dataset_by_what_it_was_published_under(tables):
    _run(MIGRATION, "upgrade")

    assert set(MIGRATION.NEW_COLUMNS) <= _columns()
    rows = _rows()
    assert {
        title: (row["pid"], row["pid_scheme"], row["provider"])
        for title, row in rows.items()
    } == {
        "published": ("10.5281/zenodo.1", "doi", "zenodo"),
        "out of sync": ("10.5281/zenodo.2", "doi", "zenodo"),
        # A Zenodo deposition that never got its DOI: zenodo's, no pid yet.
        "half way": (None, None, "zenodo"),
        "draft": (None, None, None),
    }
    # ds_meta_data keeps its DOI: the /doi landings and API v1 read it there.
    assert rows["published"]["dataset_doi"] == "10.5281/zenodo.1"
    assert rows["half way"]["publisher_record_id"] == "4"
    indexes = {
        index["name"]: index["column_names"]
        for index in sa.inspect(db.engine).get_indexes("datasets")
    }
    assert indexes[MIGRATION.PID_INDEX] == ["pid"]


def test_the_upgrade_agrees_with_the_rule_for_rows_inserted_without_a_state(
    tables, test_app
):
    """models._state_from_metadata gives a row the models insert without a
    state the same identifier, scheme and provider."""
    from splent_io.splent_feature_dataset.models import DataSet, DSMetaData

    _run(MIGRATION, "upgrade")
    _run(KEYS, "upgrade")
    # The models write the columns of the revisions after it too.
    _run(AUTHORS, "upgrade")
    _run(CHECKS, "upgrade")
    _run(PUBLIC_IDS, "upgrade")
    _run(DESCRIPTION_FORMAT, "upgrade")
    _run(HIDDEN_AT, "upgrade")
    meta = DSMetaData(title="by the models", description="d")
    meta.dataset_doi, meta.deposition_id = "10.5281/zenodo.7", 7
    db.session.add(meta)
    db.session.flush()
    dataset = DataSet(user_id=_owner(), ds_meta_data_id=meta.id)
    db.session.add(dataset)
    db.session.commit()

    by_migration = _rows()["published"]
    assert (dataset.pid_scheme, dataset.provider) == (
        by_migration["pid_scheme"],
        by_migration["provider"],
    )
    assert dataset.pid == "10.5281/zenodo.7"


def test_the_downgrade_drops_the_columns_and_the_dois_stay(tables):
    _run(MIGRATION, "upgrade")
    # A DOI only the new column holds goes back to where the landings read it.
    _execute("UPDATE ds_meta_data SET dataset_doi = NULL WHERE title = 'out of sync'")

    _run(MIGRATION, "downgrade")

    assert not set(MIGRATION.NEW_COLUMNS) & _columns()
    rows = _rows()
    assert rows["published"]["dataset_doi"] == "10.5281/zenodo.1"
    assert rows["out of sync"]["dataset_doi"] == "10.5281/zenodo.2"
    assert rows["half way"]["deposition_id"] == 4
    assert len(rows) == 4

    _run(MIGRATION, "upgrade")
    again = _rows()
    assert again["published"]["pid"] == "10.5281/zenodo.1"
    assert again["half way"]["provider"] == "zenodo"


def test_the_downgrade_refuses_while_a_dataset_has_an_identifier_of_its_own(tables):
    """One local_publication published has no DOI: before this revision it
    would read as a draft while it is public."""
    _run(MIGRATION, "upgrade")
    _execute(
        "UPDATE datasets d JOIN ds_meta_data m ON m.id = d.ds_meta_data_id "
        "SET d.pid = '01JBX0K3Q8ZV5N6W2D4H7T9R1C', d.pid_scheme = 'local', "
        "d.provider = 'local_publication', d.status = 'published' "
        "WHERE m.title = 'draft'"
    )

    with pytest.raises(MIGRATION.NeutralPidNotReversible) as refused:
        _run(MIGRATION, "downgrade")

    assert "no DOI" in str(refused.value)
    assert "pid" in _columns()


def test_the_idempotency_keys_get_a_table_of_their_own_and_lose_it(tables):
    _run(MIGRATION, "upgrade")

    _run(KEYS, "upgrade")
    inspector = sa.inspect(db.engine)
    assert KEYS.TABLE in inspector.get_table_names()
    [unique] = inspector.get_unique_constraints(KEYS.TABLE)
    assert unique["column_names"] == ["user_id", "key"]
    [fk] = inspector.get_foreign_keys(KEYS.TABLE)
    assert (fk["referred_table"], fk["options"].get("ondelete")) == ("user", "CASCADE")

    _run(KEYS, "downgrade")
    assert KEYS.TABLE not in sa.inspect(db.engine).get_table_names()
