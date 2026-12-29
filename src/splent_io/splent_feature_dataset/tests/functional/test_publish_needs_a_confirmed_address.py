"""An account carried over by a migration confirms its address before it
publishes from the web.

It signs in with an address nobody confirmed (auth 1.23, account_origin
legacy_v2), and what it publishes would go out, for good, under whoever
typed that address. The publish step, a new version and the retry of a
sync answer such an account with auth's 403 (code email_unconfirmed, and
where to confirm); an account with a confirmed address goes on. A token's
routes are not asked: the API checks the token (CO-1).
"""

from unittest.mock import patch

import pytest

PASSWORD = "secret-123456"
LEGACY = "legacy@example.com"


@pytest.fixture
def legacy_draft(test_client, make_dataset, store_file):
    """A draft, with a file, and a published dataset of an account carried
    over, address unconfirmed."""
    from splent_io.splent_feature_auth.repositories import UserRepository

    with test_client.application.app_context():
        user = UserRepository().create(
            email=LEGACY,
            password=PASSWORD,
            account_origin="legacy_v2",
            email_verified_at=None,
        )
        assert user.may_act_sensitively() is False
        draft = make_dataset(user, doi=None, title="Legacy draft")
        store_file(draft)
        published = make_dataset(user, doi="10.1234/legacy", title="Legacy")
        return {"user_id": user.id, "draft": draft.id, "published": published.id}


def _refused(response):
    assert response.status_code == 403
    body = response.get_json()
    assert body["code"] == "email_unconfirmed"
    assert "confirm-email" in body["confirm_url"]


def test_an_unconfirmed_carried_over_account_does_not_publish(
    test_client, legacy_draft, login
):
    from splent_io.splent_feature_dataset.publishing import PublishDataset

    login(LEGACY)

    with patch.object(PublishDataset, "request") as publish:
        response = test_client.post(
            f"/datasets/sync/{legacy_draft['draft']}", data={"confirm": "1"}
        )

    _refused(response)
    publish.assert_not_called()


def test_nor_does_it_version_or_resync_a_published_one(
    test_client, legacy_draft, login
):
    from splent_io.splent_feature_dataset.lineage import LineageService

    login(LEGACY)

    with patch.object(LineageService, "open_version") as version:
        _refused(test_client.post(f"/dataset/{legacy_draft['published']}/new-version"))
    version.assert_not_called()
    _refused(test_client.post(f"/datasets/retry-sync/{legacy_draft['published']}"))


def test_once_confirmed_it_publishes(test_client, legacy_draft, login, provider):
    from splent_framework.db import db
    from splent_io.splent_feature_auth.models import User

    with test_client.application.app_context():
        user = db.session.get(User, legacy_draft["user_id"])
        user.mark_email_verified()
        db.session.commit()
    login(LEGACY)

    response = test_client.post(
        f"/datasets/sync/{legacy_draft['draft']}", data={"confirm": "1"}
    )

    assert response.status_code == 200
    assert provider.names() == ["create", "upload", "publish"]


def test_an_account_opened_here_publishes(
    test_client, make_user, make_dataset, store_file, login, provider
):
    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None)
        store_file(draft)
        draft_id = draft.id
    login()

    response = test_client.post(f"/datasets/sync/{draft_id}", data={"confirm": "1"})

    assert response.status_code == 200
    assert provider.names() == ["create", "upload", "publish"]


def test_its_token_still_publishes_through_the_api(test_client, legacy_draft, provider):
    """The API checks the token, not the address (CO-1): a token the account
    holds, as the keys carried over by a migration are, keeps publishing.
    (A new token that writes waits for the address, which apikeys asks.)"""
    from splent_framework.db import db

    ApiTokenService = pytest.importorskip(
        "splent_io.splent_feature_apikeys.services"
    ).ApiTokenService
    from splent_io.splent_feature_auth.models import User

    with test_client.application.app_context():
        user = db.session.get(User, legacy_draft["user_id"])
        user.mark_email_verified()
        db.session.commit()
        _row, token = ApiTokenService().mint(user, "test", ["write_dataset"], 30)
        user.email_verified_at = None
        db.session.commit()
        assert user.may_act_sensitively() is False

    response = test_client.post(
        f"/api/v1/datasets/{legacy_draft['draft']}/publish",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert provider.names() == ["create", "upload", "publish"]
