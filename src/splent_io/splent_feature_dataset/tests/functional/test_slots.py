"""The slots dataset's pages open for the features stacked on top.

- dataset.home.actions, under the top datasets of the home page, where
  explore puts its "Explore more datasets" link,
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
