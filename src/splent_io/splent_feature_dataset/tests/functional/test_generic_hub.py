"""A hub of the line that is not uvlhub (filehub, H11): its provider mints
identifiers of the hub's own and keeps no copy of the metadata elsewhere,
as local_publication does, and its files are files. The pages say so in
words of their own, which come from what the product installs: the
provider's label and what it does, and what the features that hold the
files call them. uvlhub's pages name Zenodo and its DOIs
(test_routes.py, test_publish_dialog.py)."""

import re

import pytest
from splent_framework.db import db
from splent_framework.hooks import template_hooks

from splent_io.splent_feature_dataset.publication import (
    EXTENSION,
    register_deposition_provider,
)
from splent_io.splent_feature_dataset.tests.providers import FakeProvider


class HubProvider(FakeProvider):
    """Publishes on the hub, under an identifier of its own, as
    local_publication does."""

    name = "here"
    label = "this hub"
    pid_scheme = "local"


@pytest.fixture
def hub(test_app, monkeypatch, provider):
    """HubProvider, the app's only provider while the test runs."""
    register_deposition_provider(test_app, HubProvider)
    monkeypatch.setitem(test_app.extensions, EXTENSION, {"here": "HubProvider"})
    monkeypatch.setitem(test_app.config, "DATASET_PUBLICATION_PROVIDER", "")
    return HubProvider


@pytest.fixture
def only_files(monkeypatch):
    """No feature names a dataset's files: they are files."""
    monkeypatch.setattr(
        template_hooks,
        "_hooks",
        {
            name: list(hooks)
            for name, hooks in template_hooks._hooks.items()
            if name != "dataset.files.nouns"
        },
    )


def _published_here(make_dataset, user, **kwargs):
    """A dataset the hub published, under its public id."""
    dataset = make_dataset(user, doi=None, provider="here", **kwargs)
    dataset.pid, dataset.pid_scheme = dataset.public_id, "local"
    dataset.publisher_record_id = dataset.public_id
    dataset.status = "published"
    db.session.commit()
    return dataset


def _text(html: str) -> str:
    """What a person reads of a page: no scripts, no tags."""
    html = re.sub(r"<script\b.*?</script>", " ", html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def _content(html: str, first: str, last: str) -> str:
    """What a person reads of the part of a page from ``first`` to ``last``,
    away from the shell the product draws around it."""
    return _text(html[html.index(first) : html.index(last)])


def test_my_datasets_speaks_of_publishing(
    test_client, make_user, make_dataset, login, hub
):
    with test_client.application.app_context():
        user = make_user()
        published = _published_here(make_dataset, user, title="Readings")
        published_id, public_id = published.id, published.public_id
        make_dataset(user, doi=None, title="Draft one")
    login()

    body = test_client.get("/datasets/list").data.decode()
    text = _content(body, 'class="card dataset-list"', 'id="dataset-list-config"')

    assert "Published" in text and "Drafts" in text
    assert "Identifier" in text and "DOI" not in text
    assert f"/records/{public_id}/" in body
    assert "Publish on this hub" in text and "Publish" in text
    assert re.search(r'class="[^"]*btn-sync[^"]*"', body)
    assert "its identifier has to keep leading to it" in text
    # Nothing to synchronize, and nothing to retry.
    assert not re.search(r"(?i)sync|zenodo|\bDOI\b", text), text
    assert "btn-retry-sync" not in body and "retrySyncConfirmModal" not in body
    assert f'action="/dataset/delete/{published_id}"' not in body


def test_a_draft_says_it_is_a_draft(
    test_client, make_user, make_dataset, login, hub, only_files
):
    with test_client.application.app_context():
        draft_id = make_dataset(make_user(), doi=None).id
    login()

    page = test_client.get(f"/datasets/{draft_id}/draft/")
    text = _content(page.data.decode(), "alert-info", 'class="dataset-header"')

    assert page.status_code == 200
    assert (
        "This dataset is a draft. It is not published yet, so it is not "
        "publicly visible."
    ) in text
    assert "Unsynchronized" not in text and "Zenodo" not in text
    # uvlhub's address of a draft answers the same page.
    old = test_client.get(f"/datasets/unsynchronized/{draft_id}/")
    assert old.status_code == 200
    assert "This dataset is a draft." in _text(old.data.decode())


def test_the_dataset_page_counts_its_files(
    test_client, make_user, make_dataset, store_file, hub, only_files, takes_any_file
):
    with test_client.application.app_context():
        dataset = _published_here(make_dataset, make_user())
        store_file(dataset, name="readings.csv", content="t,v\n1,2\n")
        store_file(dataset, name="notes.txt", content="notes\n")
        public_id = dataset.public_id

    body = test_client.get(f"/records/{public_id}/").data.decode()

    # In the header's line of what the dataset is.
    assert "<li>2 files</li>" in body


def test_a_feature_that_knows_the_files_names_them(
    test_client, make_user, make_dataset, monkeypatch
):
    """uvl calls them models, on a hub of UVL models, as uvlhub always did."""
    from splent_framework.hooks.template_hooks import register_template_hook

    monkeypatch.setattr(
        template_hooks,
        "_hooks",
        {
            name: [hook for hook in hooks]
            for name, hooks in template_hooks._hooks.items()
            if name not in ("dataset.files.nouns", "dataset.view.workbench")
        },
    )
    register_template_hook(
        "dataset.files.nouns", lambda: {"noun": "model", "nouns": "models"}
    )
    with test_client.application.app_context():
        make_dataset(make_user())

    body = test_client.get("/doi/10.1234/test1/").data.decode()

    assert "No models in this dataset yet" in body


def test_the_upload_form_mints_an_identifier(test_client, make_user, login, hub):
    with test_client.application.app_context():
        make_user()
    login()

    body = test_client.get("/datasets/upload").data.decode()

    # The entry says it is a draft until published; nothing names a DOI.
    assert "Nothing is public until you publish it" in _text(body)
    assert "DOI for good" not in body


def test_the_edit_form_names_the_provider_that_published_it(
    test_client, make_user, make_dataset, login, hub
):
    with test_client.application.app_context():
        dataset_id = _published_here(make_dataset, make_user()).id
    login()

    body = test_client.get(f"/dataset/edit/{dataset_id}").data.decode()

    assert "Published on this hub" in body
    assert "Published anonymously on this hub" in body
    current = body[body.index('value="published"') :].split(">", 1)[0]
    assert "checked" in current and "disabled" not in current
    assert "Zenodo" not in _content(body, "dataset_form_container", "dataset_step_2")


def test_the_tombstone_and_the_qr_name_the_identifier(
    test_client, make_user, make_dataset, hub
):
    with test_client.application.app_context():
        dataset = _published_here(make_dataset, make_user())
        dataset.status = "withdrawn"
        dataset.withdrawal_reason = "author_request"
        db.session.commit()
        public_id = dataset.public_id

    page = test_client.get(f"/records/{public_id}/").data.decode()

    assert "Its identifier stays permanent, and keeps leading here." in page
    assert 'data-qr-image-alt="QR code of the dataset identifier"' in page


def test_the_publish_step_answers_at_a_neutral_address(
    test_client, make_user, make_dataset, store_file, login, provider
):
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None)
        store_file(draft)
        draft_id = draft.id
    login()

    unconfirmed = test_client.post(f"/datasets/{draft_id}/publish")
    response = test_client.post(f"/datasets/{draft_id}/publish", data={"confirm": "1"})

    assert unconfirmed.status_code == 400
    assert "mints a DOI that cannot be taken back" in unconfirmed.get_json()["error"]
    assert response.status_code == 200
    assert response.get_json()["message"] == "Dataset published"
    with test_client.application.app_context():
        assert DataSet.query.get(draft_id).is_published()


# ── The provider's check ─────────────────────────────────────────────────────


def test_the_providers_check_says_whether_it_answers(
    test_client, make_user, login, provider
):
    with test_client.application.app_context():
        make_user()
    login()

    answer = test_client.get("/datasets/providers/fake/health")
    provider.configured = False
    unset = test_client.get("/datasets/providers/fake/health")

    assert answer.get_json() == {"success": True, "messages": []}
    assert unset.get_json() == {
        "success": False,
        "messages": ["Fake is not set up on this hub."],
    }
    assert test_client.get("/datasets/providers/nobody/health").status_code == 404


def test_the_providers_check_is_for_signed_in_accounts(test_client, provider):
    response = test_client.get("/datasets/providers/fake/health")

    assert response.status_code in (302, 401)


def test_a_provider_says_what_it_does(test_app, provider, hub):
    with test_app.test_request_context():
        zenodo_like, local = FakeProvider(), HubProvider()

        assert zenodo_like.syncs_metadata and not local.syncs_metadata
        assert zenodo_like.health_url() == "/datasets/providers/fake/health"


# ── The sample datasets ─────────────────────────────────────────────────────


def _seed(test_app):
    """The sample datasets the seeder makes, as (status, DOI, deposition)."""
    from splent_io.splent_feature_auth.models import User
    from splent_io.splent_feature_auth.repositories import UserRepository
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.seeders import DataSetSeeder

    with test_app.app_context():
        for email in ("user1@example.com", "user2@example.com"):
            if User.query.filter_by(email=email).first() is None:
                UserRepository().create(
                    email=email, password="secret-123456", active=True
                )
        before = {dataset.id for dataset in DataSet.query}
        DataSetSeeder().run()
        return [
            (d.status, d.ds_meta_data.dataset_doi, d.ds_meta_data.deposition_id)
            for d in DataSet.query.order_by(DataSet.id)
            if d.id not in before
        ]


def test_the_samples_of_a_hub_of_its_own_are_drafts(test_app, hub):
    assert _seed(test_app) == [("draft", None, None)] * 4


def test_the_samples_of_a_hub_with_dois_are_uvlhubs_records(test_app, provider):
    seeded = _seed(test_app)

    assert [doi for _, doi, _ in seeded] == [
        f"10.1234/dataset{i}" for i in (1, 2, 3, 4)
    ]
    assert {status for status, _, _ in seeded} == {"published"}


# ── The model's names ───────────────────────────────────────────────────────


def test_a_dataset_reads_its_landing_and_its_deposition_through_its_provider(
    test_client, make_user, make_dataset, provider
):
    with test_client.application.test_request_context():
        dataset = make_dataset(make_user(), provider="fake")
        dataset.publisher_record_id = "1234"
        dataset.ds_meta_data.deposition_id = None

        assert dataset.deposition_id() == 1234
        assert dataset.syncs_metadata()
        assert dataset.provider_label() == "Fake"
        assert dataset.get_uvlhub_doi() == dataset.landing_url()
        assert dataset.get_uvlhub_doi_path() == dataset.landing_path()
        assert dataset.landing_path().startswith("/doi/10.1234/test1")


def test_a_dataset_published_on_the_hub_has_no_deposition_and_no_sync(
    test_client, make_user, make_dataset, hub
):
    with test_client.application.test_request_context():
        dataset = _published_here(make_dataset, make_user())

        assert dataset.deposition_id() is None
        assert not dataset.syncs_metadata()
        assert dataset.provider_label() == "this hub"
        assert dataset.landing_path() == f"/records/{dataset.public_id}/"


def test_uvlhub_names_zenodo_and_its_dois(test_client, make_user, make_dataset, login):
    """With zenodo, the provider uvlhub has, My datasets says where a dataset
    is published and what it gets there, in plain words (UXA-49)."""
    from splent_io.splent_feature_dataset.publication import provider_names

    with test_client.application.app_context():
        if provider_names() != ["zenodo"]:
            pytest.skip("the app does not publish through zenodo alone")
        user = make_user()
        make_dataset(user, metadata_synced=False)
        draft_id = make_dataset(user, doi=None, title="Local one").id
    login()

    body = test_client.get("/datasets/list").data.decode()
    text = _content(body, 'class="card dataset-list"', 'id="dataset-list-config"')
    page = _text(test_client.get(f"/datasets/{draft_id}/draft/").data.decode())

    for words in (
        "Published",
        "Drafts",
        "DOI",
        "Your latest changes are saved here but are not on Zenodo yet.",
        "Send changes to Zenodo",
        "Send your changes to Zenodo",
        "Publish on Zenodo",
        "Zenodo mints a DOI for it",
        "its DOI has to keep leading to it",
    ):
        assert words in text, words
    assert not re.search(r"(?i)\bunsynchronized\b|\bsync now\b", text), text
    assert (
        "This dataset is a draft. Only you see it until you publish it on Zenodo."
        in page
    )
