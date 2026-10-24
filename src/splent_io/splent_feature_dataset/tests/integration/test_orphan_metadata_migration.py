"""dataset0004_orphan_metadata against the test database.

Metadata a deletion left behind, with and without a DOI, next to a dataset
that is there, on the tables as dataset0003 left them.
"""

import pytest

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
MIGRATION = _load("dataset0004_orphan_metadata.py")


def _orphan(title, doi=None):
    metrics_id = _execute(
        "INSERT INTO ds_metrics (number_of_models, number_of_features) VALUES (0, 0)"
    ).lastrowid
    meta_id = _execute(
        "INSERT INTO ds_meta_data (title, description, dataset_doi, metadata_synced, "
        "ds_metrics_id) VALUES (:title, 'd', :doi, 1, :metrics)",
        title=title,
        doi=doi,
        metrics=metrics_id,
    ).lastrowid
    _execute(
        "INSERT INTO author (name, ds_meta_data_id) VALUES ('Ada', :meta)",
        meta=meta_id,
    )
    return meta_id, metrics_id


def _count(sql, **params):
    return _execute(sql, **params).scalar()


@pytest.fixture
def tables(legacy_tables):  # noqa: F811 - the fixture above
    _insert("kept draft")
    _run(LIFECYCLE, "upgrade")
    _run(PRIVATE_AUTHORSHIP, "upgrade")
    yield


def test_the_orphans_without_a_doi_go_and_the_rest_stay(tables):
    gone, gone_metrics = _orphan("left by a deletion")
    with_doi, _ = _orphan("left with its DOI", doi="10.5281/zenodo.9")

    _run(MIGRATION, "upgrade")

    assert _count("SELECT COUNT(*) FROM ds_meta_data WHERE id = :i", i=gone) == 0
    assert _count("SELECT COUNT(*) FROM author WHERE ds_meta_data_id = :i", i=gone) == 0
    assert _count("SELECT COUNT(*) FROM ds_metrics WHERE id = :i", i=gone_metrics) == 0
    assert _count("SELECT COUNT(*) FROM ds_meta_data WHERE id = :i", i=with_doi) == 1
    assert _count("SELECT COUNT(*) FROM ds_meta_data WHERE title = 'kept draft'") == 1


def test_nothing_to_clean_is_nothing_done(tables):
    _run(MIGRATION, "upgrade")
    _run(MIGRATION, "downgrade")

    assert _count("SELECT COUNT(*) FROM ds_meta_data") == 1
