"""DS-2 (P0): who may read a dataset.

Regression tests for 04-plancha-uvlhub3.md §4.4 DS-2. A draft is its
owner's, and an administrator's; a published dataset (one with a DOI) is
everyone's. Anyone else asking for a draft is told it does not exist (404).

The F0 patch, done here, covers the download and the REST API, which handed
any draft to anyone: /datasets/download/<id> checked nothing, and the API
listed and served other people's drafts. The rule lives in one place,
DataSet.can_be_read_by.

The single access policy, DatasetAccessPolicy on the framework's file access
with the states of DL-1, used by hubfile, flamapy, factlabel, explore and
statistics instead of their own copies of the rule, and /api/v1/me/datasets
for one's own drafts, are the rewrite of F5. Their tests are strict xfails:
they turn green, and fail as XPASS, the day F5 delivers them.
"""

import importlib
import os

import pytest

from splent_io.splent_feature_dataset.services import dataset_storage_dir

F5 = "DS-2 (F5): the single access policy is not built yet"


def _feature(name: str):
    """A module of a feature stacked on top, loaded by name (an import line
    naming it would read as dataset depending on it)."""
    return importlib.import_module(f"splent_io.splent_feature_{name}")


def _token(user, scopes=("read_dataset",)):
    from splent_io.splent_feature_apikeys.services import ApiTokenService

    _row, plaintext = ApiTokenService().mint(user, "test", list(scopes), 30)
    return plaintext


@pytest.fixture
def stored_draft(test_client, make_user, make_dataset, tmp_path, monkeypatch):
    """Ada's draft, with a model in its storage, and Grace, who is not Ada."""
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    with test_client.application.app_context():
        ada = make_user()
        grace = make_user("grace@example.com")
        draft = make_dataset(ada, doi=None, title="Ada's draft")
        folder = os.path.join(dataset_storage_dir(ada.id, draft.id), "uvl")
        os.makedirs(folder)
        with open(os.path.join(folder, "secret.uvl"), "w") as f:
            f.write("features\n    Secret")
        return {
            "draft_id": draft.id,
            "ada_token": _token(ada),
            "grace_token": _token(grace),
        }


# ── The download ─────────────────────────────────────────────────────────────


def test_a_stranger_cannot_download_a_draft(test_client, stored_draft):
    response = test_client.get(f"/datasets/download/{stored_draft['draft_id']}")

    assert response.status_code == 404


def test_another_account_cannot_download_a_draft(test_client, stored_draft, login):
    login("grace@example.com")

    response = test_client.get(f"/datasets/download/{stored_draft['draft_id']}")

    assert response.status_code == 404


def test_the_owner_downloads_their_draft(test_client, stored_draft, login):
    login()

    response = test_client.get(f"/datasets/download/{stored_draft['draft_id']}")

    assert response.status_code == 200
    assert response.mimetype == "application/zip"


def test_an_administrator_downloads_any_draft(test_client, stored_draft, login):
    from splent_framework.db import db
    from splent_io.splent_feature_auth.models import User

    with test_client.application.app_context():
        grace = User.query.filter_by(email="grace@example.com").first()
        grace.role = "admin"
        db.session.commit()
    login("grace@example.com")

    response = test_client.get(f"/datasets/download/{stored_draft['draft_id']}")

    assert response.status_code == 200


def test_anyone_downloads_a_published_dataset(
    test_client, make_user, make_dataset, tmp_path, monkeypatch
):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    with test_client.application.app_context():
        ada = make_user()
        published = make_dataset(ada)
        folder = os.path.join(dataset_storage_dir(ada.id, published.id), "uvl")
        os.makedirs(folder)
        with open(os.path.join(folder, "m.uvl"), "w") as f:
            f.write("features")
        published_id = published.id

    assert test_client.get(f"/datasets/download/{published_id}").status_code == 200


# ── The REST API ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("suffix", ["", "/summary", "/files", "/versions"])
def test_the_api_answers_404_for_another_accounts_draft(
    test_client, stored_draft, suffix
):
    response = test_client.get(
        f"/api/v1/datasets/{stored_draft['draft_id']}{suffix}",
        headers={"Authorization": f"Bearer {stored_draft['grace_token']}"},
    )

    assert response.status_code == 404


@pytest.mark.parametrize("suffix", ["", "/summary", "/files", "/versions"])
def test_the_api_answers_the_owner_about_their_draft(test_client, stored_draft, suffix):
    response = test_client.get(
        f"/api/v1/datasets/{stored_draft['draft_id']}{suffix}",
        headers={"Authorization": f"Bearer {stored_draft['ada_token']}"},
    )

    assert response.status_code == 200


def test_the_api_list_holds_no_draft_of_another_account(
    test_client, stored_draft, make_dataset
):
    from splent_io.splent_feature_auth.models import User

    with test_client.application.app_context():
        grace = User.query.filter_by(email="grace@example.com").first()
        make_dataset(grace, doi="10.1234/graces", title="Grace's published")

    grace_list = test_client.get(
        "/api/v1/datasets",
        headers={"Authorization": f"Bearer {stored_draft['grace_token']}"},
    ).get_json()
    ada_list = test_client.get(
        "/api/v1/datasets",
        headers={"Authorization": f"Bearer {stored_draft['ada_token']}"},
    ).get_json()

    assert [d["title"] for d in grace_list["datasets"]] == ["Grace's published"]
    assert grace_list["total"] == 1
    assert sorted(d["title"] for d in ada_list["datasets"]) == [
        "Ada's draft",
        "Grace's published",
    ]


@pytest.mark.parametrize("suffix", ["", "/raw", "/metadata"])
def test_the_api_answers_404_for_a_file_of_another_accounts_draft(
    test_client, stored_draft, suffix
):
    from splent_framework.db import db

    Hubfile = _feature("hubfile.models").Hubfile
    with test_client.application.app_context():
        hubfile = Hubfile(
            name="secret.uvl",
            checksum="x",
            size=19,
            dataset_id=stored_draft["draft_id"],
        )
        db.session.add(hubfile)
        db.session.commit()
        file_id = hubfile.id

    response = test_client.get(
        f"/api/v1/files/{file_id}{suffix}",
        headers={"Authorization": f"Bearer {stored_draft['grace_token']}"},
    )

    assert response.status_code == 404


# ── F5: one policy for every feature ─────────────────────────────────────────


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=F5)
def test_the_files_of_a_draft_answer_404_from_hubfile_too(test_client, stored_draft):
    """hubfile keeps its own copy of the rule, and answers 403, which tells
    the stranger the draft exists. Under the single policy it answers 404."""
    from splent_framework.db import db

    Hubfile = _feature("hubfile.models").Hubfile
    with test_client.application.app_context():
        hubfile = Hubfile(
            name="secret.uvl",
            checksum="x",
            size=19,
            dataset_id=stored_draft["draft_id"],
        )
        db.session.add(hubfile)
        db.session.commit()
        file_id = hubfile.id

    assert test_client.get(f"/hubfiles/download/{file_id}").status_code == 404
    assert test_client.get(f"/hubfiles/raw/{file_id}/secret.uvl").status_code == 404


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=F5)
def test_a_single_access_policy_answers_for_datasets(test_client):
    """DatasetAccessPolicy, with can_read and can_write, registered on the
    framework's file access for the datasets."""
    from splent_framework.services import file_access

    assert "splent_feature_dataset" in file_access._resolvers


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=F5)
def test_the_api_lists_ones_own_drafts_apart(test_client, stored_draft):
    response = test_client.get(
        "/api/v1/me/datasets",
        headers={"Authorization": f"Bearer {stored_draft['ada_token']}"},
    )

    assert response.status_code == 200
    assert [d["title"] for d in response.get_json()["datasets"]] == ["Ada's draft"]
