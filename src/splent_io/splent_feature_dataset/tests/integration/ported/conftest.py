"""Fixtures for the dataset suite this feature was ported with.

The tests keep their original shapes: a module-scoped client whose database
starts with test@example.com (password test1234) and a profile, and every
outbound HTTP door closed, as their original conftest.py did.

What changed from the original copies, so a reader can line them up:
- Route-module patches name the module that now holds the code: routes (read
  side), routes_edit (forms, dist assets), routes_api (the REST API).
- Services are patched on their class: a SPLENT service_proxy builds a new
  instance on every access, so patching the proxy cannot be undone.
- Indexing is the explore feature's reaction to dataset-published/updated, so
  the tests stub the routes' announcements instead of IndexingService.
- API keys are minted with ApiTokenService.mint; mail goes through
  MailService.send.
- Dropped: the two tests of the original c9d0e1f2a3b4 migration file and the
  one of the original db:delete-dataset command, neither of which exists
  here.
"""

import http.client
import urllib.request

import pytest
import requests.adapters


class OutboundHttpBlocked(RuntimeError):
    """A test tried to reach a real service over HTTP."""


_BLOCKED_MESSAGE = (
    "This test tried to open an outbound HTTP connection to {target}.\n"
    "Publishing to Zenodo mints a permanent DOI that nobody can delete, and a "
    "test run has already done that by accident, so the transport is closed for "
    "the whole suite rather than trusting each test to mock it.\n"
    "Substitute the boundary in your test, for example the zenodo_service or the "
    "function under test, instead of letting the request through. Browser tests "
    "need the selenium grid and are exempt through the e2e marker."
)


def _blocked(target):
    raise OutboundHttpBlocked(_BLOCKED_MESSAGE.format(target=target))


@pytest.fixture(autouse=True)
def block_outbound_http(request):
    """Close the HTTP transport for every test that is not browser driven.

    Mocking at the call site is what the suite relied on before, and it failed
    the moment one test undid a shared patch: the run reached production Zenodo
    and minted three permanent DOIs. A guard one layer below the library cannot
    be undone by accident, because nothing in the application talks to Zenodo
    without going through one of these three doors.

    It owns a PRIVATE MonkeyPatch on purpose. Taking the shared monkeypatch
    fixture would put these patches on the same undo stack as the test's own,
    which is precisely how the accident happened: one undo() reopened the
    transport for everything that ran afterwards.

    The database is untouched: it speaks its own protocol on a raw socket, not
    HTTP, so blocking here never hides an infrastructure problem.
    """
    if request.node.get_closest_marker("e2e") or request.node.get_closest_marker(
        "load"
    ):
        yield
        return

    def send(self, req, *args, **kwargs):
        _blocked(getattr(req, "url", "an unknown URL"))

    def urlopen(url, *args, **kwargs):
        _blocked(getattr(url, "full_url", url))

    def http_request(self, method, url, *args, **kwargs):
        _blocked(f"{self.host}{url}")

    with pytest.MonkeyPatch().context() as guard:
        guard.setattr(requests.adapters.HTTPAdapter, "send", send)
        guard.setattr(urllib.request, "urlopen", urlopen)
        guard.setattr(http.client.HTTPConnection, "request", http_request)
        yield


@pytest.fixture(autouse=True)
def x_api_key_header(test_app, monkeypatch):
    """The header these tests send their API keys in.

    The clients these tests were written for send the token raw in X-API-Key,
    which apikeys reads once a product names that header in
    APIKEYS_HEADER_ALIASES. The tests were written against that convention,
    so they name it themselves, and they offer every registered scope (the
    dataset ones included) whatever the product running the suite narrows
    APIKEYS_SCOPES to, with no cap on the tokens an account holds.
    """
    monkeypatch.setitem(test_app.config, "APIKEYS_HEADER_ALIASES", ["X-API-Key"])
    monkeypatch.setitem(test_app.config, "APIKEYS_SCOPES", [])
    monkeypatch.setitem(test_app.config, "APIKEYS_DEFAULT_SCOPES", [])
    # They mint a token per call on the module's one account, more than the
    # usable tokens apikeys 0.7 lets an account hold: no cap here.
    monkeypatch.setitem(test_app.config, "APIKEYS_MAX_ACTIVE_TOKENS", 0)


@pytest.fixture(scope="module")
def test_client(test_app):
    from splent_framework.db import db
    from splent_framework.fixtures.fixtures import _reset_db

    from splent_io.splent_feature_auth.models import User
    from splent_io.splent_feature_dataset.tests.integration.ported._compat import upper

    try:
        UserProfile = upper("profile.models").UserProfile
    except ImportError:
        UserProfile = None

    with test_app.test_client() as testing_client:
        with test_app.app_context():
            _reset_db()
            user_test = User(email="test@example.com", password="test1234")
            db.session.add(user_test)
            db.session.commit()
            if UserProfile is not None:
                db.session.add(
                    UserProfile(user_id=user_test.id, name="Test", surname="User")
                )
                db.session.commit()

            yield testing_client

            db.session.remove()


@pytest.fixture(scope="session", autouse=True)
def _share_testing_app(test_app):
    from splent_io.splent_feature_dataset.tests.integration.ported import _compat

    _compat._app = test_app
    yield


def pytest_configure(config):
    # The markers the original pytest.ini declared for these modules.
    for marker in ("unit", "integration", "service", "repository"):
        config.addinivalue_line("markers", f"{marker}: ported test level")
