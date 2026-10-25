"""DS-4 (P0): irreversible actions only on explicit intent.

Regression tests for 04-plancha-uvlhub3.md §4.4 DS-4. Publishing mints a DOI
nobody can take back, so it must never happen as a side effect.

The F0 patch, done here:
- /datasets/sync/<id> publishes by POST only, which carries the form's CSRF
  token. As a GET, a link or an image on any page published the visitor's
  draft.
- The service refuses to turn a published dataset back into a draft, which
  wiped its DOI, and to change its anonymity once published, which rewrote
  who the record credits. The edit form no longer offers either.

F5: the upload always creates a draft, whatever type it asks for, and so
does an edit; publishing is a step of its own, which the dialog's
confirmation has to come with.
"""

from unittest.mock import patch

import pytest
from werkzeug.datastructures import MultiDict


def test_a_get_cannot_publish_a_draft(test_client, make_user, make_dataset, login):
    from splent_io.splent_feature_dataset.publishing import PublishDataset

    with test_client.application.app_context():
        draft_id = make_dataset(make_user(), doi=None).id
    login()

    with patch.object(PublishDataset, "request") as publish:
        response = test_client.get(f"/datasets/sync/{draft_id}")

    assert response.status_code == 405
    publish.assert_not_called()


def test_a_post_publishes_the_draft(
    test_client, make_user, make_dataset, store_file, login, provider
):
    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None)
        store_file(draft)
        draft_id = draft.id
    login()

    response = test_client.post(f"/datasets/sync/{draft_id}", data={"confirm": "1"})

    assert response.status_code == 200
    [record_id] = provider.records
    assert response.get_json()["doi"] == provider.pid_of(record_id)
    assert provider.names() == ["create", "upload", "publish"]


def test_a_post_without_the_confirmation_publishes_nothing(
    test_client, make_user, make_dataset, login
):
    """The publish step's dialog sends its confirmation; a bare POST (a
    script, a form somewhere else on the site) is refused."""
    from splent_io.splent_feature_dataset.publishing import PublishDataset

    with test_client.application.app_context():
        draft_id = make_dataset(make_user(), doi=None).id
    login()

    with patch.object(PublishDataset, "request") as publish:
        response = test_client.post(f"/datasets/sync/{draft_id}")

    assert response.status_code == 400
    assert "confirm" in response.get_json()["error"]
    publish.assert_not_called()


@pytest.mark.parametrize("dataset_type", ["draft", "zenodo_anonymous"])
def test_a_published_dataset_keeps_its_doi_and_its_authorship(
    test_client, make_user, make_dataset, dataset_type, provider
):
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.services import (
        DatasetMetadataValidationError,
        DataSetService,
    )

    form = MultiDict(
        [
            ("title", "Renamed"),
            ("description", "d"),
            ("dataset_type", dataset_type),
        ]
    )
    with test_client.application.app_context():
        published_id = make_dataset(make_user(), doi="10.1234/kept", provider="fake").id
        dataset = DataSet.query.get(published_id)

        with pytest.raises(DatasetMetadataValidationError):
            DataSetService().update_metadata_from_request(dataset, form)

        dataset = DataSet.query.get(published_id)
        assert dataset.ds_meta_data.dataset_doi == "10.1234/kept"
        assert dataset.ds_meta_data.deposition_id == 42
        assert dataset.ds_meta_data.dataset_anonymous is not True
        assert dataset.ds_meta_data.title == "Test dataset"
        assert provider.calls == []


def test_editing_a_published_dataset_still_updates_its_metadata(
    test_client, make_user, make_dataset, provider
):
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.services import DataSetService

    form = MultiDict(
        [("title", "Renamed"), ("description", "d"), ("dataset_type", "zenodo")]
    )
    with test_client.application.app_context():
        published_id = make_dataset(make_user(), doi="10.1234/kept", provider="fake").id

        DataSetService().update_metadata_from_request(
            DataSet.query.get(published_id), form
        )

        dataset = DataSet.query.get(published_id)
        assert dataset.ds_meta_data.title == "Renamed"
        assert dataset.ds_meta_data.dataset_doi == "10.1234/kept"
        [(name, record_id, deposit)] = provider.calls
        assert (name, record_id, deposit.title) == ("update_metadata", "42", "Renamed")


def test_the_edit_form_of_a_published_dataset_offers_no_other_type(
    test_client, make_user, make_dataset, login
):
    with test_client.application.app_context():
        published_id = make_dataset(make_user(), doi="10.1234/kept").id
    login()

    body = test_client.get(f"/dataset/edit/{published_id}").data.decode()

    for other in ("anonymous", "draft"):
        tag = body[body.index(f'value="{other}"') :].split(">", 1)[0]
        assert "disabled" in tag
    current = body[body.index('value="published"') :].split(">", 1)[0]
    assert "disabled" not in current
    # Named by its provider, as uvlhub always named Zenodo.
    assert "Published on Zenodo" in body


# ── The upload creates a draft ───────────────────────────────────────────────


def test_the_upload_creates_a_draft_even_when_asked_to_publish(
    test_client, login, stage
):
    """The form's "Permanent upload to Zenodo" publishes in the same request
    that creates the dataset. Under DS-4 the upload always creates a draft,
    and publishing is a step of its own."""
    from splent_io.splent_feature_auth.repositories import UserRepository
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.publishing import PublishDataset

    with test_client.application.app_context():
        user = UserRepository().create(
            email="ada@example.com", password="secret-123456", active=True
        )
        upload_id, parts = stage(user)
    login()
    with patch.object(PublishDataset, "request") as upload:
        response = test_client.post(
            "/datasets/upload",
            data={
                "title": "t",
                "description": "d",
                "dataset_type": "zenodo",
                "authors[0][name]": "Lovelace, Ada",
                "authors[0][myself]": "1",
                "upload_id": upload_id,
                "upload_parts[]": parts,
            },
        )

    assert response.status_code == 200, response.get_data(as_text=True)
    upload.assert_not_called()
    with test_client.application.app_context():
        assert DataSet.query.one().status == "draft"
