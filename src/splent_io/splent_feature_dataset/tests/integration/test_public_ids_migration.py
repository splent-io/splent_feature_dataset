"""dataset0009_public_ids against the test database, up, down and up again.

The tables as dataset0008 left them, with what a migrated hub has: an original
with two versions, a dataset alone, one whose concept DOI is known, and two
rows whose origins run in a circle, as raw writes left some (A10-08). The
tables go back to what the models say when the test ends (legacy_tables).
"""

from datetime import timezone

import pytest
import sqlalchemy as sa
from splent_framework.db import db

from splent_io.splent_feature_dataset.public_ids import ALPHABET, PUBLIC_ID
from splent_io.splent_feature_dataset.tests.integration.test_lifecycle_migration import (
    CREATED,
)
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
AUTHORS = _load("dataset0007_authors.py")
CHECKS = _load("dataset0008_orcid_checks.py")
MIGRATION = _load("dataset0009_public_ids.py")
# The models write the columns of the revisions after it too.
DESCRIPTION_FORMAT = _load("dataset0010_description_format.py")
HIDDEN_AT = _load("dataset0013_hidden_at.py")


def _id(title):
    return _execute(
        "SELECT d.id FROM datasets d JOIN ds_meta_data m ON m.id = d.ds_meta_data_id "
        "WHERE m.title = :t",
        t=title,
    ).scalar()


def _rows():
    with db.engine.connect() as connection:
        return {
            row.title: dict(row._mapping)
            for row in connection.execute(
                sa.text(
                    "SELECT m.title, d.id, d.public_id, d.lineage_root_id, "
                    "d.concept_pid FROM datasets d "
                    "JOIN ds_meta_data m ON m.id = d.ds_meta_data_id"
                )
            )
        }


def _columns():
    return {c["name"]: c for c in sa.inspect(db.engine).get_columns("datasets")}


@pytest.fixture
def tables(legacy_tables):  # noqa: F811 - the fixture above
    """What dataset0008 left, with a migrated hub's kinds of lineages."""
    for table in (KEYS.TABLE, CHECKS.TABLE):
        _execute(f"DROP TABLE IF EXISTS `{table}`")
    for title in ("v1", "v2", "v3", "alone", "circle a", "circle b"):
        _insert(title, doi=f"10.5281/zenodo.{title.replace(' ', '')}")
    _execute(
        "UPDATE ds_meta_data SET dataset_concept_doi = '10.5281/zenodo.C' "
        "WHERE title IN ('v1', 'v2')"
    )
    with db.engine.begin() as connection:
        connection.execute(sa.text("SET FOREIGN_KEY_CHECKS=0"))
        for title, origin in (
            ("v2", "v1"),
            ("v3", "v2"),
            ("circle a", "circle b"),
            ("circle b", "circle a"),
        ):
            connection.execute(
                sa.text("UPDATE datasets SET dataset_origin_id = :o WHERE id = :i"),
                {"o": _id(origin), "i": _id(title)},
            )
        connection.execute(sa.text("SET FOREIGN_KEY_CHECKS=1"))
    for migration in (
        LIFECYCLE,
        PRIVATE_AUTHORSHIP,
        ORPHANS,
        NEUTRAL_PID,
        KEYS,
        AUTHORS,
        CHECKS,
    ):
        _run(migration, "upgrade")
    yield


def test_every_dataset_gets_a_public_id_of_its_creation(tables):
    _run(MIGRATION, "upgrade")

    rows = _rows()
    ids = [row["public_id"] for row in rows.values()]
    assert all(PUBLIC_ID.match(public_id) for public_id in ids)
    assert len(set(ids)) == len(ids)
    # Its first 48 bits are the milliseconds of created_at.
    first = rows["v1"]["public_id"]
    milliseconds = 0
    for char in first[:10]:
        milliseconds = milliseconds * 32 + ALPHABET.index(char)
    assert milliseconds == int(CREATED.replace(tzinfo=timezone.utc).timestamp() * 1000)
    assert _columns()["public_id"]["nullable"] is False
    with pytest.raises(sa.exc.IntegrityError):
        _execute(
            "UPDATE datasets SET public_id = :p WHERE id = :i",
            p=first,
            i=rows["v2"]["id"],
        )


def test_each_lineage_has_its_root(tables):
    _run(MIGRATION, "upgrade")

    rows = _rows()
    root = rows["v1"]["id"]
    assert [rows[t]["lineage_root_id"] for t in ("v1", "v2", "v3")] == [root] * 3
    assert rows["alone"]["lineage_root_id"] == rows["alone"]["id"]
    # Origins in a circle: each is its own root.
    for title in ("circle a", "circle b"):
        assert rows[title]["lineage_root_id"] == rows[title]["id"]


def test_the_concept_comes_from_the_metadata(tables):
    _run(MIGRATION, "upgrade")

    rows = _rows()
    assert rows["v1"]["concept_pid"] == rows["v2"]["concept_pid"] == "10.5281/zenodo.C"
    assert rows["v3"]["concept_pid"] is None
    assert (
        _execute(
            "SELECT collation_name FROM information_schema.columns "
            "WHERE table_schema = DATABASE() AND table_name = 'datasets' "
            "AND column_name = 'concept_pid'"
        ).scalar()
        == "utf8mb4_bin"
    )


def test_the_downgrade_drops_them_and_the_upgrade_mints_again(tables):
    _run(MIGRATION, "upgrade")
    before = _rows()["v1"]["public_id"]

    _run(MIGRATION, "downgrade")
    assert not set(MIGRATION.NEW_COLUMNS) & set(_columns())

    _run(MIGRATION, "upgrade")
    after = _rows()
    assert after["v1"]["public_id"] != before
    assert after["v3"]["lineage_root_id"] == after["v1"]["id"]


def test_the_models_write_what_the_migration_made(tables, test_app):
    """A dataset the models insert gets its public id and its root: its own
    for an original, its origin's for a version."""
    from splent_io.splent_feature_dataset.models import DataSet, DSMetaData

    _run(MIGRATION, "upgrade")
    _run(DESCRIPTION_FORMAT, "upgrade")
    _run(HIDDEN_AT, "upgrade")
    meta = DSMetaData(title="by the models", description="d")
    db.session.add(meta)
    db.session.flush()
    original = DataSet(user_id=_owner(), ds_meta_data_id=meta.id)
    db.session.add(original)
    db.session.flush()
    meta2 = DSMetaData(title="its version", description="d")
    db.session.add(meta2)
    db.session.flush()
    version = DataSet(
        user_id=_owner(),
        ds_meta_data_id=meta2.id,
        dataset_origin_id=_id("v2"),
        dataset_version=3,
    )
    db.session.add(version)
    db.session.commit()

    assert PUBLIC_ID.match(original.public_id)
    assert original.lineage_root_id == original.id
    assert version.lineage_root_id == _rows()["v1"]["id"]
