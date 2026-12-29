"""DS-3 (P0): an anonymous dataset names its authors nowhere.

Regression tests for DS-3. The page and the
BibTeX hid the authors of an anonymous dataset, but its JSON-LD, Dublin Core
tags, DataCite JSON, Turtle, Link header and API answer listed them, and an
anonymous upload was not even marked anonymous until its first edit.

The F0 patch, done here: DataSet.public_authors() is the one source of the
authors every output names, and the upload records the anonymity when it
creates the dataset.

F5 adds a confirmation before an anonymous draft becomes a named one, and a
private field for the real authorship, which no output reads.
"""

import json
import re

import pytest
from werkzeug.datastructures import MultiDict

from splent_io.splent_feature_dataset import fair_metadata

ADA = "Ada Lovelace"
ORCID = "0000-0002-1825-0097"
# The formats citation writes a dataset in, by key: named here, so the tests
# do not import citation, and an app without it tests the landing alone.
CITATION_FORMATS = (
    "bibtex",
    "ris",
    "apa",
    "text",
    "csl",
    "datacite",
    "jsonld",
    "turtle",
    "rdfxml",
)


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
# Without citation every one of them is the page.
def test_the_landing_page_names_no_author_in_any_format(
    test_client, anonymous_dataset, accept
):
    response = test_client.get("/doi/10.1234/anon/", headers={"Accept": accept})

    assert response.status_code == 200
    body = response.data.decode()
    assert ADA not in body
    assert ORCID not in body
    assert ORCID not in response.headers["Link"]


def test_the_datacite_record_credits_anonymous(test_client, anonymous_dataset, cites):
    response = test_client.get(
        "/doi/10.1234/anon/",
        headers={"Accept": "application/vnd.datacite.datacite+json"},
    )

    creators = json.loads(response.data)["data"]["attributes"]["creators"]
    assert [creator["name"] for creator in creators] == ["Anonymous"]


def test_the_api_names_no_author(test_client, anonymous_dataset):
    ApiTokenService = pytest.importorskip(
        "splent_io.splent_feature_apikeys.services"
    ).ApiTokenService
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

    # No author, or citation's {Anonymous} (CT-1).
    assert re.findall(r"author = \{(.*)\},", bibtex) in ([], ["{Anonymous}"])
    assert ADA not in bibtex


def test_the_metadata_builders_name_no_author(test_client, anonymous_dataset):
    from splent_io.splent_feature_dataset.stacked import optional

    _, dataset_id = anonymous_dataset
    with test_client.application.test_request_context("/"):
        dataset = _load(test_client, dataset_id)
        outputs = [
            json.dumps(fair_metadata.build_datacite_json(dataset)),
            json.dumps(dataset.get_zenodo_metadata()),
            repr(fair_metadata.deposit_for(dataset)),
        ]
        # Every format citation writes the dataset in, and its signposting.
        citation = optional("CitationService")
        if citation is not None:
            outputs += [citation.render(dataset, key) for key in CITATION_FORMATS]
            outputs.append(citation.link_header(dataset))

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


def test_an_anonymous_upload_is_anonymous_from_the_start(test_client, make_user, stage):
    from splent_io.splent_feature_dataset.creation import CreateDataset, DatasetDraft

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
        upload_id, parts = stage(user)
        dataset = CreateDataset().from_upload(
            user, DatasetDraft.from_form(form), upload_id, parts
        )
        meta = dataset.ds_meta_data

        assert meta.dataset_anonymous is True
        assert dataset.visibility == "anonymous"
        assert dataset.public_authors() == []
        # Who wrote it is kept, apart from every output (DS-3), checked as
        # every author is.
        assert meta.authors == []
        assert meta.private_authors == [
            {
                "name": ADA,
                "given_name": None,
                "family_name": None,
                "affiliation": "",
                "orcid": "",
                "user_id": None,
            }
        ]


# ── Becoming a named dataset ─────────────────────────────────────────────────


def test_naming_the_authors_of_an_anonymous_draft_asks_for_confirmation(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.editing import DatasetCommands
    from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError

    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None, dataset_anonymous=True)
        form = MultiDict(
            [("title", "t"), ("description", "d"), ("dataset_type", "draft")]
        )
        refused = False
        try:
            DatasetCommands().update_metadata(draft, form)
        except DatasetMetadataValidationError:
            refused = True

        assert refused, "an anonymous draft became a named one unasked"


def _anonymous_draft(make_user, make_dataset):
    """An anonymous draft whose authorship is private, as the upload leaves
    it (make_dataset writes its author as a row)."""
    from splent_framework.db import db

    draft = make_dataset(make_user(), doi=None, dataset_anonymous=True)
    draft.ds_meta_data.conceal_authors()
    db.session.commit()
    return draft


def test_a_named_draft_made_anonymous_keeps_its_authors_apart(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.editing import DatasetCommands
    from splent_io.splent_feature_dataset.models import DatasetVisibility

    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None)
        DatasetCommands().set_visibility(draft, DatasetVisibility.ANONYMOUS)

        assert draft.ds_meta_data.authors == []
        assert draft.ds_meta_data.private_authors[0]["name"] == ADA
        assert draft.public_authors() == []


def test_confirming_names_the_authors_kept_apart(test_client, make_user, make_dataset):
    from splent_io.splent_feature_dataset.editing import DatasetCommands

    with test_client.application.app_context():
        draft = _anonymous_draft(make_user, make_dataset)
        form = MultiDict(
            [
                ("title", "t"),
                ("description", "d"),
                ("dataset_type", "draft"),
                ("confirm_named", "1"),
                ("authors[0][name]", ADA),
                ("authors[0][affiliation]", "Analytical Engine"),
                ("authors[0][myself]", "1"),
            ]
        )
        DatasetCommands().update_metadata(draft, form)

        assert draft.visibility == "public"
        assert draft.ds_meta_data.dataset_anonymous is False
        assert draft.ds_meta_data.private_authors is None
        assert [a.name for a in draft.public_authors()] == [ADA]


def test_the_name_authors_step_asks_for_its_confirmation(
    test_client, make_user, make_dataset, login
):
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        draft_id = _anonymous_draft(make_user, make_dataset).id
    login()

    test_client.post(f"/dataset/{draft_id}/name-authors")
    with test_client.application.app_context():
        assert DataSet.query.get(draft_id).visibility == "anonymous"

    response = test_client.post(
        f"/dataset/{draft_id}/name-authors", data={"confirm_named": "1"}
    )
    assert response.status_code == 302
    with test_client.application.app_context():
        named = DataSet.query.get(draft_id)
        assert named.visibility == "public"
        assert [a.name for a in named.public_authors()] == [ADA]


def test_nobody_else_names_the_authors_of_a_draft(
    test_client, make_user, make_dataset, login
):
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        draft_id = _anonymous_draft(make_user, make_dataset).id
        make_user("grace@example.com")
    login("grace@example.com")

    response = test_client.post(
        f"/dataset/{draft_id}/name-authors", data={"confirm_named": "1"}
    )

    assert response.status_code == 404
    with test_client.application.app_context():
        assert DataSet.query.get(draft_id).visibility == "anonymous"


def test_a_published_anonymous_dataset_names_nobody_even_confirmed(
    test_client, anonymous_dataset
):
    from splent_io.splent_feature_dataset.editing import DatasetCommands
    from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError
    from splent_io.splent_feature_dataset.models import DatasetVisibility

    _, dataset_id = anonymous_dataset
    with test_client.application.app_context():
        dataset = _load(test_client, dataset_id)
        with pytest.raises(DatasetMetadataValidationError):
            DatasetCommands().set_visibility(
                dataset, DatasetVisibility.PUBLIC, confirmed=True
            )


def test_the_edit_form_of_an_anonymous_draft_offers_naming_as_its_own_step(
    test_client, make_user, make_dataset, login
):
    with test_client.application.app_context():
        draft_id = _anonymous_draft(make_user, make_dataset).id
    login()

    body = test_client.get(f"/dataset/edit/{draft_id}").data.decode()

    named = body[body.index('value="draft"') :].split(">", 1)[0]
    assert "disabled" in named
    assert f"/dataset/{draft_id}/name-authors" in body
    # Its owner sees the authors kept apart, in the form and the dialog.
    assert ADA in body


def test_an_anonymous_draft_is_published_anonymously(
    test_client, make_user, make_dataset, store_file, provider
):
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.publication import Creator
    from splent_io.splent_feature_dataset.services import DataSetService

    with test_client.application.app_context():
        draft = _anonymous_draft(make_user, make_dataset)
        store_file(draft)
        DataSetService().publish(draft)

        # What the provider was handed names nobody, and no account.
        [(_, deposit)] = [call for call in provider.calls if call[0] == "create"]
        assert deposit.anonymous is True
        assert deposit.creators == (Creator("Anonymous"),)
        assert deposit.notes is None
        draft = DataSet.query.get(draft.id)
        assert draft.status == "published"
        assert draft.visibility == "anonymous"
