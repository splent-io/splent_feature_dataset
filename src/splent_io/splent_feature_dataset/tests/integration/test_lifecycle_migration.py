"""dataset0002_lifecycle against the test database, up, down and up again.

Each test rebuilds the dataset tables as 7e2d3e88f41c left them (a DOI
for a published dataset, and nothing else to say so), fills them, and runs
the migration's upgrade and downgrade on them the way Alembic does. The
tables go back to what the models say when the test ends.
"""

import importlib.util
from datetime import datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from splent_framework.db import db
from splent_framework.fixtures.fixtures import _reset_db

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"
CREATED = datetime(2024, 5, 1, 12, 0, 0)
# The tables 7e2d3e88f41c creates, the ones it drops on its way down.
TABLES = (
    "ds_view_record",
    "ds_download_record",
    "dataset_transfer_request",
    "datasets",
    "author",
    "ds_meta_data",
    "ds_metrics",
    "doi_mapping",
)


def _load(filename):
    spec = importlib.util.spec_from_file_location(
        f"{filename[:-3]}_under_test", VERSIONS / filename
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIRST = _load("7e2d3e88f41c_splent_feature_dataset.py")
MIGRATION = _load("dataset0002_lifecycle.py")


def _run(module, step):
    # The ORM session lets go of the tables first, or MariaDB makes the
    # ALTER wait for it.
    db.session.remove()
    with db.engine.connect() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            getattr(module, step)()
        connection.commit()


def _columns():
    return {c["name"] for c in sa.inspect(db.engine).get_columns("datasets")}


def _execute(sql, **params):
    with db.engine.begin() as connection:
        return connection.execute(sa.text(sql), params)


def _rows():
    with db.engine.connect() as connection:
        return {
            row.title: dict(row._mapping)
            for row in connection.execute(
                sa.text(
                    "SELECT m.title, m.dataset_doi, m.deposition_id, "
                    "m.metadata_synced, m.dataset_anonymous, d.* "
                    "FROM datasets d JOIN ds_meta_data m ON m.id = d.ds_meta_data_id"
                )
            )
        }


def _insert(title, doi=None, deposition_id=None, synced=True, anonymous=False):
    meta_id = _execute(
        "INSERT INTO ds_meta_data (title, description, dataset_doi, "
        "deposition_id, metadata_synced, dataset_anonymous) "
        "VALUES (:title, 'd', :doi, :deposition, :synced, :anonymous)",
        title=title,
        doi=doi,
        deposition=deposition_id,
        synced=synced,
        anonymous=anonymous,
    ).lastrowid
    _execute(
        "INSERT INTO datasets (user_id, ds_meta_data_id, created_at, "
        "feature_model_count, dataset_version) "
        "VALUES (:user, :meta, :created, 0, 1)",
        user=_owner(),
        meta=meta_id,
        created=CREATED,
    )


def _owner():
    return _execute("SELECT id FROM `user` ORDER BY id LIMIT 1").scalar()


@pytest.fixture
def legacy_tables(test_app):
    """The dataset tables as 7e2d3e88f41c left them, empty, with an owner."""
    with test_app.app_context():
        _reset_db()
        db.session.remove()
        with db.engine.begin() as connection:
            # Other features' tables point at them.
            connection.execute(sa.text("SET FOREIGN_KEY_CHECKS=0"))
            # dataset_transfer_request is there only in a product with
            # dataset_transfer, whose model it is since dataset 0.14.0.
            for table in TABLES:
                connection.execute(sa.text(f"DROP TABLE IF EXISTS `{table}`"))
            connection.execute(sa.text("SET FOREIGN_KEY_CHECKS=1"))
        _run(FIRST, "upgrade")
        from splent_io.splent_feature_auth.repositories import UserRepository

        UserRepository().create(email="ada@example.com", password="x", active=True)
        db.session.remove()
        yield
        _reset_db()


def _fill():
    _insert("published", doi="10.5281/zenodo.1", deposition_id=1)
    _insert("out of sync", doi="10.5281/zenodo.2", deposition_id=2, synced=False)
    _insert("anonymous", doi="10.5281/zenodo.3", deposition_id=3, anonymous=True)
    _insert("half way", deposition_id=4)
    _insert("draft")
    _insert("anonymous draft", anonymous=True)


def test_the_upgrade_derives_the_state_from_the_old_columns(legacy_tables):
    _fill()

    _run(MIGRATION, "upgrade")

    assert set(MIGRATION.NEW_COLUMNS) <= _columns()
    rows = _rows()
    assert {title: row["status"] for title, row in rows.items()} == {
        "published": "published",
        "out of sync": "sync_pending",
        "anonymous": "published",
        "half way": "failed",
        "draft": "draft",
        "anonymous draft": "draft",
    }
    assert {title: row["visibility"] for title, row in rows.items()} == {
        "published": "public",
        "out of sync": "public",
        "anonymous": "anonymous",
        "half way": "public",
        "draft": "public",
        "anonymous draft": "anonymous",
    }
    assert rows["published"]["publisher_record_id"] == "1"
    assert rows["half way"]["publisher_record_id"] == "4"
    assert rows["draft"]["publisher_record_id"] is None
    assert rows["published"]["published_at"] == CREATED
    assert rows["half way"]["published_at"] is None
    assert {row["updated_at"] for row in rows.values()} == {CREATED}


def test_the_upgrade_agrees_with_the_rule_for_rows_inserted_without_a_state(
    legacy_tables,
):
    """models.state_from_metadata is the same rule, for the rows code
    inserts without one."""
    from splent_io.splent_feature_dataset.models import state_from_metadata

    _fill()
    _run(MIGRATION, "upgrade")

    for row in _rows().values():
        status, visibility = state_from_metadata(
            row["dataset_doi"],
            bool(row["metadata_synced"]),
            row["deposition_id"],
            bool(row["dataset_anonymous"]),
        )
        assert (status.value, visibility.value) == (row["status"], row["visibility"])


def test_the_state_has_an_index_and_the_withdrawer_lets_go_of_an_account(
    legacy_tables,
):
    _run(MIGRATION, "upgrade")

    inspector = sa.inspect(db.engine)
    indexes = {i["name"]: i["column_names"] for i in inspector.get_indexes("datasets")}
    assert indexes[MIGRATION.STATUS_INDEX] == ["status"]
    [fk] = [
        fk
        for fk in inspector.get_foreign_keys("datasets")
        if fk["constrained_columns"] == ["withdrawn_by_id"]
    ]
    assert fk["referred_table"] == "user"
    assert fk["options"].get("ondelete") == "SET NULL"


def test_the_downgrade_writes_the_state_back_and_the_upgrade_comes_again(
    legacy_tables,
):
    _fill()
    _run(MIGRATION, "upgrade")
    # What changed under the lifecycle: a draft became anonymous, a
    # published dataset fell out of sync, another publication failed after
    # its deposition, with the old columns not told.
    _execute(
        "UPDATE datasets d JOIN ds_meta_data m ON m.id = d.ds_meta_data_id "
        "SET d.visibility = 'anonymous' WHERE m.title = 'draft'"
    )
    _execute(
        "UPDATE datasets d JOIN ds_meta_data m ON m.id = d.ds_meta_data_id "
        "SET d.status = 'sync_pending' WHERE m.title = 'published'"
    )

    _run(MIGRATION, "downgrade")

    assert not set(MIGRATION.NEW_COLUMNS) & _columns()
    rows = _rows()
    assert bool(rows["draft"]["dataset_anonymous"]) is True
    assert bool(rows["published"]["metadata_synced"]) is False
    assert bool(rows["out of sync"]["metadata_synced"]) is False
    assert rows["half way"]["deposition_id"] == 4
    assert len(rows) == 6

    _run(MIGRATION, "upgrade")
    again = _rows()
    assert again["draft"]["visibility"] == "anonymous"
    assert again["published"]["status"] == "sync_pending"
    assert again["half way"]["status"] == "failed"


def test_the_downgrade_refuses_while_a_dataset_is_withdrawn(legacy_tables):
    _fill()
    _run(MIGRATION, "upgrade")
    _execute(
        "UPDATE datasets d JOIN ds_meta_data m ON m.id = d.ds_meta_data_id "
        "SET d.status = 'withdrawn' WHERE m.title = 'published'"
    )

    with pytest.raises(MIGRATION.LifecycleNotReversible) as err:
        _run(MIGRATION, "downgrade")

    assert "withdrawn" in str(err.value)
    assert "status" in _columns()
