"""UV-1 (P0): the import by URL reads only where it may.

Regression tests for 04-plancha-uvlhub3.md §4.8 UV-1. /dataset/import?import=
<url>, the flamapy IDE's way in, fetched any http(s) URL from the server: any
host, any address (the hub's own network, the cloud's metadata service),
redirects followed and no size limit.

The F0 patch, done here: only the hosts in DATASET_IMPORT_ALLOWED_HOSTS
(ide.flamapy.org and raw.githubusercontent.com by default), never one that
resolves to a private, loopback or link-local address, no redirects, and at
most DATASET_IMPORT_MAX_BYTES.

The model it fetches is staged in an upload of its own (hubfile's), checked
as every file that comes in is, and nothing is emptied. The import still
fetches on a GET. Taking it to a POST with CSRF, behind the framework's
safe fetch (FW-2), in the uvl feature, is the rewrite of F5: strict xfail.
"""

import io
import urllib.error
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from splent_io.splent_feature_dataset import routes_edit
from splent_io.splent_feature_dataset.services import DatasetMetadataValidationError

F5 = "UV-1 (F5): the import still fetches on a GET"
RAW = "https://raw.githubusercontent.com/acme/models/main/model.uvl"
VALID_UVL = "features\n    Pizza\n        optional\n            Cheese\n"


def _resolving_to(*addresses):
    return patch.object(
        routes_edit.socket,
        "getaddrinfo",
        return_value=[(None, None, None, "", (a, 443)) for a in addresses],
    )


@pytest.fixture
def user(test_client, make_user, storage):
    """An account, by its id: the import stages in an upload of its own."""
    with test_client.application.app_context():
        return SimpleNamespace(id=make_user().id)


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/model.uvl",
        "http://localhost:5000/model.uvl",
        "http://uvlhub_splent_db:3306/model.uvl",
        "https://evil.example.org/model.uvl",
        "file:///etc/passwd.uvl",
    ],
)
def test_a_host_off_the_allowlist_is_refused_before_any_fetch(test_client, user, url):
    with (
        test_client.application.app_context(),
        patch.object(routes_edit, "_fetch_remote_uvl") as fetch,
        pytest.raises(DatasetMetadataValidationError),
    ):
        routes_edit._import_remote_uvl(url, user)

    fetch.assert_not_called()


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.5", "172.18.0.3", "192.168.1.1", "169.254.169.254", "::1"],
)
def test_an_allowed_host_that_resolves_to_a_private_address_is_refused(
    test_client, user, address
):
    with (
        test_client.application.app_context(),
        _resolving_to(address),
        patch.object(routes_edit, "_fetch_remote_uvl") as fetch,
        pytest.raises(DatasetMetadataValidationError, match="not public"),
    ):
        routes_edit._import_remote_uvl(RAW, user)

    fetch.assert_not_called()


def test_an_allowed_public_host_is_imported(test_client, user):
    with (
        test_client.application.app_context(),
        _resolving_to("185.199.108.133"),
        patch.object(
            routes_edit, "_fetch_remote_uvl", return_value=VALID_UVL.encode()
        ) as fetch,
    ):
        upload_id, imported = routes_edit._import_remote_uvl(RAW, user)

    assert imported["name"] == "model.uvl"
    assert len(upload_id) == 32 and imported["part"]
    fetch.assert_called_once()
    assert (
        fetch.call_args.args[1]
        == test_client.application.config["DATASET_IMPORT_MAX_BYTES"]
    )


def test_the_allowlist_is_a_setting(test_client, user, monkeypatch):
    monkeypatch.setitem(
        test_client.application.config,
        "DATASET_IMPORT_ALLOWED_HOSTS",
        ["models.example.org"],
    )
    with (
        test_client.application.app_context(),
        _resolving_to("93.184.216.34"),
        patch.object(routes_edit, "_fetch_remote_uvl", return_value=VALID_UVL.encode()),
    ):
        routes_edit._import_remote_uvl("https://models.example.org/m.uvl", user)
        with pytest.raises(DatasetMetadataValidationError):
            routes_edit._import_remote_uvl(RAW, user)


class _Body(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_the_fetch_stops_at_the_size_limit():
    opener = MagicMock()
    opener.open.return_value = _Body(b"x" * 2048)
    with (
        patch.object(routes_edit.urllib_request, "build_opener", return_value=opener),
        pytest.raises(DatasetMetadataValidationError, match="larger than 1000"),
    ):
        routes_edit._fetch_remote_uvl(RAW, 1000)


def test_the_fetch_follows_no_redirect():
    handler = routes_edit._NoRedirect()
    with pytest.raises(DatasetMetadataValidationError, match="redirect"):
        handler.redirect_request(
            MagicMock(), None, 302, "Found", {}, "http://169.254.169.254/"
        )


def test_the_fetch_builds_its_opener_without_redirects():
    opener = MagicMock()
    opener.open.return_value = _Body(b"features")
    with patch.object(
        routes_edit.urllib_request, "build_opener", return_value=opener
    ) as build:
        assert routes_edit._fetch_remote_uvl(RAW, 1000) == b"features"

    assert routes_edit._NoRedirect in build.call_args.args


def test_an_http_error_reads_as_a_message(test_client, user):
    error = urllib.error.HTTPError(RAW, 404, "Not Found", {}, None)
    with (
        test_client.application.app_context(),
        _resolving_to("185.199.108.133"),
        patch.object(routes_edit, "_fetch_remote_uvl", side_effect=error),
        pytest.raises(DatasetMetadataValidationError, match="HTTP 404"),
    ):
        routes_edit._import_remote_uvl(RAW, user)


# ── F5 ────────────────────────────────────────────────────────────────────────


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=F5)
def test_a_get_of_the_import_page_fetches_nothing(test_client, make_user, login):
    """A GET names the model to import and asks to confirm; the fetch is a
    POST with the form's CSRF token."""
    with test_client.application.app_context():
        make_user()
    login()

    staged = {"name": "model.uvl", "part": "1234", "size": 8}
    with patch.object(
        routes_edit, "_import_remote_uvl", return_value=("a" * 32, staged)
    ) as fetch:
        test_client.get(f"/dataset/import?import={RAW}")

    fetch.assert_not_called()
