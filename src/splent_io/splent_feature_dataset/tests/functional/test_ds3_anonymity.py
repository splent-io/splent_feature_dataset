"""DS-3 (P0): an anonymous dataset names its authors nowhere.

Regression tests for 04-plancha-uvlhub3.md §4.4 DS-3. The page and the
BibTeX hid the authors of an anonymous dataset, but its JSON-LD, Dublin Core
tags, DataCite JSON, Turtle, Link header and API answer listed them, and an
anonymous upload was not even marked anonymous until its first edit.

The F0 patch, done here: DataSet.public_authors() is the one source of the
authors every output names, and the upload records the anonymity when it
creates the dataset.

What F5 adds is a private field for the real authorship and a confirmation
before an anonymous draft becomes a named one; both wait for the dataset's
rewrite (DL-1, DL-5), so their test is a strict xfail.
"""

import json

import pytest
from werkzeug.datastructures import MultiDict

from splent_io.splent_feature_dataset import fair_metadata

ADA = "Ada Lovelace"
ORCID = "0000-0002-1825-0097"
F5 = "DS-3 (F5): the private authorship and its confirmation are not built yet"


@pytest.fixture
def anonymous_dataset(test_client, make_user, make_dataset):
    with test_client.application.app_context():
        user = make_user()
        dataset = make_dataset(user, doi="10.1234/anon", dataset_anonymous=True)
        return user.id, dataset.id


def _load(test_client, dataset_id):
    from splent_io.splent_feature_dataset.models import DataSet

    return DataSet.query.get(dataset_id)


# ── Every output, one test each ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "accept",
    [
        "application/ld+json",
        "text/turtle",
        "application/vnd.datacite.datacite+json",
        "text/html",
    ],
)
def test_the_landing_page_names_no_author_in_any_format(
    test_client, anonymous_dataset, accept
):
    response = test_client.get("/doi/10.1234/anon/", headers={"Accept": accept})

    assert response.status_code == 200
    body = response.data.decode()
    assert ADA not in body
    assert ORCID not in body
    assert ORCID not in response.headers["Link"]


def test_the_datacite_record_credits_anonymous(test_client, anonymous_dataset):
    response = test_client.get(
        "/doi/10.1234/anon/",
        headers={"Accept": "application/vnd.datacite.datacite+json"},
    )

    creators = json.loads(response.data)["data"]["attributes"]["creators"]
    assert creators == [{"name": "Anonymous"}]


def test_the_api_names_no_author(test_client, anonymous_dataset):
    from splent_io.splent_feature_apikeys.services import ApiTokenService
    from splent_io.splent_feature_auth.models import User

    user_id, dataset_id = anonymous_dataset
    with test_client.application.app_context():
        _row, token = ApiTokenService().mint(
            User.query.get(user_id), "test", ["read_dataset"], 30
        )

    detail = test_client.get(
        f"/api/v1/datasets/{dataset_id}",
        headers={"Authorization": f"Bearer {token}"},
    ).get_json()
    listed = test_client.get(
        "/api/v1/datasets", headers={"Authorization": f"Bearer {token}"}
    ).get_json()

    assert detail["authors"] == []
    assert listed["datasets"][0]["authors"] == []


def test_the_bibtex_names_no_author(test_client, anonymous_dataset):
    _, dataset_id = anonymous_dataset

    bibtex = test_client.get(f"/datasets/export-bibtex/{dataset_id}").data.decode()

    assert "author =" not in bibtex
    assert ADA not in bibtex


def test_the_metadata_builders_name_no_author(test_client, anonymous_dataset):
    _, dataset_id = anonymous_dataset
    with test_client.application.test_request_context("/"):
        dataset = _load(test_client, dataset_id)
        outputs = [
            json.dumps(fair_metadata.build_json_ld(dataset, "http://hub/")),
            json.dumps(fair_metadata.build_dublin_core_tags(dataset)),
            json.dumps(fair_metadata.build_datacite_json(dataset)),
            fair_metadata.build_turtle(dataset, "http://hub/"),
            fair_metadata.build_link_header(dataset, "http://hub/"),
            json.dumps(dataset.get_zenodo_metadata()),
        ]

    for output in outputs:
        assert ADA not in output
        assert ORCID not in output


def test_a_named_dataset_still_names_its_authors(test_client, make_user, make_dataset):
    with test_client.application.app_context():
        make_dataset(make_user(), doi="10.1234/named")

    for accept in ("application/ld+json", "text/turtle", "text/html"):
        body = test_client.get(
            "/doi/10.1234/named/", headers={"Accept": accept}
        ).data.decode()
        # Turtle names an author with an ORCID iD by the iD alone.
        assert ADA in body or ORCID in body


# ── The anonymity is recorded when the dataset is created ────────────────────


def test_an_anonymous_upload_is_anonymous_from_the_start(test_client, make_user):
    from unittest.mock import MagicMock

    from splent_io.splent_feature_dataset.services import (
        AuthorService,
        DataSetService,
        DSMetaDataService,
        LocalDatasetService,
    )

    ingest = MagicMock()
    ingest.prepare_uvls.return_value = ("/nowhere", [])
    feature_models = MagicMock()
    feature_models.create_from_uvl_files.return_value = []
    form = MultiDict(
        [
            ("title", "Under review"),
            ("description", "Blind"),
            ("dataset_type", "zenodo_anonymous"),
            ("authors[0][name]", ADA),
        ]
    )

    with test_client.application.app_context():
        user = make_user()
        service = LocalDatasetService(
            DSMetaDataService(),
            DataSetService(),
            AuthorService(),
            feature_models,
            MagicMock(),
        )
        from unittest.mock import patch

        with patch(
            "splent_io.splent_feature_dataset.services._required",
            return_value=ingest,
        ):
            dataset, meta, _ = service.create_local_dataset(
                form, user, temp_root="/nowhere"
            )

        assert meta.dataset_anonymous is True
        assert dataset.public_authors() == []


# ── F5 ────────────────────────────────────────────────────────────────────────


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=F5)
def test_naming_the_authors_of_an_anonymous_draft_asks_for_confirmation(
    test_client, make_user, make_dataset
):
    from unittest.mock import MagicMock

    from splent_io.splent_feature_dataset.services import (
        DatasetMetadataValidationError,
        DataSetService,
    )

    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None, dataset_anonymous=True)
        form = MultiDict(
            [("title", "t"), ("description", "d"), ("dataset_type", "draft")]
        )
        refused = False
        try:
            DataSetService().update_metadata_from_request(
                draft, form, zenodo_service=MagicMock()
            )
        except DatasetMetadataValidationError:
            refused = True

        assert refused, "an anonymous draft became a named one unasked"
