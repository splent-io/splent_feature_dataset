"""The slots dataset's pages open for the features stacked on top.

- dataset.home.actions, under the top datasets of the home page, where
  explore puts its "Explore more datasets" link,
- dataset.form.upload, the upload step of the upload form, where hubfile
  draws its dropzone; it gets the files the import from a URL staged, and
  the upload they are in,
- dataset.form.scripts, ahead of this feature's bundle on the upload and
  edit form, where hubfile puts the bundle of its dropzone.

The pages draw what the slots hold and nothing of their own in their
place, so dataset never names those features.
"""

import pytest
from splent_framework.hooks import template_hooks
from splent_framework.hooks.template_hooks import register_template_hook

UPLOAD_PAGE = "/datasets/upload"
BUNDLE = "/dataset/dist/dataset.bundle.js"


@pytest.fixture
def slots(monkeypatch):
    """The product's slots, as copies: what a test adds or removes goes
    with it."""
    monkeypatch.setattr(
        template_hooks,
        "_hooks",
        {name: list(hooks) for name, hooks in template_hooks._hooks.items()},
    )
    return template_hooks._hooks


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "uploads"))
    return tmp_path


def _home_section(test_client, make_user, make_dataset):
    from splent_io.splent_feature_dataset.hooks import home_datasets

    with test_client.application.app_context():
        make_dataset(make_user())
    with test_client.application.test_request_context("/"):
        return str(home_datasets())


# ── dataset.home.actions ─────────────────────────────────────────────────────


def test_the_home_section_links_to_no_other_page_of_its_own(
    test_client, make_user, make_dataset, slots
):
    # explore is installed here, so its page exists: the section used to
    # link to it by itself.
    slots["dataset.home.actions"] = []

    html = _home_section(test_client, make_user, make_dataset)

    assert "Test dataset" in html
    assert "/explore" not in html
    assert "Explore more datasets" not in html


def test_the_home_section_draws_what_the_slot_holds_under_the_list(
    test_client, make_user, make_dataset, slots
):
    slots["dataset.home.actions"] = []
    register_template_hook("dataset.home.actions", lambda: '<a id="more">More</a>')

    html = _home_section(test_client, make_user, make_dataset)

    assert html.index('class="datasets-home-list"') < html.index('<a id="more">')
    assert html.rstrip().endswith('<a id="more">More</a>\n</section>')


# ── dataset.form.scripts ─────────────────────────────────────────────────────


def _upload_page(test_client, make_user, login):
    with test_client.application.app_context():
        make_user()
    login()
    response = test_client.get(UPLOAD_PAGE)
    assert response.status_code == 200
    return response.data.decode()


def test_the_form_loads_no_script_of_another_feature_by_itself(
    test_client, make_user, login, storage, slots
):
    # hubfile is installed here: the form used to load its bundle itself.
    slots["dataset.form.scripts"] = []

    body = _upload_page(test_client, make_user, login)

    assert BUNDLE in body
    assert "hubfile.bundle.js" not in body


def test_the_form_draws_the_slot_ahead_of_its_own_bundle(
    test_client, make_user, login, storage, slots
):
    slots["dataset.form.scripts"] = []
    register_template_hook(
        "dataset.form.scripts", lambda: '<script src="/upper.js"></script>'
    )

    body = _upload_page(test_client, make_user, login)

    assert body.index('<script src="/upper.js"></script>') < body.index(BUNDLE)


def test_the_upload_contract_comes_before_the_slot(
    test_client, make_user, login, storage, slots
):
    # A provider registers in the contract as soon as its script runs.
    slots["dataset.form.scripts"] = []
    register_template_hook(
        "dataset.form.scripts", lambda: '<script src="/upper.js"></script>'
    )

    body = _upload_page(test_client, make_user, login)

    assert body.index("upload_contract.js") < body.index('<script src="/upper.js">')


# ── dataset.form.upload ──────────────────────────────────────────────────────


def _zone(preloaded, upload_id=None):
    names = ",".join(item["name"] for item in preloaded)
    return f'<div id="zone">{len(preloaded)}:{names}:{upload_id}</div>'


def test_the_upload_step_draws_what_the_slot_holds(
    test_client, make_user, login, storage, slots
):
    slots["dataset.form.upload"] = []
    register_template_hook("dataset.form.upload", _zone)

    body = _upload_page(test_client, make_user, login)

    # No upload yet: the zone draws one of its own.
    assert '<div class="dataset-upload-zone"><div id="zone">0::None</div></div>' in body
    assert "no way to take UVL files" not in body


def test_without_an_upload_provider_the_step_says_so(
    test_client, make_user, login, storage, slots
):
    # dataset stores no files itself: without a feature that does, the step
    # says the form cannot be sent rather than show an empty box.
    slots["dataset.form.upload"] = []

    body = _upload_page(test_client, make_user, login)

    assert "dataset-upload-zone" not in body
    assert "This site has no way to take UVL files yet" in body


def test_the_import_hands_the_staged_file_to_the_upload_slot(
    test_client, make_user, login, storage, slots, monkeypatch
):
    from splent_io.splent_feature_dataset import routes_edit

    staged = {
        "name": "pizza.uvl",
        "part": "abc",
        "size": 12,
        "sourceUrl": "https://example.org/pizza.uvl",
    }
    monkeypatch.setattr(
        routes_edit, "_import_remote_uvl", lambda url, user: ("f" * 32, staged)
    )
    slots["dataset.form.upload"] = []
    register_template_hook("dataset.form.upload", _zone)
    with test_client.application.app_context():
        make_user()
    login()

    response = test_client.get("/dataset/import?import=https://example.org/pizza.uvl")

    assert response.status_code == 200
    assert f'<div id="zone">1:pizza.uvl:{"f" * 32}</div>' in response.data.decode()


def test_the_edit_form_draws_no_upload_zone(
    test_client, make_user, make_dataset, login, slots
):
    slots["dataset.form.upload"] = []
    register_template_hook("dataset.form.upload", _zone)
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user()).id
    login()

    body = test_client.get(f"/dataset/edit/{dataset_id}").data.decode()

    assert 'id="zone"' not in body
    assert "no way to take UVL files" not in body
