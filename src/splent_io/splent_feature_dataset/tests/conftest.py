import os

import pytest

from splent_framework.fixtures.fixtures import *  # noqa: F401,F403

PASSWORD = "secret-123456"


@pytest.fixture(autouse=True)
def _a_store_of_its_own(tmp_path, monkeypatch):
    """Every test keeps its files under tmp_path. The test app is the
    product's, with the product's protected uploads, and the tests that did
    not point them elsewhere wrote into the store of the dev app, whose ids
    the test database repeats: a dataset deleted here sent the dev app's
    files of the same id to the trash."""
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "uploads"))


@pytest.fixture
def make_user():
    """Create an active user (call inside an app context)."""
    from splent_io.splent_feature_auth.repositories import UserRepository

    def _make(email="ada@example.com"):
        return UserRepository().create(email=email, password=PASSWORD, active=True)

    return _make


@pytest.fixture
def make_dataset():
    """Create a dataset with its metadata and authors (call inside an app context).

    ``doi=None`` gives a local (unsynchronized) dataset.
    """
    from splent_framework.db import db

    from splent_io.splent_feature_dataset.models import (
        Author,
        DataSet,
        DSMetaData,
        PublicationType,
    )

    def _make(user, doi="10.1234/test1", title="Test dataset", origin=None, **meta):
        ds_meta = DSMetaData(
            title=title,
            description=meta.pop("description", "<p>A <b>test</b> dataset</p>"),
            publication_type=meta.pop(
                "publication_type", PublicationType.JOURNAL_ARTICLE
            ),
            dataset_doi=doi,
            tags=meta.pop("tags", "uvl, test"),
            deposition_id=meta.pop("deposition_id", 42 if doi else None),
            **meta,
        )
        db.session.add(ds_meta)
        db.session.flush()
        db.session.add(
            Author(
                name="Ada Lovelace",
                affiliation="Analytical Engine",
                orcid="0000-0002-1825-0097",
                ds_meta_data_id=ds_meta.id,
            )
        )
        dataset = DataSet(
            user_id=user.id,
            ds_meta_data_id=ds_meta.id,
            feature_model_count=2,
            dataset_origin_id=origin.id if origin else None,
            dataset_version=(origin.dataset_version + 1) if origin else 1,
        )
        db.session.add(dataset)
        db.session.commit()
        return dataset

    return _make


@pytest.fixture
def login(test_client):
    """Sign the test client in with email and password."""

    def _login(email="ada@example.com"):
        test_client.post("/login", data={"email": email, "password": PASSWORD})

    return _login


@pytest.fixture
def storage(tmp_path, monkeypatch, test_app):
    """Point the hub's storage (PROTECTED_UPLOADS_DIR, and HUBFILE_STORAGE_ROOT
    whatever the product sets it to) and the temp folders (UPLOADS_DIR) at
    tmp_path."""
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "uploads"))
    monkeypatch.setitem(
        test_app.config, "HUBFILE_STORAGE_ROOT", str(tmp_path / "protected" / "hubfile")
    )
    return tmp_path


@pytest.fixture
def store(storage):
    """The store under tmp_path, as a folder."""
    return storage / "protected" / "hubfile"


@pytest.fixture
def store_file(storage):
    """Store a file as a file of ``dataset``, through hubfile's service (the
    service locator's, so the tests name no feature above this one), and
    commit (call inside an app context). The domain features process it
    after the commit, unless the test patches their tasks."""

    def _store(dataset, name="m.uvl", content="features\n    Root\n", directory=""):
        from splent_framework.db import db
        from splent_framework.services.service_locator import service_proxy

        folder = storage / "sources"
        os.makedirs(folder, exist_ok=True)
        path = folder / name
        path.write_text(content)
        hubfile = service_proxy("HubfileService").create_from_file(
            dataset.id, str(path), directory_path=directory
        )
        db.session.commit()
        return hubfile

    return _store


#: A model every check of a UVL model takes.
VALID_UVL = (
    "features\n"
    "    Pizza\n"
    "        mandatory\n"
    "            Dough\n"
    "        optional\n"
    "            Cheese\n"
    "constraints\n"
    "    Cheese => Dough\n"
)


@pytest.fixture
def stage(storage):
    """Stage files in a new upload of ``user`` through hubfile's uploads (the
    service locator's), one part each, and commit (call inside an app
    context). Answers the upload's id and its parts, what the form sends."""

    def _stage(user, files=None):
        from splent_framework.db import db
        from splent_framework.services.service_locator import service_proxy

        uploads = service_proxy("UploadSessionService")
        upload = uploads.open(user)
        parts = []
        for index, (name, content) in enumerate(
            (files or {"model.uvl": VALID_UVL}).items()
        ):
            part = f"part{index}"
            data = content if isinstance(content, bytes) else content.encode()
            uploads.stage_bytes(upload, part, name, data)
            parts.append(part)
        db.session.commit()
        return upload.id, parts

    return _stage
