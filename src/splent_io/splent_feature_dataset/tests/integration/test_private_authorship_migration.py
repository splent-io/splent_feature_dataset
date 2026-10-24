"""dataset0003_private_authorship against the test database, up and down.

The tables are rebuilt as dataset0002_lifecycle left them, with the authors
of an anonymous dataset as Author rows, and the migration runs on them the
way Alembic does. The tables go back to what the models say at the end.
"""

import json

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

MIGRATION = _load("dataset0003_private_authorship.py")


def _meta_id(title):
    return _execute("SELECT id FROM ds_meta_data WHERE title = :t", t=title).scalar()


def _author(title, name, affiliation=None, orcid=None):
    _execute(
        "INSERT INTO author (name, affiliation, orcid, ds_meta_data_id) "
        "VALUES (:name, :affiliation, :orcid, :meta)",
        name=name,
        affiliation=affiliation,
        orcid=orcid,
        meta=_meta_id(title),
    )


def _authors(title):
    return [
        row.name
        for row in _execute(
            "SELECT name FROM author WHERE ds_meta_data_id = :m ORDER BY id",
            m=_meta_id(title),
        )
    ]


def _private(title):
    value = _execute(
        "SELECT private_authors FROM ds_meta_data WHERE title = :t", t=title
    ).scalar()
    return json.loads(value) if isinstance(value, (str, bytes)) else value


@pytest.fixture
def lifecycle_tables(legacy_tables):  # noqa: F811 - the fixture above
    _insert("named", doi="10.5281/zenodo.1", deposition_id=1)
    _insert("anonymous", doi="10.5281/zenodo.2", deposition_id=2, anonymous=True)
    _author("named", "Ada Lovelace", "Analytical Engine", "0000-0002-1825-0097")
    _author("anonymous", "Grace Hopper", "Navy", None)
    _author("anonymous", "Alan Turing")
    _run(LIFECYCLE, "upgrade")
    yield


def test_the_authors_of_an_anonymous_dataset_move_to_its_private_authorship(
    lifecycle_tables,
):
    _run(MIGRATION, "upgrade")

    assert _authors("anonymous") == []
    assert _private("anonymous") == [
        {"name": "Grace Hopper", "affiliation": "Navy", "orcid": None},
        {"name": "Alan Turing", "affiliation": None, "orcid": None},
    ]
    assert _authors("named") == ["Ada Lovelace"]
    assert _private("named") is None


def test_the_downgrade_gives_them_back_as_authors(lifecycle_tables):
    _run(MIGRATION, "upgrade")

    _run(MIGRATION, "downgrade")

    columns = {c["name"] for c in sa.inspect(db.engine).get_columns("ds_meta_data")}
    assert MIGRATION.COLUMN not in columns
    assert _authors("anonymous") == ["Grace Hopper", "Alan Turing"]
    assert _authors("named") == ["Ada Lovelace"]
