"""The upload and edit form, as the HTML its scripts are given.

The form's scripts have no tests of their own (there is no JavaScript
runner), so these check what they read: the markup of the steps that
assets/js/stepper_widget.js moves between, the settings the page writes for
them as JSON, the libraries the feature ships, and the order the scripts
load in, the upload contract first. tests/e2e drives the form in a browser.
"""

import json
import re

import pytest

UPLOAD_PAGE = "/datasets/upload"


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "uploads"))
    return tmp_path


def _page(test_client, make_user, login, path=UPLOAD_PAGE):
    with test_client.application.app_context():
        make_user()
    login()
    response = test_client.get(path)
    assert response.status_code == 200
    return response.data.decode()


def _edit_page(test_client, make_user, make_dataset, login, **kwargs):
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user(), **kwargs).id
    login()
    response = test_client.get(f"/dataset/edit/{dataset_id}")
    assert response.status_code == 200
    return dataset_id, response.data.decode()


def _settings(body):
    match = re.search(
        r'<script type="application/json" id="dataset-form-config">(.*?)</script>',
        body,
        re.S,
    )
    assert match, "the page writes no settings for its scripts"
    return json.loads(match.group(1))


def _form(body):
    """The form itself, without the shell around it, whose header holds what
    other features draw there."""
    start = body.index('id="stepper_upload_dataset"')
    return body[start : body.index('id="dataset-form-config"', start)]


def _navs(body):
    return re.findall(r'<li\b[^>]*data-stepper-element="nav"[^>]*>', body)


# ── The steps ────────────────────────────────────────────────────────────────


def test_the_steps_need_no_script_of_the_shell(test_client, make_user, login, storage):
    # KTStepper, Metronic's, ran the steps: AdminKit has no such script.
    body = _page(test_client, make_user, login)

    assert "KTStepper" not in body
    assert "data-kt-" not in _form(body)
    assert len(_navs(body)) == 5
    assert len(re.findall(r'data-stepper-element="content"', body)) == 5
    for action in ("previous", "next", "submit"):
        assert body.count(f'data-stepper-action="{action}"') == 1


def test_the_first_step_is_the_current_one(test_client, make_user, login, storage):
    body = _page(test_client, make_user, login)
    navs = _navs(body)

    assert 'aria-current="step"' in navs[0]
    assert all("aria-current" not in nav for nav in navs[1:])
    assert "data-stepper-skip" not in body


def test_the_edit_form_keeps_the_upload_step_and_skips_it(
    test_client, make_user, make_dataset, login
):
    # The steps keep their numbers in both forms; the edit form has no files
    # to take, so its upload step is passed over and hidden.
    _, body = _edit_page(test_client, make_user, make_dataset, login)
    navs = _navs(body)

    assert "data-stepper-skip" in navs[1]
    assert "d-none" in navs[1]
    assert all("data-stepper-skip" not in nav for nav in navs[:1] + navs[2:])
    numbers = re.findall(r'<span class="dataset-stepper-number">(\d+)</span>', body)
    assert [numbers[i] for i in (0, 2, 3, 4)] == ["1", "2", "3", "4"]


def test_the_form_has_no_select2_and_no_jquery(test_client, make_user, login, storage):
    body = _page(test_client, make_user, login)

    assert 'data-control="select2"' not in body
    assert "jquery" not in body.lower()
    assert '$("' not in body


# ── What the scripts read ────────────────────────────────────────────────────


def test_the_upload_form_tells_its_scripts_where_to_send(
    test_client, make_user, login, storage
):
    settings = _settings(_page(test_client, make_user, login))

    # The page's token, which the test app, without CSRF, leaves empty. The
    # form's requests carry the one the framework's page script reads.
    assert "csrfToken" in settings
    settings.pop("csrfToken")
    assert settings == {
        "isEdit": False,
        "submitUrl": "/datasets/upload",
        "listUrl": "/datasets/list",
        "authors": [],
    }


def test_the_edit_form_hands_its_scripts_the_authors(
    test_client, make_user, make_dataset, login
):
    dataset_id, body = _edit_page(test_client, make_user, make_dataset, login)
    settings = _settings(body)

    assert settings["isEdit"] is True
    assert settings["submitUrl"] == f"/dataset/edit/{dataset_id}"
    # With the names apart when the credit says them, and whether it is the
    # owner's own credit, which the form keeps theirs (DL-5).
    assert settings["authors"] == [
        {
            "name": "Ada Lovelace",
            "given_name": "",
            "family_name": "",
            "affiliation": "Analytical Engine",
            "orcid": "0000-0002-1825-0097",
            "myself": True,
            "orcid_unknown": False,
        }
    ]


def test_an_author_cannot_close_the_settings(
    test_client, make_user, make_dataset, login
):
    # The settings sit in a script element: a name that closes it would run
    # what follows as the page's own script.
    from splent_framework.db import db

    from splent_io.splent_feature_dataset.models import Author

    name = "</script><script>alert(1)</script>"
    with test_client.application.app_context():
        dataset = make_dataset(make_user())
        Author.query.filter_by(
            ds_meta_data_id=dataset.ds_meta_data_id
        ).one().name = name
        db.session.commit()
        dataset_id = dataset.id
    login()

    body = test_client.get(f"/dataset/edit/{dataset_id}").data.decode()

    assert "<script>alert(1)" not in body
    assert _settings(body)["authors"][0]["name"] == name


def test_the_author_block_takes_its_values_through_the_inputs(
    test_client, make_user, login, storage
):
    # Mustache fills the field names only: the values go into the inputs
    # from the script, so a name never becomes markup.
    body = _page(test_client, make_user, login)
    template = re.search(
        r'<script id="author-template" type="x-tmpl-mustache">(.*?)</script>',
        body,
        re.S,
    ).group(1)

    # The ids and the field names; every field's label names its input.
    filled = re.findall(r"\[\[(\w+)\]\]", template)
    assert set(filled) == {
        "id",
        "myselfField",
        "givenField",
        "familyField",
        "affiliationField",
        "orcidField",
    }
    for field in ("given", "family", "affiliation", "orcid"):
        assert f'for="author-[[id]]-{field}"' in template
        assert f'id="author-[[id]]-{field}"' in template
    assert "value=" not in template
    # Dragging is the mouse's way; the arrows are the keyboard's.
    handle = re.search(r'<span class="draggable-handle[^>]*>', template).group(0)
    assert 'aria-hidden="true"' in handle
    assert 'data-move="up"' in template and 'data-move="down"' in template


def test_the_form_draws_its_icons_on_the_server(test_client, make_user, login, storage):
    form = _form(_page(test_client, make_user, login))

    assert form.count('class="splent-icon') >= 8
    assert "ki-duotone" not in form


# ── The libraries and the order of the scripts ──────────────────────────────


def test_tagify_comes_with_the_feature(test_client, make_user, login, storage):
    # Its stylesheet is in the stylesheet of the form's bundle (SD-01).
    body = _page(test_client, make_user, login)
    href = re.search(
        r'<link rel="stylesheet" href="([^"]*/dataset/dist/dataset\.css[^"]*)">', body
    ).group(1)

    response = test_client.get(href)
    assert response.status_code == 200
    assert ".tagify__tag" in response.data.decode()


def test_the_upload_contract_loads_before_the_scripts_that_use_it(
    test_client, make_user, login, storage
):
    # A provider registers as soon as its script runs, and the steps ask the
    # registry when the bundle runs, so the registry comes first.
    body = _page(test_client, make_user, login)
    contract = re.search(r'<script src="([^"]*upload_contract\.js[^"]*)"', body).group(
        1
    )

    assert body.index(contract) < body.index("/dataset/dist/dataset.bundle.js")
    script = test_client.get(contract)
    assert script.status_code == 200
    source = script.data.decode()
    for name in (
        "'success'",
        "'error'",
        "'canceled'",
        "dataset:upload-ready",
        "hasErrors",
    ):
        assert name in source


def test_the_error_box_starts_hidden_and_empty(test_client, make_user, login, storage):
    body = _page(test_client, make_user, login)
    box = re.search(r'<div id="upload-error"[^>]*>(.*?)</div>', body, re.S)

    assert "d-none" in box.group(0)
    assert box.group(1) == ""


# ── The entry of the upload ──────────────────────────────────────────────────


def test_the_upload_says_what_it_takes_before_it_starts(
    test_client, make_user, login, storage, monkeypatch
):
    # UXA-55: what is needed, that it is a draft, the review of a curated
    # hub and the license, before the first step.
    monkeypatch.setitem(
        test_client.application.config, "DATASET_PUBLISH_POLICY", "curated"
    )
    body = _page(test_client, make_user, login)
    entry = body[
        body.index('id="dataset_intro_title"') : body.index(
            'id="stepper_upload_dataset"'
        )
    ]

    assert "Before you start" in entry
    assert "saved as a draft that only you see" in entry
    assert "A curator of this hub reviews it" in entry
    assert "Creative Commons Attribution 4.0" in entry


def test_an_open_hub_names_no_curator(
    test_client, make_user, login, storage, monkeypatch
):
    monkeypatch.setitem(
        test_client.application.config, "DATASET_PUBLISH_POLICY", "open"
    )
    body = _page(test_client, make_user, login)

    assert "Before you start" in body
    assert "A curator of this hub" not in body


def test_the_edit_form_has_no_entry(test_client, make_user, make_dataset, login):
    _, body = _edit_page(test_client, make_user, make_dataset, login)

    assert "Before you start" not in body
