"""How the REST API meets apikeys: the scopes this feature registers, and the
upload reading a token from every header apikeys accepts, not only one."""

import pytest
from splent_framework.hooks.template_hooks import get_template_hooks

from splent_io.splent_feature_apikeys.scopes import (
    offered_scopes,
    registered_scopes,
    scope_label,
)
from splent_io.splent_feature_dataset.hooks import home_datasets

UPLOAD_URL = "/api/v1/datasets/upload"


@pytest.fixture
def offer_every_scope(test_client, monkeypatch):
    """Whatever the product narrows its offer to, these tests see it all."""
    monkeypatch.setitem(test_client.application.config, "APIKEYS_SCOPES", [])
    monkeypatch.setitem(test_client.application.config, "APIKEYS_HEADER_ALIASES", [])


def _token(test_client, make_user, scopes):
    from splent_io.splent_feature_apikeys.services import ApiTokenService

    with test_client.application.app_context():
        user = make_user()
        _row, plaintext = ApiTokenService().mint(user, "test", scopes, 30)
        return plaintext


# ── the scopes ───────────────────────────────────────────────────────────────


def test_the_api_scopes_are_registered_with_what_they_allow(test_client):
    assert {"read_dataset", "write_dataset"} <= set(registered_scopes())
    assert str(scope_label("read_dataset")) == "Read datasets and their files"
    assert str(scope_label("write_dataset")) == "Upload, publish and version datasets"


def test_a_token_can_be_granted_the_api_scopes(
    test_client, make_user, offer_every_scope
):
    with test_client.application.app_context():
        assert {"read_dataset", "write_dataset"} <= set(offered_scopes())

    assert _token(test_client, make_user, ["read_dataset", "write_dataset"])


# ── the upload reads the token wherever apikeys does ─────────────────────────


def test_the_upload_reads_a_bearer_token(test_client, offer_every_scope):
    """It looked for X-API-Key only, so a Bearer token was taken for an
    anonymous caller and answered with the sign-in payload."""
    response = test_client.post(
        UPLOAD_URL, headers={"Authorization": "Bearer splent_not_issued"}
    )

    assert response.status_code == 403
    assert response.get_json()["code"] == "invalid_token"


def test_the_upload_reads_a_product_alias_header(
    test_client, monkeypatch, offer_every_scope
):
    monkeypatch.setitem(
        test_client.application.config, "APIKEYS_HEADER_ALIASES", ["X-API-Key"]
    )

    response = test_client.post(UPLOAD_URL, headers={"X-API-Key": "splent_not_issued"})

    assert response.status_code == 403
    assert response.get_json()["code"] == "invalid_token"


def test_the_upload_wants_the_write_scope(test_client, make_user, offer_every_scope):
    token = _token(test_client, make_user, ["read_dataset"])

    response = test_client.post(
        UPLOAD_URL, headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 403
    assert response.get_json()["code"] == "insufficient_scope"


def test_the_upload_without_a_token_or_session_asks_to_sign_in(
    test_client, offer_every_scope
):
    response = test_client.post(UPLOAD_URL)

    assert response.status_code == 401
    assert response.get_json()["authenticated"] is False


def test_a_header_the_product_does_not_name_is_no_token(test_client, offer_every_scope):
    response = test_client.post(UPLOAD_URL, headers={"X-API-Key": "splent_not_issued"})

    assert response.status_code == 401
    assert response.get_json()["authenticated"] is False


# ── the home page section ────────────────────────────────────────────────────


def test_the_top_datasets_go_in_the_standard_home_slot(test_client):
    assert home_datasets in get_template_hooks("home.section")
    assert home_datasets not in get_template_hooks("home.main")
