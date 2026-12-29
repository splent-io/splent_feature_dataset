import os

import pytest

from splent_framework.fixtures.fixtures import *  # noqa: F401,F403

PASSWORD = "secret-123456"


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "uvl_layer: needs a hub with the UVL layer (flamapy, factlabel), "
        "skipped on a hub of plain files",
    )
    config.addinivalue_line(
        "markers",
        "dois: needs a hub whose providers mint DOIs, skipped on one that "
        "mints identifiers of its own",
    )
    config.addinivalue_line(
        "markers",
        "api_v1: needs API v1, which apikeys or dataset_api bring, skipped on "
        "a hub with neither",
    )


@pytest.fixture(autouse=True)
def _the_hub_it_needs(request, test_app):
    """A test of the UVL upload, or of what a DOI says, runs on the hubs that
    have one. The suite runs in every product that loads dataset, and a hub
    of plain files (filehub) refuses a UVL model by design."""
    if request.node.get_closest_marker("api_v1") is not None and not any(
        rule.rule == "/api/v1/datasets/upload" for rule in test_app.url_map.iter_rules()
    ):
        pytest.skip("this hub has no API v1")
    needs_uvl = request.node.get_closest_marker("uvl_layer") is not None
    needs_dois = request.node.get_closest_marker("dois") is not None
    if not (needs_uvl or needs_dois):
        return
    from splent_io.splent_feature_dataset.publication import mints_dois
    from splent_io.splent_feature_dataset.stacked import optional

    with test_app.app_context():
        if needs_uvl and optional("FlamapyService") is None:
            pytest.skip("this hub has no UVL layer")
        if needs_dois and not mints_dois():
            pytest.skip("this hub mints no DOIs")


@pytest.fixture(autouse=True)
def _a_store_of_its_own(tmp_path, monkeypatch):
    """Every test keeps its files under tmp_path. The test app is the
    product's, with the product's protected uploads, and the tests that did
    not point them elsewhere wrote into the store of the dev app, whose ids
    the test database repeats: a dataset deleted here sent the dev app's
    files of the same id to the trash."""
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "uploads"))


@pytest.fixture(autouse=True)
def _an_open_hub(test_app, monkeypatch):
    """Every test publishes on a hub whose policy is open and that is not
    paused, whatever the product says (a product may be curated): the tests of the
    policy say otherwise themselves (policy.py)."""
    monkeypatch.setitem(test_app.config, "DATASET_PUBLISH_POLICY", "open")
    monkeypatch.setitem(test_app.config, "DATASET_PUBLISH_PAUSED", False)


@pytest.fixture(autouse=True)
def _no_look_at_orcid_org(test_app, monkeypatch):
    """Nothing asks orcid.org whether an iD exists while the tests run
    (DATASET_ORCID_CHECK_URL empty): the tests of the look set it
    themselves, and answer for orcid.org."""
    monkeypatch.setitem(test_app.config, "DATASET_ORCID_CHECK_URL", "")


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

    ``doi=None`` gives a local (unsynchronized) dataset. One with a DOI has
    deposition 42 at its provider, ``provider`` (zenodo by default).
    """
    from splent_framework.db import db

    from splent_io.splent_feature_dataset.models import (
        Author,
        DataSet,
        DSMetaData,
        PublicationType,
    )

    def _make(
        user,
        doi="10.1234/test1",
        title="Test dataset",
        origin=None,
        provider=None,
        **meta,
    ):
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
        # Its owner's own credit: a credit of someone else would ask for
        # the declaration of the co-authors (credits.py).
        db.session.add(
            Author(
                name="Ada Lovelace",
                affiliation="Analytical Engine",
                orcid="0000-0002-1825-0097",
                ds_meta_data_id=ds_meta.id,
                user_id=user.id,
            )
        )
        # ``provider`` binds a published one to a provider of the test
        # (providers.py): without it, it is zenodo's, as every row from
        # before the providers is (models.LEGACY_PROVIDER).
        dataset = DataSet(
            user_id=user.id,
            ds_meta_data_id=ds_meta.id,
            feature_model_count=2,
            dataset_origin_id=origin.id if origin else None,
            dataset_version=(origin.dataset_version + 1) if origin else 1,
            provider=provider,
        )
        db.session.add(dataset)
        db.session.commit()
        return dataset

    return _make


@pytest.fixture
def cites(test_app):
    """The CitationService of the app, for the tests of what the landing
    asks of citation (its content negotiation, its signposting, CT-1): they
    skip in an app without it, whose landing answers its page alone."""
    from splent_io.splent_feature_dataset.stacked import optional

    with test_app.app_context():
        service = optional("CitationService")
    if service is None:
        pytest.skip("the landing's FAIR descriptions are citation's")
    return service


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


@pytest.fixture
def provider(test_app, monkeypatch):
    """The test's publication provider (providers.FakeProvider), registered
    as "fake" and made the default; the app's providers are put back when
    the test ends."""
    from splent_io.splent_feature_dataset.publication import (
        EXTENSION,
        register_deposition_provider,
    )
    from splent_io.splent_feature_dataset.tests.providers import FakeProvider

    monkeypatch.setitem(
        test_app.extensions, EXTENSION, dict(test_app.extensions.get(EXTENSION, {}))
    )
    monkeypatch.setattr(
        test_app, "splent_services", dict(getattr(test_app, "splent_services", {}))
    )
    register_deposition_provider(test_app, FakeProvider)
    monkeypatch.setitem(test_app.config, "DATASET_PUBLICATION_PROVIDER", "fake")
    FakeProvider.reset()
    return FakeProvider


@pytest.fixture
def reviewer(test_app, monkeypatch):
    """The test's publication reviewer (providers.FakeReviewer), the app's
    only one while the test runs; the app's is put back when it ends. Who
    it trusts and who reviews are its ``trusted`` and ``reviewers``, ids of
    accounts."""
    from splent_io.splent_feature_dataset.policy import (
        EXTENSION,
        register_publication_reviewer,
    )
    from splent_io.splent_feature_dataset.tests.providers import FakeReviewer

    monkeypatch.setitem(test_app.extensions, EXTENSION, None)
    monkeypatch.setattr(
        test_app, "splent_services", dict(getattr(test_app, "splent_services", {}))
    )
    register_publication_reviewer(test_app, FakeReviewer)
    FakeReviewer.reset()
    return FakeReviewer


@pytest.fixture
def no_reviewer(test_app, monkeypatch):
    """A hub with no reviewer at all, whatever the product installs."""
    from splent_io.splent_feature_dataset.policy import EXTENSION

    monkeypatch.setitem(test_app.extensions, EXTENSION, None)


@pytest.fixture
def takes_any_file(test_app, monkeypatch):
    """A hub that takes a file of any kind (hubfile's generic type), so a
    test that sends one is about what it tests, whatever file types the app
    registers: uvl's on a hub of UVL models, none in a neutral app."""
    monkeypatch.setitem(test_app.config, "HUBFILE_FILE_EXTENSIONS", ["*"])
