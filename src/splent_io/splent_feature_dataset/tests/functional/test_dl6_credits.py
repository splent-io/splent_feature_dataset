"""DL-6 and D18 (a): co-authors and their credits.

The owner decided that co-authors without an account are published with
their name, affiliation and ORCID, on three conditions:

- the depositor declares that they know: the forms ask for it whenever the
  credit names someone but the depositor, the publish dialog of a draft
  that has none (one carried over from version 2.12) asks for it too, and
  the metadata keeps when and by whom;
- a credit linked to an account tells that account, by mail, once the
  dataset is published, and dataset-credits-changed says who each change
  adds and takes away;
- anyone credited asks, from the dataset page, to be taken off or
  corrected, and the request goes by mail to the owner and the
  administrators.

An account that goes leaves its credits as those of a co-author without an
account.
"""

from unittest.mock import patch

import pytest
from splent_framework.db import db

from splent_io.splent_feature_dataset.models import Author, DataSet

DECLARE = "authors_declared"


@pytest.fixture
def sent(monkeypatch):
    """The mails the hub sends, as (to, subject, body, reply_to)."""
    from splent_io.splent_feature_dataset import credits

    mails = []

    class Mail:
        def send(self, to, subject, body, reply_to=None, **kwargs):
            mails.append((to, subject, body, reply_to))
            return True

    monkeypatch.setattr(credits, "_mail", lambda: Mail())
    return mails


def _User():
    from splent_io.splent_feature_auth.models import User

    return User


def _co_author(dataset, name="Hopper, Grace", user_id=None):
    dataset.ds_meta_data.authors.append(Author(name=name, user_id=user_id))
    db.session.commit()


# ── The declaration ──────────────────────────────────────────────────────────


def _upload_form(upload_id, parts, **fields):
    form = {
        "title": "Models",
        "description": "d",
        "dataset_type": "draft",
        "authors[0][family_name]": "Lovelace, Ada",
        "authors[0][myself]": "1",
        "authors[1][family_name]": "Hopper",
        "authors[1][given_name]": "Grace",
        "upload_id": upload_id,
        "upload_parts[]": parts,
    }
    form.update(fields)
    return form


def test_crediting_a_co_author_takes_the_depositors_declaration(
    test_client, make_user, login, stage, storage
):
    with test_client.application.app_context():
        user = make_user()
        user_id = user.id
        upload_id, parts = stage(user)
    login()

    refused = test_client.post("/datasets/upload", data=_upload_form(upload_id, parts))
    declared = test_client.post(
        "/datasets/upload", data=_upload_form(upload_id, parts, **{DECLARE: "1"})
    )

    assert refused.status_code == 400
    assert "co-authors" in refused.get_json()["error"]
    assert declared.status_code == 200, declared.get_json()
    with test_client.application.app_context():
        meta = db.session.get(DataSet, declared.get_json()["dataset_id"]).ds_meta_data
        assert meta.authors_declared_at is not None
        assert meta.authors_declared_by_id == user_id
        assert [(a.name, a.user_id) for a in meta.authors] == [
            ("Lovelace, Ada", user_id),
            ("Hopper, Grace", None),
        ]


def test_an_edit_asks_again_only_when_it_credits_someone_new(
    test_client, make_user, make_dataset, login
):
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user(), doi=None).id
    login()

    def edit(**fields):
        return test_client.post(
            f"/dataset/edit/{dataset_id}",
            data={
                "title": "Edited",
                "description": "d",
                "authors[0][family_name]": "Ada Lovelace",
                "authors[0][affiliation]": "Analytical Engine",
                "authors[0][orcid]": "0000-0002-1825-0097",
                "authors[0][myself]": "1",
                **fields,
            },
            headers={"X-Requested-With": "XMLHttpRequest"},
        )

    # The same credit, its owner alone: nothing to declare.
    assert edit().status_code == 200
    new = {"authors[1][family_name]": "Hopper", "authors[1][given_name]": "Grace"}
    refused = edit(**new)
    declared = edit(**new, **{DECLARE: "1"})
    # The credit as it was declared: not asked again.
    again = edit(**new)

    assert refused.status_code == 400
    assert declared.status_code == 200, declared.get_json()
    assert again.status_code == 200, again.get_json()


def test_the_publish_dialog_asks_for_the_declaration_a_draft_lacks(
    test_client, make_user, make_dataset, store_file, login, provider
):
    """A draft carried over from version 2.12 credits co-authors with no
    declaration: its publish dialog takes it."""
    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None)
        store_file(draft)
        _co_author(draft)
        draft_id = draft.id
    login()

    page = test_client.get("/datasets/list").data.decode()
    refused = test_client.post(f"/datasets/sync/{draft_id}", data={"confirm": "1"})
    published = test_client.post(
        f"/datasets/sync/{draft_id}", data={"confirm": "1", DECLARE: "1"}
    )

    assert 'data-needs-declaration="1"' in page
    assert refused.status_code == 400
    assert refused.get_json()["code"] == "authors_undeclared"
    assert published.status_code == 200, published.get_json()
    with test_client.application.app_context():
        assert db.session.get(DataSet, draft_id).ds_meta_data.authors_declared_at


def test_api_v1_takes_the_declaration_when_the_call_sends_it(
    test_client, make_user, make_dataset, store_file, provider
):
    ApiTokenService = pytest.importorskip(
        "splent_io.splent_feature_apikeys.services"
    ).ApiTokenService

    with test_client.application.app_context():
        user = make_user()
        draft = make_dataset(user, doi=None)
        store_file(draft)
        _co_author(draft)
        draft_id = draft.id
        _row, token = ApiTokenService().mint(user, "t", ["write_dataset"], 30)
        user_id = user.id

    response = test_client.post(
        f"/api/v1/datasets/{draft_id}/publish",
        headers={"Authorization": f"Bearer {token}"},
        data={DECLARE: "true"},
    )

    assert response.status_code == 200, response.get_json()
    with test_client.application.app_context():
        meta = db.session.get(DataSet, draft_id).ds_meta_data
        assert meta.authors_declared_by_id == user_id


# ── Who a credit names: the signal, and the notices ──────────────────────────


def test_a_change_of_the_credit_says_who_it_adds_and_takes_away(
    test_client, make_user, make_dataset, login
):
    from splent_io.splent_feature_dataset.signals import dataset_credits_changed

    with test_client.application.app_context():
        owner_id = make_user().id
        dataset_id = make_dataset(db.session.get(_User(), owner_id), doi=None).id
    login()
    seen = []

    def listener(sender, dataset, added, removed, **kwargs):
        seen.append((dataset.id, added, removed))

    dataset_credits_changed.connect(listener)
    try:
        test_client.post(
            f"/dataset/edit/{dataset_id}",
            data={
                "title": "t",
                "description": "d",
                "authors[0][family_name]": "Hopper",
                "authors[0][given_name]": "Grace",
                DECLARE: "1",
            },
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
    finally:
        dataset_credits_changed.disconnect(listener)

    assert seen == [
        (
            dataset_id,
            [{"name": "Hopper, Grace", "orcid": None, "user_id": None}],
            [
                {
                    "name": "Ada Lovelace",
                    "orcid": "0000-0002-1825-0097",
                    "user_id": owner_id,
                }
            ],
        )
    ]


def test_a_published_dataset_tells_the_accounts_it_credits(
    test_client, make_user, make_dataset, store_file, provider, sent
):
    from splent_io.splent_feature_dataset.publishing import PublishDataset

    with test_client.application.app_context():
        owner = make_user()
        grace = make_user("grace@example.com")
        draft = make_dataset(owner, doi=None)
        store_file(draft)
        _co_author(draft, user_id=grace.id)
        _co_author(draft, name="Turing, Alan")
        draft_id = draft.id

        PublishDataset().publish(draft)

    # Grace's account, and nobody else: the owner knows, Alan has no account.
    [(to, subject, body, _reply)] = sent
    assert to == "grace@example.com"
    assert "credited" in subject
    assert f"/datasets/{draft_id}/authorship-claim" in body


def test_an_anonymous_dataset_tells_nobody(
    test_client, make_user, make_dataset, store_file, provider, sent
):
    from splent_io.splent_feature_dataset.publishing import PublishDataset

    with test_client.application.app_context():
        grace = make_user("grace@example.com")
        draft = make_dataset(make_user(), doi=None, dataset_anonymous=True)
        store_file(draft)
        _co_author(draft, user_id=grace.id)
        draft.ds_meta_data.conceal_authors()
        db.session.commit()

        PublishDataset().publish(draft)

    assert sent == []


# ── The claim channel ────────────────────────────────────────────────────────


@pytest.fixture
def admin(test_client, make_user):
    with test_client.application.app_context():
        user = make_user("admin@example.com")
        user.role = "admin"
        db.session.commit()


def _claim(**fields):
    return {
        "name": "Grace Hopper",
        "email": "grace@navy.example",
        "kind": "remove",
        "author": "Ada Lovelace",
        "message": "I did not write this.",
        **fields,
    }


def test_anyone_credited_asks_to_be_taken_off(
    test_client, make_user, make_dataset, admin, sent
):
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user()).id

    page = test_client.get("/doi/10.1234/test1/").data.decode()
    form = test_client.get(f"/datasets/{dataset_id}/authorship-claim")
    response = test_client.post(
        f"/datasets/{dataset_id}/authorship-claim", data=_claim()
    )

    assert f"/datasets/{dataset_id}/authorship-claim" in page
    assert form.status_code == 200
    assert response.status_code == 200
    assert "Your request was sent" in response.data.decode()
    [(to, subject, body, reply_to)] = sent
    assert to == ["ada@example.com", "admin@example.com"]
    assert reply_to == "grace@navy.example"
    assert "Take me off the authors" in body
    assert "About the author: Ada Lovelace" in body
    assert "I did not write this." in body


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"email": "not an address"}, "an address to answer you at"),
        ({"message": "  "}, "Say what is wrong"),
        ({"kind": "everything"}, "Choose what you ask for"),
    ],
)
def test_a_claim_that_says_too_little_is_not_sent(
    test_client, make_user, make_dataset, sent, fields, message
):
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user()).id

    response = test_client.post(
        f"/datasets/{dataset_id}/authorship-claim", data=_claim(**fields)
    )

    assert response.status_code == 400
    assert message in response.data.decode()
    assert sent == []


def test_a_bot_that_fills_every_field_sends_nothing(
    test_client, make_user, make_dataset, sent
):
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user()).id

    response = test_client.post(
        f"/datasets/{dataset_id}/authorship-claim",
        data=_claim(website="https://spam.example"),
    )

    assert response.status_code == 400
    assert sent == []


def test_a_draft_takes_no_claim(test_client, make_user, make_dataset, sent):
    with test_client.application.app_context():
        draft_id = make_dataset(make_user(), doi=None).id

    assert test_client.get(f"/datasets/{draft_id}/authorship-claim").status_code == 404


# ── An account that goes ─────────────────────────────────────────────────────


def test_an_account_that_goes_leaves_its_credits_without_an_account(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_auth.services import AuthenticationService

    with test_client.application.app_context():
        owner = make_user()
        grace = make_user("grace@example.com")
        dataset = make_dataset(owner)
        _co_author(dataset, user_id=grace.id)
        dataset.ds_meta_data.authors_declared_by_id = grace.id
        db.session.commit()
        meta_id = dataset.ds_meta_data_id

        with patch(
            "splent_io.splent_feature_dataset.credits.notify_credited", return_value=0
        ):
            AuthenticationService().delete_account(grace)

        credit = Author.query.filter_by(
            ds_meta_data_id=meta_id, name="Hopper, Grace"
        ).one()
        assert credit.user_id is None
        assert dataset.ds_meta_data.authors_declared_by_id is None
