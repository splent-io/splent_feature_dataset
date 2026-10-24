"""An account that goes: what dataset keeps for it lets go of it.

Every dataset row points at its owner, and so do the records of visits and
downloads, the transfer offers and the API provenance of a dataset. dataset
did not listen to auth's user-deleting, so the database refused to delete
almost any account, and the accounts screen answered with AccountInUseError.

Now, through the session auth hands to user-deleting:
- published datasets keep refusing the deletion (a DOI is permanent), and the
  refusal names the datasets table and rolls everything back;
- drafts go, with their metadata, authors and files on disk (once committed);
- visits and downloads stay counted, without the account;
- the account is no longer the API publisher of any dataset;
- the transfer offers it made or received go.

The tests delete through AuthenticationService.delete_account, as the
accounts screen does, and through the session directly, as the admin panel's
generic CRUD and the terminal do.
"""

import os

import pytest
from splent_framework.db import db

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_auth.services import (
    AccountInUseError,
    AuthenticationService,
)
from splent_io.splent_feature_dataset.models import (
    Author,
    DataSet,
    DatasetTransferRequest,
    DSDownloadRecord,
    DSMetaData,
    DSViewRecord,
)
from splent_io.splent_feature_dataset.services import dataset_storage_dir


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    return tmp_path


def _stored(dataset):
    """Give ``dataset`` a model on disk and return its folder."""
    folder = dataset_storage_dir(dataset.user_id, dataset.id)
    os.makedirs(os.path.join(folder, "uvl"))
    with open(os.path.join(folder, "uvl", "m.uvl"), "w") as f:
        f.write("features\n    Root")
    return folder


def _records_of(model, user_id):
    return model.query.filter_by(user_id=user_id).count()


def test_an_account_with_drafts_goes_with_them(
    test_client, make_user, make_dataset, storage
):
    with test_client.application.app_context():
        user = make_user()
        draft = make_dataset(user, doi=None)
        user_id, draft_id, meta_id = user.id, draft.id, draft.ds_meta_data_id
        folder = _stored(draft)

        AuthenticationService().delete_account(user)

        assert db.session.get(User, user_id) is None
        assert db.session.get(DataSet, draft_id) is None
        assert db.session.get(DSMetaData, meta_id) is None
        assert Author.query.filter_by(ds_meta_data_id=meta_id).count() == 0
        assert not os.path.exists(folder)


def test_an_account_deleted_through_the_session_takes_its_drafts(
    test_client, make_user, make_dataset, storage
):
    """The admin panel's generic CRUD and the terminal delete the row with
    the session directly, and the drafts go all the same."""
    with test_client.application.app_context():
        user = make_user()
        draft_id = make_dataset(user, doi=None).id

        db.session.delete(user)
        db.session.commit()

        assert db.session.get(DataSet, draft_id) is None


def test_the_visits_and_downloads_of_an_account_stay_counted_without_it(
    test_client, make_user, make_dataset
):
    with test_client.application.app_context():
        owner = make_user()
        published = make_dataset(owner)
        visitor = make_user("visitor@example.com")
        visitor_id = visitor.id
        db.session.add_all(
            [
                DSViewRecord(
                    user_id=visitor_id, dataset_id=published.id, view_cookie="v"
                ),
                DSDownloadRecord(
                    user_id=visitor_id, dataset_id=published.id, download_cookie="d"
                ),
            ]
        )
        db.session.commit()

        AuthenticationService().delete_account(visitor)

        assert db.session.get(User, visitor_id) is None
        assert DSViewRecord.query.filter_by(dataset_id=published.id).count() == 1
        assert DSDownloadRecord.query.filter_by(dataset_id=published.id).count() == 1
        assert _records_of(DSViewRecord, None) == 1
        assert _records_of(DSDownloadRecord, None) == 1


def test_the_records_of_a_deleted_draft_go_with_it(
    test_client, make_user, make_dataset
):
    with test_client.application.app_context():
        user = make_user()
        draft = make_dataset(user, doi=None)
        db.session.add(DSViewRecord(dataset_id=draft.id, view_cookie="v"))
        db.session.commit()
        draft_id = draft.id

        AuthenticationService().delete_account(user)

        assert DSViewRecord.query.filter_by(dataset_id=draft_id).count() == 0


def test_the_transfer_offers_of_an_account_go(test_client, make_user, make_dataset):
    with test_client.application.app_context():
        owner = make_user()
        leaving = make_user("leaving@example.com")
        published = make_dataset(owner)
        db.session.add_all(
            [
                DatasetTransferRequest(
                    dataset_id=published.id,
                    from_user_id=owner.id,
                    to_user_id=leaving.id,
                ),
                DatasetTransferRequest(
                    dataset_id=published.id,
                    from_user_id=leaving.id,
                    to_user_id=owner.id,
                ),
            ]
        )
        db.session.commit()
        leaving_id = leaving.id

        AuthenticationService().delete_account(leaving)

        assert db.session.get(User, leaving_id) is None
        assert DatasetTransferRequest.query.count() == 0
        assert db.session.get(DataSet, published.id) is not None


def test_an_account_is_no_longer_named_as_the_api_publisher(
    test_client, make_user, make_dataset
):
    with test_client.application.app_context():
        owner = make_user()
        publisher = make_user("marketplace@example.com")
        published = make_dataset(owner, api_publisher_user_id=publisher.id)
        meta_id = published.ds_meta_data_id

        AuthenticationService().delete_account(publisher)

        meta = db.session.get(DSMetaData, meta_id)
        assert meta is not None
        assert meta.api_publisher_user_id is None


def test_an_account_with_a_published_dataset_is_refused_whole(
    test_client, make_user, make_dataset, storage
):
    with test_client.application.app_context():
        user = make_user()
        published = make_dataset(user)
        draft = make_dataset(user, doi=None, title="Draft")
        folder = _stored(draft)
        db.session.add(
            DSDownloadRecord(
                user_id=user.id, dataset_id=published.id, download_cookie="d"
            )
        )
        db.session.commit()
        user_id, published_id, draft_id = user.id, published.id, draft.id

        with pytest.raises(AccountInUseError) as refused:
            AuthenticationService().delete_account(user)

        assert refused.value.table == "datasets"
        assert db.session.get(User, user_id) is not None
        assert db.session.get(DataSet, published_id) is not None
        # Nothing else let go either: the deletion was one transaction.
        assert db.session.get(DataSet, draft_id) is not None
        assert _records_of(DSDownloadRecord, user_id) == 1
        assert os.path.exists(folder)


def test_the_accounts_screen_says_why_it_was_refused(
    test_client, make_user, make_dataset
):
    with test_client.application.app_context():
        admin = make_user("admin@example.com")
        admin.role = "admin"
        user = make_user()
        make_dataset(user)
        db.session.commit()
        user_id = user.id

    test_client.post(
        "/login", data={"email": "admin@example.com", "password": "secret-123456"}
    )
    response = test_client.post(f"/admin/users/{user_id}/delete", follow_redirects=True)

    assert response.status_code == 200
    assert "records in datasets still belong to it" in response.data.decode()
    with test_client.application.app_context():
        assert db.session.get(User, user_id) is not None
