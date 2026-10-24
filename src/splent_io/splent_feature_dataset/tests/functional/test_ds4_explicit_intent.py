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

The upload form still publishes in the same request that creates the
dataset when "Permanent upload" is chosen. Making the upload always create a
draft, with publishing as a step of its own, belongs to the new upload flow
and the publication policy of F5 (DL-14, PB-8), so its test is a strict
xfail.
"""

from unittest.mock import MagicMock, patch

import pytest
from werkzeug.datastructures import MultiDict

F5 = "DS-4 (F5): the upload still publishes in the request that creates it"


def _publish_mock():
    zenodo = MagicMock()
    zenodo.create_new_deposition.return_value = {"id": 7}
    zenodo.get_doi.return_value = "10.5072/zenodo.7"
    return zenodo


def test_a_get_cannot_publish_a_draft(test_client, make_user, make_dataset, login):
    from splent_io.splent_feature_dataset.services import DataSetService

    with test_client.application.app_context():
        draft_id = make_dataset(make_user(), doi=None).id
    login()

    with patch.object(DataSetService, "upload_to_zenodo") as upload:
        response = test_client.get(f"/datasets/sync/{draft_id}")

    assert response.status_code == 405
    upload.assert_not_called()


def test_a_post_publishes_the_draft(test_client, make_user, make_dataset, login):
    from splent_io.splent_feature_dataset.services import DataSetService

    with test_client.application.app_context():
        draft_id = make_dataset(make_user(), doi=None).id
    login()

    with patch.object(
        DataSetService, "upload_to_zenodo", return_value="10.5072/zenodo.7"
    ) as upload:
        response = test_client.post(f"/datasets/sync/{draft_id}")

    assert response.status_code == 200
    assert response.get_json()["doi"] == "10.5072/zenodo.7"
    upload.assert_called_once()


@pytest.mark.parametrize("dataset_type", ["draft", "zenodo_anonymous"])
def test_a_published_dataset_keeps_its_doi_and_its_authorship(
    test_client, make_user, make_dataset, dataset_type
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
        published_id = make_dataset(make_user(), doi="10.1234/kept").id
        dataset = DataSet.query.get(published_id)
        zenodo = MagicMock()

        with pytest.raises(DatasetMetadataValidationError):
            DataSetService().update_metadata_from_request(
                dataset, form, zenodo_service=zenodo
            )

        dataset = DataSet.query.get(published_id)
        assert dataset.ds_meta_data.dataset_doi == "10.1234/kept"
        assert dataset.ds_meta_data.deposition_id == 42
        assert dataset.ds_meta_data.dataset_anonymous is not True
        assert dataset.ds_meta_data.title == "Test dataset"
        zenodo.update_deposition.assert_not_called()


def test_editing_a_published_dataset_still_updates_its_metadata(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.services import DataSetService

    form = MultiDict(
        [("title", "Renamed"), ("description", "d"), ("dataset_type", "zenodo")]
    )
    with test_client.application.app_context():
        published_id = make_dataset(make_user(), doi="10.1234/kept").id
        zenodo = MagicMock()

        DataSetService().update_metadata_from_request(
            DataSet.query.get(published_id), form, zenodo_service=zenodo
        )

        dataset = DataSet.query.get(published_id)
        assert dataset.ds_meta_data.title == "Renamed"
        assert dataset.ds_meta_data.dataset_doi == "10.1234/kept"
        zenodo.update_deposition.assert_called_once()


def test_the_edit_form_of_a_published_dataset_offers_no_other_type(
    test_client, make_user, make_dataset, login
):
    with test_client.application.app_context():
        published_id = make_dataset(make_user(), doi="10.1234/kept").id
    login()

    body = test_client.get(f"/dataset/edit/{published_id}").data.decode()

    for other in ("zenodo_anonymous", "draft"):
        tag = body[body.index(f'value="{other}"') :].split(">", 1)[0]
        assert "disabled" in tag
    current = body[body.index('value="zenodo"') :].split(">", 1)[0]
    assert "disabled" not in current


# ── F5 ────────────────────────────────────────────────────────────────────────


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=F5)
def test_the_upload_creates_a_draft_even_when_asked_to_publish(test_client, login):
    """The form's "Permanent upload to Zenodo" publishes in the same request
    that creates the dataset. Under DS-4 the upload always creates a draft,
    and publishing is a step of its own."""
    from splent_io.splent_feature_auth.repositories import UserRepository
    from splent_io.splent_feature_dataset.services import (
        DataSetService,
        LocalDatasetService,
    )

    with test_client.application.app_context():
        UserRepository().create(
            email="ada@example.com", password="secret-123456", active=True
        )
    login()
    created = MagicMock(id=1)
    with (
        patch.object(
            LocalDatasetService,
            "create_local_dataset",
            return_value=(created, MagicMock(), []),
        ),
        patch.object(
            DataSetService, "upload_to_zenodo", return_value="10.5072/zenodo.7"
        ) as upload,
        patch(
            "splent_io.splent_feature_dataset.routes_edit._required",
            return_value=MagicMock(),
        ),
    ):
        test_client.post(
            "/datasets/upload",
            data={"title": "t", "description": "d", "dataset_type": "zenodo"},
        )

    upload.assert_not_called()
