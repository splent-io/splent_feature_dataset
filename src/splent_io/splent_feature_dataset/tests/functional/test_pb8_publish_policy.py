"""Who publishes (PB-8, D4): DATASET_PUBLISH_POLICY and DATASET_PUBLISH_PAUSED
(policy.py), through every way a dataset gets published.

- open: as before (the other tests run on an open hub, conftest.py).
- verified: an owner whose address is not confirmed reaches no provider,
  by any route: the web's publish step and new version answer auth's 403,
  API v1's publish and new-version a 423 email_unconfirmed, and the upload
  and the edit never publish anyway (DS-4).
- curated: as verified, and an account the reviewer does not trust sends
  its dataset to review: submitted, nothing sent to the provider, until a
  reviewer approves it. A hub with no reviewer publishes nothing.
- paused: API v1 answers 423 publication_paused with Retry-After and
  changes nothing, which the marketplace's client reads as a refusal
  (MIG-14), and the web sends the dataset to review.

The reviewer is the test's (providers.FakeReviewer), and so is the provider
(providers.FakeProvider).
"""

import io
from types import SimpleNamespace

import pytest
from splent_framework.db import db

from splent_io.splent_feature_dataset.tests.functional.test_api_publication import (
    MODEL,
    MarketplaceClient,
    Rejected,
)

PASSWORD = "secret-123456"
LEGACY = "legacy@example.com"


@pytest.fixture(autouse=True)
def _a_hub_that_takes_the_files(test_client, monkeypatch):
    """Every scope offered, X-API-Key read, and a file of any kind taken:
    these tests are about who publishes, whatever the product narrows."""
    config = test_client.application.config
    monkeypatch.setitem(config, "APIKEYS_SCOPES", [])
    monkeypatch.setitem(config, "APIKEYS_HEADER_ALIASES", ["X-API-Key"])
    monkeypatch.setitem(config, "HUBFILE_FILE_EXTENSIONS", ["*"])


@pytest.fixture
def policy(test_client, monkeypatch):
    """Set the hub's policy, and whether publication is paused."""

    def _set(value, paused=False):
        config = test_client.application.config
        monkeypatch.setitem(config, "DATASET_PUBLISH_POLICY", value)
        monkeypatch.setitem(config, "DATASET_PUBLISH_PAUSED", paused)

    return _set


@pytest.fixture
def owner(test_client):
    """An account that signs in on the web and holds a token that writes:
    confirmed, or carried over from an older site with its address
    unconfirmed (the only kind that signs in unconfirmed)."""
    ApiTokenService = pytest.importorskip(
        "splent_io.splent_feature_apikeys.services"
    ).ApiTokenService
    from splent_io.splent_feature_auth.repositories import UserRepository

    def _make(email="ada@example.com", confirmed=True):
        with test_client.application.app_context():
            user = UserRepository().create(
                email=email,
                password=PASSWORD,
                account_origin="legacy_v2",
            )
            # A token that writes waits for the address (apikeys): it is
            # minted first, as the keys carried over from 2.12 were.
            _row, token = ApiTokenService().mint(
                user, "test", ["read_dataset", "write_dataset"], 30
            )
            if not confirmed:
                user.email_verified_at = None
                db.session.commit()
            return SimpleNamespace(id=user.id, email=email, token=token)

    return _make


@pytest.fixture
def draft_of(test_client, make_dataset, store_file):
    """A draft with a file, of the account ``owner`` made."""
    from splent_io.splent_feature_auth.models import User

    def _make(account, title="A draft"):
        with test_client.application.app_context():
            draft = make_dataset(
                db.session.get(User, account.id), doi=None, title=title
            )
            store_file(draft)
            return draft.id

    return _make


@pytest.fixture
def published_of(test_client, make_dataset):
    """A published dataset of ``account``, at the test's provider."""
    from splent_io.splent_feature_auth.models import User

    def _make(account):
        with test_client.application.app_context():
            dataset = make_dataset(
                db.session.get(User, account.id), title="Published", provider="fake"
            )
            return dataset.id

    return _make


def _login(test_client, account):
    test_client.post("/login", data={"email": account.email, "password": PASSWORD})


def _sync(test_client, dataset_id):
    return test_client.post(f"/datasets/sync/{dataset_id}", data={"confirm": "1"})


def _api_publish(test_client, account, dataset_id, **headers):
    return test_client.post(
        f"/api/v1/datasets/{dataset_id}/publish",
        headers={"Authorization": f"Bearer {account.token}", **headers},
    )


def _api_new_version(test_client, account, dataset_id):
    return test_client.post(
        f"/api/v1/datasets/{dataset_id}/new-version",
        headers={"Authorization": f"Bearer {account.token}"},
        data={"file": (io.BytesIO(MODEL.encode()), "model.uvl")},
        content_type="multipart/form-data",
    )


def _web_new_version(test_client, dataset_id):
    return test_client.post(
        f"/dataset/{dataset_id}/new-version",
        data={"file": (io.BytesIO(MODEL.encode()), "model.uvl")},
        content_type="multipart/form-data",
    )


def _status(test_client, dataset_id) -> str:
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        return db.session.get(DataSet, dataset_id).status


def _versions_of(test_client, dataset_id) -> int:
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        return DataSet.query.filter_by(dataset_origin_id=dataset_id).count()


# ── verified ─────────────────────────────────────────────────────────────────


def test_under_verified_an_unconfirmed_owner_reaches_no_provider_by_any_route(
    test_client, policy, owner, draft_of, published_of, provider, stage
):
    """The six ways version 2.12 published (A13-01): the upload with a type
    that published, the publish step, the web's new version, API v1's
    publish and new-version, and the edit of a draft into a published one."""
    policy("verified")
    account = owner(confirmed=False)
    draft = draft_of(account)
    published = published_of(account)
    _login(test_client, account)

    # The web's publish step and new version: auth's 403, with where to
    # confirm the address.
    for response in (
        _sync(test_client, draft),
        _web_new_version(test_client, published),
    ):
        assert response.status_code == 403
        assert response.get_json()["code"] == "email_unconfirmed"
    # API v1's publish and new-version: a 423 that says why.
    for response in (
        _api_publish(test_client, account, draft),
        _api_new_version(test_client, account, published),
    ):
        assert response.status_code == 423
        body = response.get_json()
        assert body["code"] == body["error"] == "email_unconfirmed"
        assert "Confirm the email address" in body["message"]
    # The upload that once published, and the edit that did: drafts still.
    from splent_io.splent_feature_auth.models import User

    with test_client.application.app_context():
        upload_id, parts = stage(db.session.get(User, account.id))
    created = test_client.post(
        "/datasets/upload",
        data={
            "title": "Uploaded",
            "description": "d",
            "dataset_type": "zenodo",
            "authors[0][name]": "Lovelace, Ada",
            "authors[0][myself]": "1",
            "upload_id": upload_id,
            "upload_parts[]": parts,
        },
    )
    assert created.status_code == 200, created.get_data(as_text=True)
    edited = test_client.post(
        f"/dataset/edit/{draft}",
        data={"title": "Edited", "description": "d", "dataset_type": "zenodo"},
    )
    assert edited.status_code in (200, 302)
    assert _status(test_client, created.get_json()["dataset_id"]) == "draft"

    assert provider.calls == []
    assert _status(test_client, draft) == "draft"
    assert _versions_of(test_client, published) == 0


def test_under_verified_a_confirmed_owner_publishes_through_the_api(
    test_client, policy, owner, draft_of, provider
):
    policy("verified")
    account = owner()
    draft = draft_of(account)

    response = _api_publish(test_client, account, draft)

    assert response.status_code == 200
    assert provider.names() == ["create", "upload", "publish"]


def test_an_open_hub_publishes_an_unconfirmed_token_as_v1_always_did(
    test_client, policy, owner, draft_of, provider
):
    """CO-1: open asks the API nothing of the address."""
    policy("open")
    account = owner(confirmed=False)

    response = _api_publish(test_client, account, draft_of(account))

    assert response.status_code == 200


# ── curated ──────────────────────────────────────────────────────────────────


def test_under_curated_an_account_not_trusted_sends_its_dataset_to_review(
    test_client, policy, owner, draft_of, provider, reviewer
):
    from splent_io.splent_feature_dataset.signals import dataset_submitted

    policy("curated")
    account = owner()
    draft = draft_of(account)
    _login(test_client, account)
    submitted = []

    def heard(sender, dataset, **kwargs):
        submitted.append(dataset.id)

    # Only this test's listener goes when it ends: the reviewer's stay.
    dataset_submitted.connect(heard)
    try:
        response = _sync(test_client, draft)
    finally:
        dataset_submitted.disconnect(heard)

    assert response.status_code == 202
    body = response.get_json()
    assert body["status"] == "submitted"
    assert "sent for review" in body["message"]
    assert _status(test_client, draft) == "submitted"
    assert submitted == [draft]
    # Nothing reached the provider: it is not published until approved.
    assert provider.calls == []
    # Sending it again changes nothing, and says it waits.
    again = _sync(test_client, draft)
    assert again.status_code == 202
    assert provider.calls == []


def test_under_curated_the_api_answers_423_with_where_to_follow_it(
    test_client, policy, owner, draft_of, provider, reviewer
):
    policy("curated")
    account = owner()
    draft = draft_of(account)

    response = _api_publish(test_client, account, draft)

    assert response.status_code == 423
    body = response.get_json()
    assert body["code"] == "publication_under_review"
    assert body["status"] == "submitted"
    assert body["dataset_id"] == draft
    assert body["status_url"].endswith(f"/api/v1/datasets/{draft}")
    assert provider.calls == []
    # Asked again while it waits: the same answer.
    assert _api_publish(test_client, account, draft).status_code == 423


def test_under_curated_a_trusted_account_publishes_at_once(
    test_client, policy, owner, draft_of, provider, reviewer
):
    policy("curated")
    account = owner()
    reviewer.trusted.add(account.id)

    response = _api_publish(test_client, account, draft_of(account))

    assert response.status_code == 200
    assert provider.names() == ["create", "upload", "publish"]


def test_under_curated_an_unconfirmed_owner_is_not_sent_to_review_either(
    test_client, policy, owner, draft_of, provider, reviewer
):
    policy("curated")
    account = owner(confirmed=False)
    reviewer.trusted.add(account.id)
    draft = draft_of(account)

    response = _api_publish(test_client, account, draft)

    assert response.status_code == 423
    assert response.get_json()["code"] == "email_unconfirmed"
    assert _status(test_client, draft) == "draft"


def test_under_curated_a_new_version_waits_for_review_too(
    test_client, policy, owner, published_of, provider, reviewer
):
    policy("curated")
    account = owner()
    published = published_of(account)

    response = _api_new_version(test_client, account, published)

    assert response.status_code == 423
    body = response.get_json()
    assert body["code"] == "publication_under_review"
    assert body["dataset_id"] != published
    assert _status(test_client, body["dataset_id"]) == "submitted"
    assert provider.calls == []


def test_a_curated_hub_without_a_reviewer_publishes_nothing(
    test_client, policy, owner, draft_of, provider, no_reviewer
):
    policy("curated")
    account = owner()
    draft = draft_of(account)

    response = _api_publish(test_client, account, draft)

    assert response.status_code == 423
    assert response.get_json()["code"] == "publication_review_unavailable"
    assert _status(test_client, draft) == "draft"
    assert provider.calls == []


def test_an_approved_dataset_is_published_as_it_stands(
    test_client, policy, owner, draft_of, provider, reviewer
):
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.services import DataSetService

    policy("curated")
    account = owner()
    draft = draft_of(account)
    _api_publish(test_client, account, draft)

    with test_client.application.app_context():
        dataset = db.session.get(DataSet, draft)
        DataSetService().approve_submission(dataset)

    # The testing executor runs it before approve_submission answers.
    assert _status(test_client, draft) == "published"
    assert provider.names() == ["create", "upload", "publish"]
    # And API v1 answers for it as for any published dataset.
    detail = test_client.get(
        f"/api/v1/datasets/{draft}",
        headers={"Authorization": f"Bearer {account.token}"},
    )
    assert detail.get_json()["status"] == "published"


def test_a_rejected_dataset_is_a_draft_again(
    test_client, policy, owner, draft_of, provider, reviewer
):
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.services import DataSetService

    policy("curated")
    account = owner()
    draft = draft_of(account)
    _api_publish(test_client, account, draft)

    with test_client.application.app_context():
        DataSetService().reject_submission(db.session.get(DataSet, draft))

    assert _status(test_client, draft) == "draft"
    assert provider.calls == []


def test_its_owner_takes_it_back_from_review_to_change_it(
    test_client, policy, owner, draft_of, provider, reviewer
):
    from splent_io.splent_feature_dataset.signals import dataset_submission_cancelled

    policy("curated")
    account = owner()
    draft = draft_of(account)
    _login(test_client, account)
    _sync(test_client, draft)
    # While it waits, it stays as it was sent.
    assert test_client.post(f"/dataset/edit/{draft}", data={}).status_code == 403
    cancelled = []

    def heard(sender, dataset, **kwargs):
        cancelled.append(dataset.id)

    dataset_submission_cancelled.connect(heard)
    try:
        response = test_client.post(f"/datasets/{draft}/cancel-submission")
    finally:
        dataset_submission_cancelled.disconnect(heard)

    assert response.status_code == 302
    assert _status(test_client, draft) == "draft"
    assert cancelled == [draft]
    assert test_client.get(f"/dataset/edit/{draft}").status_code == 200


def test_a_reviewer_reads_what_waits_for_review_and_nobody_else_does(
    test_client, policy, owner, draft_of, provider, reviewer
):
    policy("curated")
    account = owner()
    draft = draft_of(account)
    _api_publish(test_client, account, draft)
    curator = owner("curator@example.com")
    stranger = owner("stranger@example.com")
    reviewer.reviewers.add(curator.id)

    _login(test_client, stranger)
    assert test_client.get(f"/datasets/unsynchronized/{draft}/").status_code == 404
    test_client.get("/logout")
    _login(test_client, curator)
    assert test_client.get(f"/datasets/unsynchronized/{draft}/").status_code == 200


# ── paused ───────────────────────────────────────────────────────────────────


def test_while_paused_the_api_answers_423_and_changes_nothing(
    test_client, policy, owner, draft_of, published_of, provider, reviewer
):
    policy("curated", paused=True)
    account = owner()
    reviewer.trusted.add(account.id)
    draft = draft_of(account)
    published = published_of(account)

    for response in (
        _api_publish(test_client, account, draft),
        _api_new_version(test_client, account, published),
    ):
        assert response.status_code == 423
        assert response.headers["Retry-After"] == "3600"
        body = response.get_json()
        # frozen_urls rows 9-10: {"error": "publication_paused"}.
        assert body["error"] == "publication_paused"
        assert "paused" in body["message"]

    assert provider.calls == []
    assert _status(test_client, draft) == "draft"
    assert _versions_of(test_client, published) == 0


def test_while_paused_the_marketplace_reads_a_refusal_not_an_unknown(
    test_client, policy, owner, provider, monkeypatch
):
    """MIG-14: a 4xx is a refusal the SPL registry's client may send again; a 5xx of a call
    that mints would leave its release undetermined."""
    account = owner()
    marketplace = MarketplaceClient(test_client, account.token)
    author = {"name": "Lovelace, Ada"}
    draft = marketplace.upload(MODEL.encode(), "model.uvl", "A line", "d", [author])
    published = marketplace.publish(draft["dataset_id"])
    policy("open", paused=True)

    with pytest.raises(Rejected) as publish_refused:
        marketplace.publish(
            marketplace.upload(MODEL.encode(), "two.uvl", "Two", "d", [author])[
                "dataset_id"
            ]
        )
    with pytest.raises(Rejected) as version_refused:
        marketplace.new_version(published["dataset_id"], MODEL.encode(), "model.uvl")

    assert publish_refused.value.args == (423,)
    assert version_refused.value.args == (423,)


def test_while_paused_the_web_sends_it_to_review(
    test_client, policy, owner, draft_of, provider, reviewer
):
    policy("open", paused=True)
    account = owner()
    draft = draft_of(account)
    _login(test_client, account)

    response = _sync(test_client, draft)

    assert response.status_code == 202
    assert response.get_json()["status"] == "submitted"
    assert provider.calls == []


def test_while_paused_a_hub_without_a_reviewer_holds_the_web_too(
    test_client, policy, owner, draft_of, provider, no_reviewer
):
    policy("open", paused=True)
    account = owner()
    draft = draft_of(account)
    _login(test_client, account)

    response = _sync(test_client, draft)

    assert response.status_code == 423
    assert response.get_json()["code"] == "publication_paused"
    assert _status(test_client, draft) == "draft"


def test_what_is_approved_while_paused_is_published_once_it_opens(
    test_client, policy, owner, draft_of, provider, reviewer
):
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.publishing import APPROVED, PublishDataset
    from splent_io.splent_feature_dataset.services import DataSetService

    policy("curated", paused=True)
    account = owner()
    draft = draft_of(account)
    _login(test_client, account)
    _sync(test_client, draft)

    with test_client.application.app_context():
        outcome = DataSetService().approve_submission(db.session.get(DataSet, draft))
    assert outcome.state == APPROVED
    assert _status(test_client, draft) == "approved"
    assert provider.calls == []

    policy("curated", paused=False)
    with test_client.application.app_context():
        report = PublishDataset().reconcile()

    assert [entry["dataset_id"] for entry in report["started"]] == [draft]
    assert _status(test_client, draft) == "published"


def test_a_423_keeps_its_idempotency_key_pending(
    test_client, policy, owner, draft_of, provider, reviewer
):
    """Sent again with the same key once it is published, the call answers
    the publication, not the 423 it got while it waited."""
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.services import DataSetService

    policy("curated")
    account = owner()
    draft = draft_of(account)
    key = {"Idempotency-Key": "release-1"}
    assert _api_publish(test_client, account, draft, **key).status_code == 423
    with test_client.application.app_context():
        DataSetService().approve_submission(db.session.get(DataSet, draft))

    response = _api_publish(test_client, account, draft, **key)

    assert response.status_code == 200
    assert response.get_json()["dataset_id"] == draft
