"""DL-2 (P0): a published dataset is withdrawn, never deleted.

Regression tests for 04-plancha-uvlhub3.md §4.5 DL-2. Its DOI is permanent
at the publisher, so deleting a published dataset (its owner could, within
30 days) left a DOI leading to a 500: the metadata stayed behind with no
dataset, and /doi/<doi> and its QR read through it.

The F0 patch, done here:
- a published dataset cannot be deleted, from the web or the API; a draft
  can, whatever its age;
- deleting a draft takes its metadata (and authors) with it;
- a DOI whose metadata answers for no dataset is a 404, at its landing page
  and at its QR.

F5, on the lifecycle of DL-1: a published dataset is withdrawn, by an
administrator from its page or by an operator's command, and its DOI answers
with a tombstone (410, or 451 for a legal reason) that keeps its citation
and links its record. Its files are no longer served, and purge, which only
takes a withdrawn dataset, sends them to the trash. Deleting a draft sends
its files there too, once the deletion is committed, and a version others
were made from is not deleted.
"""

import os

import pytest


def test_the_owner_cannot_delete_a_published_dataset(
    test_client, make_user, make_dataset, login
):
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        published_id = make_dataset(make_user()).id
    login()

    response = test_client.post(
        f"/dataset/delete/{published_id}", follow_redirects=True
    )

    assert response.status_code == 200
    assert b"it is published" in response.data
    with test_client.application.app_context():
        assert DataSet.query.get(published_id) is not None
    assert test_client.get("/doi/10.1234/test1/").status_code == 200


def test_the_api_cannot_delete_a_published_dataset(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_apikeys.services import ApiTokenService
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        user = make_user()
        published_id = make_dataset(user).id
        _row, token = ApiTokenService().mint(user, "test", ["write_dataset"], 30)

    response = test_client.delete(
        f"/api/v1/datasets/{published_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 403
    with test_client.application.app_context():
        assert DataSet.query.get(published_id) is not None


def test_an_old_draft_is_deleted_with_its_metadata(
    test_client, make_user, make_dataset, login
):
    from datetime import datetime, timedelta

    import pytz
    from splent_framework.db import db

    from splent_io.splent_feature_dataset.models import Author, DataSet, DSMetaData

    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None)
        draft.created_at = datetime.now(pytz.utc) - timedelta(days=400)
        db.session.commit()
        draft_id, meta_id = draft.id, draft.ds_meta_data_id
    login()

    test_client.post(f"/dataset/delete/{draft_id}", follow_redirects=True)

    with test_client.application.app_context():
        assert DataSet.query.get(draft_id) is None
        assert DSMetaData.query.get(meta_id) is None
        assert Author.query.filter_by(ds_meta_data_id=meta_id).count() == 0


@pytest.mark.parametrize("path", ["/doi/10.1234/gone/", "/doi/10.1234/gone/qr"])
def test_a_doi_left_without_its_dataset_is_a_404(test_client, path):
    """Metadata a deletion left behind, as it did before this release."""
    from splent_framework.db import db

    from splent_io.splent_feature_dataset.models import DSMetaData

    with test_client.application.app_context():
        db.session.add(
            DSMetaData(title="Gone", description="d", dataset_doi="10.1234/gone")
        )
        db.session.commit()

    assert test_client.get(path, follow_redirects=True).status_code == 404


# ── Withdrawal ────────────────────────────────────────────────────────────────


def test_a_withdrawn_dataset_leaves_a_tombstone_at_its_doi(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.services import DataSetService

    with test_client.application.app_context():
        dataset = make_dataset(make_user())
        service = DataSetService()
        assert hasattr(service, "withdraw"), "there is no way to withdraw a dataset"
        service.withdraw(dataset, reason="Requested by its authors")

    response = test_client.get("/doi/10.1234/test1/")
    assert response.status_code == 410
    assert "10.1234/test1" in response.data.decode()

    body = response.data.decode()
    assert "Requested by its authors" in body
    assert "Ada Lovelace" in body  # the citation
    assert "https://doi.org/10.1234/test1" in body
    assert "https://zenodo.org/record/42" in body
    assert 'rel="cite-as"' in response.headers["Link"]


def _withdrawn(test_client, make_user, make_dataset, code="other", **kwargs):
    from splent_io.splent_feature_dataset.models import WithdrawalReason
    from splent_io.splent_feature_dataset.services import DataSetService

    with test_client.application.app_context():
        dataset = make_dataset(make_user(), **kwargs)
        DataSetService().withdraw(dataset, "Taken down", code=WithdrawalReason(code))
        return dataset.id


@pytest.mark.parametrize(
    "code, status",
    [("copyright", 451), ("personal_data", 451), ("spam", 410), ("other", 410)],
)
def test_a_legal_reason_answers_451(test_client, make_user, make_dataset, code, status):
    _withdrawn(test_client, make_user, make_dataset, code=code)

    assert test_client.get("/doi/10.1234/test1/").status_code == status


def test_a_client_that_asks_for_json_gets_the_tombstone_as_json(
    test_client, make_user, make_dataset
):
    _withdrawn(test_client, make_user, make_dataset, code="copyright")

    response = test_client.get(
        "/doi/10.1234/test1/", headers={"Accept": "application/ld+json"}
    )

    assert response.status_code == 451
    tombstone = response.get_json()
    assert tombstone["error"] == "withdrawn"
    assert tombstone["doi"] == "10.1234/test1"
    assert tombstone["reason"] == "copyright"
    assert "Ada Lovelace" in tombstone["citation"]


@pytest.mark.parametrize(
    "path, status",
    [
        ("/doi/10.1234/test1/qr/", 410),
        ("/doi/10.1234/test1/bibtex/", 410),
        ("/doi/10.1234/test1/files/raw/model.uvl/", 410),
        ("/doi/10.1234/test1/files/model.uvl", 410),
    ],
)
def test_every_route_of_its_doi_answers_gone(
    test_client, make_user, make_dataset, path, status
):
    _withdrawn(test_client, make_user, make_dataset)

    assert test_client.get(path).status_code == status


def test_a_withdrawn_dataset_is_served_to_nobody_but_an_administrator(
    test_client, make_user, make_dataset, login, tmp_path, monkeypatch
):
    from splent_framework.db import db
    from splent_io.splent_feature_auth.models import User

    from splent_io.splent_feature_dataset.services import dataset_storage_dir

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    dataset_id = _withdrawn(test_client, make_user, make_dataset)
    with test_client.application.app_context():
        owner_id = User.query.first().id
    folder = os.path.join(dataset_storage_dir(owner_id, dataset_id), "uvl")
    os.makedirs(folder)
    with open(os.path.join(folder, "m.uvl"), "w") as f:
        f.write("features")
    assert test_client.get(f"/datasets/download/{dataset_id}").status_code == 404
    login()
    assert test_client.get(f"/datasets/download/{dataset_id}").status_code == 404
    assert test_client.get(f"/dataset/edit/{dataset_id}").status_code == 404
    test_client.get("/logout")

    with test_client.application.app_context():
        make_user("admin@example.com")
        User.query.filter_by(email="admin@example.com").first().role = "admin"
        db.session.commit()
    login("admin@example.com")
    assert test_client.get(f"/datasets/download/{dataset_id}").status_code == 200


def test_the_api_tells_a_withdrawn_doi_apart(test_client, make_user, make_dataset):
    from splent_io.splent_feature_apikeys.services import ApiTokenService
    from splent_io.splent_feature_auth.models import User

    dataset_id = _withdrawn(test_client, make_user, make_dataset, code="copyright")
    with test_client.application.app_context():
        _row, token = ApiTokenService().mint(
            User.query.first(), "test", ["read_dataset"], 30
        )
    headers = {"Authorization": f"Bearer {token}"}

    assert (
        test_client.get(
            "/api/v1/datasets/doi/10.1234/test1", headers=headers
        ).status_code
        == 451
    )
    assert (
        test_client.get(f"/api/v1/datasets/{dataset_id}", headers=headers).status_code
        == 404
    )
    listed = test_client.get("/api/v1/datasets", headers=headers).get_json()
    assert listed["total"] == 0


def test_only_a_published_dataset_is_withdrawn(test_client, make_user, make_dataset):
    from splent_io.splent_feature_dataset.services import (
        DatasetMetadataValidationError,
        DataSetService,
    )

    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None)
        with pytest.raises(DatasetMetadataValidationError):
            DataSetService().withdraw(draft, "No")
        published = make_dataset(make_user("grace@example.com"), doi="10.1234/g")
        with pytest.raises(DatasetMetadataValidationError, match="Say why"):
            DataSetService().withdraw(published, "  ")


def test_a_withdrawn_dataset_leaves_the_search_and_the_listings(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.services import DataSetService

    received = []
    from splent_io.splent_feature_dataset.signals import dataset_withdrawn

    def listener(sender, dataset, **kwargs):
        received.append(dataset.id)

    dataset_withdrawn.connect(listener)
    try:
        dataset_id = _withdrawn(test_client, make_user, make_dataset)
    finally:
        dataset_withdrawn.disconnect(listener)

    assert received == [dataset_id]
    with test_client.application.app_context():
        service = DataSetService()
        assert service.count_synchronized_datasets() == 0
        assert service.latest_synchronized() == []
        assert service.is_public(dataset_id) is False


# ── The administrators' action and the operator's command ────────────────────


def _admin(test_client, make_user):
    from splent_framework.db import db

    with test_client.application.app_context():
        admin = make_user("admin@example.com")
        admin.role = "admin"
        db.session.commit()


def test_an_administrator_withdraws_from_the_dataset_page(
    test_client, make_user, make_dataset, login
):
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        dataset_id = make_dataset(make_user()).id
    _admin(test_client, make_user)
    login("admin@example.com")

    page = test_client.get("/doi/10.1234/test1/").data.decode()
    assert f"/datasets/{dataset_id}/withdraw" in page

    response = test_client.post(
        f"/datasets/{dataset_id}/withdraw",
        data={"code": "copyright", "reason": "A claim on the models"},
    )

    assert response.status_code == 302
    with test_client.application.app_context():
        dataset = DataSet.query.get(dataset_id)
        assert dataset.status == "withdrawn"
        assert dataset.withdrawal_reason == "copyright"
        assert dataset.withdrawal_note == "A claim on the models"
        assert dataset.withdrawn_by_id is not None
    assert test_client.get("/doi/10.1234/test1/").status_code == 451


def test_nobody_else_withdraws_and_nobody_else_is_offered_to(
    test_client, make_user, make_dataset, login
):
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        dataset_id = make_dataset(make_user()).id
    login()

    assert "/withdraw" not in test_client.get("/doi/10.1234/test1/").data.decode()
    response = test_client.post(
        f"/datasets/{dataset_id}/withdraw", data={"reason": "Mine"}
    )

    assert response.status_code == 403
    with test_client.application.app_context():
        assert DataSet.query.get(dataset_id).status == "published"


def test_the_command_withdraws_and_purges(
    test_client, make_user, make_dataset, tmp_path, monkeypatch
):
    from click.testing import CliRunner

    from splent_io.splent_feature_dataset import commands
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.services import dataset_storage_dir
    from splent_io.splent_feature_dataset.storage import trash_root

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    runner = CliRunner()
    with test_client.application.app_context():
        dataset = make_dataset(make_user())
        folder = os.path.join(dataset_storage_dir(dataset.user_id, dataset.id), "uvl")
        os.makedirs(folder)
        with open(os.path.join(folder, "m.uvl"), "w") as f:
            f.write("features")

        refused = runner.invoke(commands.purge, [str(dataset.id), "--yes"])
        assert refused.exit_code != 0
        assert "not withdrawn" in refused.output

        result = runner.invoke(
            commands.withdraw,
            [
                str(dataset.id),
                "--reason",
                "Requested",
                "--code",
                "personal_data",
                "--yes",
            ],
        )
        assert result.exit_code == 0, result.output
        assert "451" in result.output

        result = runner.invoke(commands.purge, [str(dataset.id), "--yes"])
        assert result.exit_code == 0, result.output
        purged = DataSet.query.get(dataset.id)
        assert purged.status == "withdrawn"
        assert purged.ds_meta_data.description == ""
        assert not os.path.exists(folder)
        assert os.listdir(trash_root())

    # The tombstone is still there, with the citation.
    response = test_client.get("/doi/10.1234/test1/")
    assert response.status_code == 451
    assert "Ada Lovelace" in response.data.decode()


# ── Deleting a draft ──────────────────────────────────────────────────────────


def test_a_deleted_drafts_files_go_to_the_trash_once_committed(
    test_client, make_user, make_dataset, tmp_path, monkeypatch
):
    from unittest.mock import patch

    from splent_framework.db import db

    from splent_io.splent_feature_dataset.services import (
        DatasetMetadataUpdateError,
        DataSetService,
        dataset_storage_dir,
    )
    from splent_io.splent_feature_dataset.storage import trash_root

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None)
        folder = dataset_storage_dir(draft.user_id, draft.id)
        os.makedirs(os.path.join(folder, "uvl"))

        # A deletion whose commit fails keeps the files.
        with patch.object(db.session, "commit", side_effect=RuntimeError("down")):
            with pytest.raises(DatasetMetadataUpdateError):
                DataSetService().delete_dataset(draft)
        assert os.path.isdir(folder)

        DataSetService().delete_dataset(draft)

        assert not os.path.exists(folder)
        [trashed] = os.listdir(trash_root())
        assert trashed.endswith(f"_dataset_{draft.id}")


def test_a_version_others_were_made_from_is_not_deleted(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.services import (
        DatasetMetadataValidationError,
        DataSetService,
    )

    with test_client.application.app_context():
        user = make_user()
        origin = make_dataset(user, doi=None, title="v1")
        make_dataset(user, doi=None, title="v2", origin=origin)

        assert origin.is_deletable() is False
        with pytest.raises(DatasetMetadataValidationError):
            DataSetService().delete_dataset(origin)
        assert DataSet.query.get(origin.id) is not None


def test_a_withdrawn_dataset_gets_no_new_version_and_no_sync(
    test_client, make_user, make_dataset, login
):
    from io import BytesIO
    from unittest.mock import MagicMock

    from werkzeug.datastructures import FileStorage

    from splent_io.splent_feature_dataset.services import (
        DatasetMetadataValidationError,
        DataSetService,
    )

    dataset_id = _withdrawn(test_client, make_user, make_dataset)
    zenodo = MagicMock()
    with test_client.application.app_context():
        dataset = DataSetService().get_by_id(dataset_id)
        upload = FileStorage(stream=BytesIO(b"features"), filename="m.uvl")
        with pytest.raises(DatasetMetadataValidationError, match="withdrawn"):
            DataSetService().create_new_version(
                dataset, upload, dataset.user, zenodo_service=zenodo
            )
    zenodo.create_new_version_draft.assert_not_called()

    login()
    assert test_client.post(f"/datasets/retry-sync/{dataset_id}").status_code == 400
