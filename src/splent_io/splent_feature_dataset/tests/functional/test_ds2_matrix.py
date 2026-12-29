"""DS-2: the authorization matrix, every route through the one policy.

A published dataset, a draft and a withdrawn dataset, each with a file on
disk, asked for by a visitor, another account, their owner and an
administrator, at every route that serves them or what comes from them:
the dataset's own pages and download, the REST API, and the files, formats
and labels of hubfile, the UVL layer and factlabel. DatasetAccessPolicy
(access.py) says who may read and who may change each; the answer to
anyone else is a 404, never a 403 that would say the dataset exists, and a
page that needs an account sends a visitor to sign in.
"""

import importlib
from contextlib import contextmanager
from unittest.mock import patch

import pytest


STATES = ("published", "draft", "withdrawn")
CALLERS = ("visitor", "stranger", "owner", "admin")
EMAILS = {
    "stranger": "grace@example.com",
    "owner": "ada@example.com",
    "admin": "root@example.com",
}


def _feature(name: str):
    """A module of a feature stacked on top, loaded by name."""
    return importlib.import_module(f"splent_io.splent_feature_{name}")


def _asks_the_policy(feature: str) -> bool:
    """Whether the release of ``feature`` in this app asks dataset's access
    policy. Those before it (hubfile 0.3, flamapy 0.1, factlabel 0.2) kept a
    copy of the rule and answered 403, and they are what a release of this
    feature is tested with until theirs follow it: their rows wait for them."""
    try:
        return hasattr(_feature(f"{feature}.routes"), "dataset_access")
    except ImportError:
        return False


@contextmanager
def _parsed_labels():
    """factlabel's label of a file, without parsing it, in an app with it."""
    try:
        factlabel = _feature("factlabel.services").FactlabelService
    except ImportError:
        yield
        return
    with (
        patch.object(factlabel, "parse_factlabel", return_value={"name": "m.uvl"}),
        patch.object(factlabel, "record_view"),
    ):
        yield


def _served(app, rule: str) -> bool:
    """Whether the app serves ``rule``, whichever feature does: the formats
    and the LaTeX of a model are the UVL layer's, flamapy's and hubfile's
    up to their 0.3 and 0.5, uvl's after them."""
    return any(r.rule == rule for r in app.url_map.iter_rules())


def _readable(state, caller):
    return {
        "published": True,
        "draft": caller in ("owner", "admin"),
        "withdrawn": caller == "admin",
    }[state]


def _writable(state, caller):
    return caller == "owner" and state != "withdrawn"


@pytest.fixture
def world(test_client, make_user, make_dataset, store_file):
    """The three datasets, one file each, and the four callers' tokens."""
    from splent_framework.db import db
    from splent_framework.services.service_locator import service_proxy

    ApiTokenService = pytest.importorskip(
        "splent_io.splent_feature_apikeys.services"
    ).ApiTokenService

    from splent_io.splent_feature_dataset.services import DataSetService

    with test_client.application.app_context():
        users = {caller: make_user(email) for caller, email in EMAILS.items()}
        users["admin"].role = "admin"
        db.session.commit()
        owner = users["owner"]
        datasets = {
            "published": make_dataset(owner, doi="10.1234/pub", title="Published"),
            "draft": make_dataset(owner, doi=None, title="Draft"),
            "withdrawn": make_dataset(owner, doi="10.1234/gone", title="Gone"),
        }
        files = {}
        storage = service_proxy("StorageService")
        with patch("splent_io.splent_feature_hubfile.tasks.run_task"):
            for state, dataset in datasets.items():
                hubfile = store_file(dataset)
                files[state] = hubfile.id
                # The UVL layer's exports, as its task leaves them.
                for fmt in ("glencoe", "dimacs", "splot"):
                    with storage.writing_derived(hubfile, fmt) as path:
                        with open(path, "w") as f:
                            f.write("p cnf 1 0")
        DataSetService().withdraw(datasets["withdrawn"], "Taken down")
        tokens = {
            caller: ApiTokenService().mint(user, "test", ["read_dataset"], 30)[1]
            for caller, user in users.items()
        }
        return {
            "datasets": {state: d.id for state, d in datasets.items()},
            "files": files,
            "tokens": tokens,
        }


def _web_routes(app, d, f):
    """(path, what a caller allowed to read gets, needs an account, writes)."""
    routes = [
        (f"/datasets/download/{d}", None, False, False),
        (f"/datasets/{d}/qr", "doi", False, False),
        (f"/datasets/export-bibtex/{d}", "doi-or-400", False, False),
        (f"/datasets/unsynchronized/{d}/", "no-doi", True, False),
        (f"/dataset/edit/{d}", None, True, True),
    ]
    if _asks_the_policy("hubfile"):
        routes += [
            (f"/hubfiles/download/{f}", None, False, False),
            (f"/hubfiles/raw/{f}/m.uvl", None, False, False),
            (f"/hubfiles/{f}/workbench-content", None, False, False),
        ]
    if _served(app, "/hubfile/to_latex/<int:file_id>"):
        routes.append((f"/hubfile/to_latex/{f}", None, False, False))
    if _served(app, "/flamapy/to_cnf/<int:file_id>"):
        routes.append((f"/flamapy/to_cnf/{f}", None, False, False))
    if _asks_the_policy("factlabel") and _served(app, "/factlabel/view/<int:file_id>"):
        routes.append((f"/factlabel/view/{f}", None, False, False))
    return routes


def _expected(state, caller, wants, needs_account, writes):
    if needs_account and caller == "visitor":
        return 302
    if not _readable(state, caller):
        return 404
    if writes and not _writable(state, caller):
        return 403
    has_doi = state != "draft"
    if wants == "doi":
        return 200 if has_doi else 404
    if wants == "doi-or-400":
        return 200 if has_doi else 400
    if wants == "no-doi":
        return 404 if has_doi else 200
    return 200


@pytest.mark.uvl_layer
@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("state", STATES)
def test_every_web_route_answers_as_the_policy_says(
    test_client, world, login, state, caller
):
    if caller != "visitor":
        login(EMAILS[caller])
    with _parsed_labels():
        wrong = {
            path: (response, expected)
            for path, wants, needs_account, writes in _web_routes(
                test_client.application,
                world["datasets"][state],
                world["files"][state],
            )
            if (response := test_client.get(path).status_code)
            != (expected := _expected(state, caller, wants, needs_account, writes))
        }

    assert wrong == {}


@pytest.mark.parametrize("caller", ("stranger", "owner", "admin"))
@pytest.mark.parametrize("state", STATES)
def test_every_api_route_answers_as_the_policy_says(test_client, world, state, caller):
    d, f = world["datasets"][state], world["files"][state]
    headers = {"Authorization": f"Bearer {world['tokens'][caller]}"}
    expected = 200 if _readable(state, caller) else 404
    paths = [
        f"/api/v1/datasets/{d}",
        f"/api/v1/datasets/{d}/summary",
        f"/api/v1/datasets/{d}/files",
        f"/api/v1/datasets/{d}/versions",
        f"/api/v1/files/{f}",
        f"/api/v1/files/{f}/raw",
    ]

    wrong = {
        path: code
        for path in paths
        if (code := test_client.get(path, headers=headers).status_code) != expected
    }

    assert wrong == {}


@pytest.mark.parametrize("caller", CALLERS)
def test_the_doi_of_each_state_answers_as_its_state_says(
    test_client, world, login, caller
):
    if caller != "visitor":
        login(EMAILS[caller])

    assert test_client.get("/doi/10.1234/pub/").status_code == 200
    # A tombstone for everybody, the administrator too.
    assert test_client.get("/doi/10.1234/gone/").status_code == 410


@pytest.mark.parametrize("caller", ("stranger", "owner", "admin"))
def test_the_api_lists_what_each_caller_may_read(test_client, world, caller):
    headers = {"Authorization": f"Bearer {world['tokens'][caller]}"}

    listed = test_client.get("/api/v1/datasets", headers=headers).get_json()
    own = test_client.get("/api/v1/me/datasets", headers=headers).get_json()

    titles = {d["title"] for d in listed["datasets"]}
    expected = {
        "stranger": {"Published"},
        "owner": {"Published", "Draft"},
        "admin": {"Published", "Draft", "Gone"},
    }[caller]
    assert titles == expected
    # One's own drafts, apart: the owner's draft, and nobody else's.
    assert [d["title"] for d in own["datasets"]] == (
        ["Draft"] if caller == "owner" else []
    )
    if caller == "owner":
        assert own["datasets"][0]["status"] == "draft"
