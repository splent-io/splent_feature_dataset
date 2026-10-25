"""dataset0011_transfers_handed_over against the test database (DL-17).

The tables as 7e2d3e88f41c left them (legacy_tables), and the transfer
table in three states: empty, holding an offer, and taken over by
dataset_transfer (a column of its own). The upgrade drops the first alone,
and the downgrade makes it again as 7e2d3e88f41c did.
"""

import sqlalchemy as sa
from splent_framework.db import db

from splent_io.splent_feature_dataset.tests.integration.test_lifecycle_migration import (
    _execute,
    _insert,
    _load,
    _owner,
    _run,
    legacy_tables,  # noqa: F401 - the fixture, used by name
)

MIGRATION = _load("dataset0011_transfers_handed_over.py")


def _tables():
    return set(sa.inspect(db.engine).get_table_names())


def _columns():
    return {c["name"] for c in sa.inspect(db.engine).get_columns(MIGRATION.TABLE)}


def _offer():
    _insert("offered", doi="10.5281/zenodo.1", deposition_id=1)
    dataset_id = _execute("SELECT id FROM datasets ORDER BY id LIMIT 1").scalar()
    _execute(
        "INSERT INTO dataset_transfer_request (dataset_id, from_user_id, "
        "to_user_id, status, created_at) "
        "VALUES (:dataset, :user, :user, 'PENDING', '2026-01-01')",
        dataset=dataset_id,
        user=_owner(),
    )


def test_an_empty_table_goes_and_comes_back_as_it_was(legacy_tables):  # noqa: F811
    _run(MIGRATION, "upgrade")

    assert MIGRATION.TABLE not in _tables()

    _run(MIGRATION, "downgrade")

    assert _columns() == MIGRATION.COLUMNS
    indexes = {i["name"] for i in sa.inspect(db.engine).get_indexes(MIGRATION.TABLE)}
    assert {
        "ix_dataset_transfer_request_dataset_id",
        "ix_dataset_transfer_request_from_user_id",
        "ix_dataset_transfer_request_to_user_id",
    } <= indexes


def test_a_table_with_offers_stays_for_dataset_transfer(legacy_tables):  # noqa: F811
    _offer()

    _run(MIGRATION, "upgrade")

    assert MIGRATION.TABLE in _tables()
    assert _execute("SELECT COUNT(*) FROM dataset_transfer_request").scalar() == 1


def test_a_table_dataset_transfer_took_over_stays(legacy_tables):  # noqa: F811
    _execute(
        "ALTER TABLE dataset_transfer_request ADD COLUMN pending_key VARCHAR(64) NULL"
    )

    _run(MIGRATION, "upgrade")
    _run(MIGRATION, "downgrade")

    assert "pending_key" in _columns()
