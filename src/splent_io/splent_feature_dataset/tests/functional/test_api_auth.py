"""How the REST API meets apikeys: the scopes this feature registers while it
serves API v1 itself, and the upload reading a token from every header
apikeys accepts, not only one. The calls hold whoever serves v1, this feature
or dataset_api."""

import subprocess
import sys

import pytest
from splent_framework.hooks.template_hooks import get_template_hooks

from splent_io.splent_feature_dataset import _register_api_scopes, sign_in_links
from splent_io.splent_feature_dataset.hooks import home_datasets

# apikeys is optional, and all of this is about it.
scope_registry = pytest.importorskip("splent_io.splent_feature_apikeys.scopes")
default_scopes = scope_registry.default_scopes
offered_scopes = scope_registry.offered_scopes
registered_scopes = scope_registry.registered_scopes
scope_label = scope_registry.scope_label

UPLOAD_URL = "/api/v1/datasets/upload"


@pytest.fixture
def scopes_of_dataset(test_client):
    """The scopes this feature registers while it serves API v1 itself. In a
    product with dataset_api they are its aliases, which its own tests
    cover."""
    if "dataset.api_upload_dataset" not in test_client.application.view_functions:
        pytest.skip("dataset_api serves API v1 and registers its scopes")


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


def test_the_api_scopes_are_registered_with_what_they_allow(
    test_client, scopes_of_dataset
):
    assert {"read_dataset", "write_dataset"} <= set(registered_scopes())
    assert str(scope_label("read_dataset")) == "Read datasets and their files"
    assert str(scope_label("write_dataset")) == "Upload, publish and version datasets"


def test_a_token_can_be_granted_the_api_scopes(
    test_client, make_user, offer_every_scope, scopes_of_dataset
):
    with test_client.application.app_context():
        assert {"read_dataset", "write_dataset"} <= set(offered_scopes())

    assert _token(test_client, make_user, ["read_dataset", "write_dataset"])


def test_the_write_scope_is_offered_but_never_a_default(
    test_client, monkeypatch, offer_every_scope, scopes_of_dataset
):
    monkeypatch.setitem(test_client.application.config, "APIKEYS_DEFAULT_SCOPES", [])

    with test_client.application.app_context():
        assert "write_dataset" in offered_scopes()
        assert "write_dataset" not in default_scopes()
        assert "read_dataset" in default_scopes()


def test_a_token_asked_without_scopes_cannot_write(
    test_client, monkeypatch, make_user, offer_every_scope, scopes_of_dataset
):
    from splent_io.splent_feature_apikeys.services import ApiTokenService

    monkeypatch.setitem(test_client.application.config, "APIKEYS_DEFAULT_SCOPES", [])
    with test_client.application.app_context():
        user = make_user()
        row, _plaintext = ApiTokenService().mint(user, "no choice", None, 30)

        assert "read_dataset" in row.scope_list
        assert "write_dataset" not in row.scope_list


@pytest.fixture
def saved_scopes():
    """The registry as the product left it, restored after the test."""
    saved = dict(scope_registry._scopes)
    yield
    scope_registry._scopes.clear()
    scope_registry._scopes.update(saved)


def test_the_write_scope_is_never_registered_as_a_default(monkeypatch, saved_scopes):
    """The scope registry and its default argument come in one apikeys
    release. A register_api_scope that cannot take the argument is not one
    to fall back on, since it would make write_dataset a default."""
    registered = {}

    def register_without_default(name, label=None, order=100):
        registered[name] = label

    monkeypatch.setattr(scope_registry, "register_api_scope", register_without_default)

    with pytest.raises(TypeError):
        _register_api_scopes()

    assert "write_dataset" not in registered


def test_an_apikeys_without_the_scope_registry_does_not_stop_the_app():
    """In a fresh interpreter, since this one imported the feature already.
    None in sys.modules makes the import fail as it does with an apikeys
    release that predates scopes.py. The app starts, registers nothing and
    says so in the log."""
    code = (
        "import sys\n"
        "sys.modules['splent_io.splent_feature_apikeys.scopes'] = None\n"
        "import splent_io.splent_feature_dataset as feature\n"
        "feature._register_api_scopes()\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=300
    )

    assert result.returncode == 0, result.stderr
    assert "apikeys has no scope registry" in result.stderr
    assert "read_dataset and write_dataset are not registered" in result.stderr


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


def test_the_sign_in_answer_names_the_site_and_the_way_in(
    test_client, monkeypatch, offer_every_scope
):
    monkeypatch.setitem(
        test_client.application.config, "DATASET_PUBLISHER_NAME", "Model Archive"
    )

    data = test_client.post(UPLOAD_URL).get_json()

    assert data["message"] == "You need to sign in before uploading to Model Archive."
    assert data["login_url"].endswith("/login")


def test_the_sign_in_answer_carries_the_shared_links(test_client, offer_every_scope):
    data = test_client.post(UPLOAD_URL).get_json()

    with test_client.application.test_request_context():
        links = sign_in_links()
    assert set(data) == {"authenticated", "message", *links}
    assert {key: data[key] for key in links} == links


@pytest.mark.parametrize(
    "blueprint, key", [("signup", "signup_url"), ("orcid", "orcid_url")]
)
def test_a_product_with_sign_up_or_orcid_links_it(
    test_client, offer_every_scope, blueprint, key
):
    """Asked of the feature the product loads, not of the endpoint the link
    is built from, so a renamed endpoint fails here instead of dropping the
    link."""
    if blueprint not in test_client.application.blueprints:
        pytest.skip(f"the product has no {blueprint}")

    data = test_client.post(UPLOAD_URL).get_json()

    assert data[key].startswith("http")


def test_a_header_the_product_does_not_name_is_no_token(test_client, offer_every_scope):
    response = test_client.post(UPLOAD_URL, headers={"X-API-Key": "splent_not_issued"})

    assert response.status_code == 401
    assert response.get_json()["authenticated"] is False


# ── the home page section ────────────────────────────────────────────────────


def test_the_top_datasets_go_in_the_standard_home_slot(test_client):
    assert home_datasets in get_template_hooks("home.section")
    assert home_datasets not in get_template_hooks("home.main")
