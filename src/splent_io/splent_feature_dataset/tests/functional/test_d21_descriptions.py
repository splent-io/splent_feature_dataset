"""A dataset's description in Markdown, and the HTML version 2.12 stored
kept as it is (D21, DS-1, descriptions.py).

The forms, the import and a new version write Markdown; API v1 takes it as
description_markdown, and the HTML a client of 2.12 sends as description,
cleaned and kept as inherited HTML. Every path draws it through the one
sanitiser, and the search, the citations and the FAIR metadata read its
words.
"""

import io

import pytest

from splent_io.splent_feature_dataset import descriptions
from splent_io.splent_feature_dataset.creation import clean_description
from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError

UPLOAD_URL = "/api/v1/datasets/upload"
PREVIEW_URL = "/datasets/description/preview"
LEGACY = (
    '<p>From <strong>2.12</strong>, with <a href="https://example.org">a link</a></p>'
)


def _dataset(test_client, make_user, make_dataset, **meta):
    with test_client.application.app_context():
        user = make_user()
        return make_dataset(user, **meta).id


def _meta(test_client, dataset_id):
    from splent_framework.db import db

    from splent_io.splent_feature_dataset.models import DataSet

    db.session.expire_all()
    return db.session.get(DataSet, dataset_id).ds_meta_data


# ── The renderer and the sanitiser ──────────────────────────────────────────


def test_markdown_is_drawn_as_prose_and_its_headings_sit_under_the_page(test_app):
    with test_app.app_context():
        html = str(
            descriptions.render(
                "# Models\n\nSome **bold**, *italic* and ~~old~~ text: "
                "https://example.org, README.md.\n\n- one\n- two\n\n"
                "| a | b |\n|---|---|\n| 1 | 2 |\n"
            )
        )

    assert "<h4>Models</h4>" in html
    assert "<strong>bold</strong>" in html and "<em>italic</em>" in html
    assert "<s>old</s>" in html
    assert '<a href="https://example.org" rel="nofollow ugc noopener">' in html
    # A file name is no link (no http://README.md).
    assert "README.md" in html and 'href="http://README.md"' not in html
    assert "<li>one</li>" in html and "<td>1</td>" in html


@pytest.mark.parametrize("fmt", descriptions.FORMATS)
def test_what_runs_goes_whatever_the_format(test_app, fmt):
    hostile = (
        "<script>alert('x')</script><img src=x onerror=alert('y')>"
        '<a href="javascript:alert(\'z\')" onclick="w()">link</a>'
        '<iframe src="https://evil.example"></iframe><style>body{}</style>'
        "[md](javascript:alert('v'))"
    )
    with test_app.app_context():
        html = str(descriptions.render(hostile, fmt))

    for gone in (
        "<script",
        "alert('x')",
        "onerror",
        "onclick",
        "javascript:alert('z')",
    ):
        assert gone not in html
    assert "<iframe" not in html and "<style" not in html and "<img" not in html
    assert ">link</a>" in html


def test_cleaning_twice_changes_nothing(test_app):
    with test_app.app_context():
        once = descriptions.clean_html(
            "<p><object><p>x</p></object></p><ul><li>y</li></ul>"
        )
        assert descriptions.clean_html(once) == once


def test_the_product_names_the_elements_a_description_keeps(test_app, monkeypatch):
    monkeypatch.setitem(
        test_app.config, "DATASET_DESCRIPTION_ALLOWED_TAGS", ["p", "img", "script"]
    )
    with test_app.app_context():
        html = str(
            descriptions.clean_html(
                '<p>a <strong>b</strong></p><img src="https://example.org/x.png" alt="x">'
                "<script>c()</script>"
            )
        )

    # img is among the safe ones; script never is, whatever the product says.
    assert html == '<p>a b</p><img src="https://example.org/x.png" alt="x">'


def test_the_words_of_a_description(test_app):
    with test_app.app_context():
        assert descriptions.plain_text(
            "<p>One</p><p>two &amp; three</p>", "html_legacy"
        ) == ("One two & three")
        assert descriptions.plain_text("# Head\n\n**One** _two_\n\n- a\n- b") == (
            "Head One two a b"
        )


def test_a_description_longer_than_its_column_takes_is_refused():
    with pytest.raises(DatasetMetadataValidationError, match="description is longer"):
        clean_description("x" * (descriptions.MAX_LENGTH + 1))


def test_a_row_without_a_format_is_inherited_html():
    from types import SimpleNamespace

    meta = SimpleNamespace(description="**not markdown**")

    assert descriptions.of(meta) == ("**not markdown**", descriptions.HTML_LEGACY)


# ── The pages and the forms ─────────────────────────────────────────────────


def test_the_page_draws_the_markdown(test_client, make_user, make_dataset):
    _dataset(
        test_client,
        make_user,
        make_dataset,
        description="Some **bold** models\n\n- one",
        description_format=descriptions.MARKDOWN,
    )

    html = test_client.get("/doi/10.1234/test1/").get_data(as_text=True)

    assert "Some <strong>bold</strong> models" in html
    assert "<li>one</li>" in html
    assert "**bold**" not in html


def test_the_form_is_a_textarea_with_a_preview_and_no_editor_runtime(
    test_client, make_user, login
):
    with test_client.application.app_context():
        make_user()
    login()

    html = test_client.get("/datasets/upload").get_data(as_text=True)

    assert '<textarea name="description" id="dataset_editor"' in html
    assert f'maxlength="{descriptions.MAX_LENGTH}"' in html
    assert f'data-preview-url="{PREVIEW_URL}"' in html
    assert "tinymce" not in html.lower()
    assert test_client.get("/dataset/dist/tinymce.min.js").status_code == 404


def test_the_preview_is_what_the_page_will_draw(test_client, make_user, login):
    assert test_client.post(PREVIEW_URL, data={"description": "x"}).status_code in (
        302,
        401,
    )
    with test_client.application.app_context():
        make_user()
    login()

    response = test_client.post(
        PREVIEW_URL, data={"description": "**Bold** <script>evil()</script>"}
    )
    too_long = test_client.post(
        PREVIEW_URL, data={"description": "x" * (descriptions.MAX_LENGTH + 1)}
    )

    assert response.status_code == 200
    assert response.get_json() == {"html": "<p><strong>Bold</strong> </p>"}
    assert too_long.status_code == 400
    assert "description is longer" in too_long.get_json()["error"]


def _edit(test_client, dataset_id, description):
    return test_client.post(
        f"/dataset/edit/{dataset_id}",
        data={
            "dataset_type": "draft",
            "title": "Test dataset",
            "description": description,
            "publication_type": "",
            "publication_doi": "",
            "authors[0][name]": "Ada Lovelace",
            "authors[0][affiliation]": "Analytical Engine",
            "authors[0][orcid]": "",
            "authors[0][myself]": "1",
        },
        headers={"X-Requested-With": "XMLHttpRequest"},
    )


def test_the_edit_form_offers_inherited_html_as_it_is(
    test_client, make_user, make_dataset, login
):
    dataset_id = _dataset(
        test_client,
        make_user,
        make_dataset,
        doi=None,
        description=LEGACY,
        description_format=descriptions.HTML_LEGACY,
    )
    login()

    html = test_client.get(f"/dataset/edit/{dataset_id}").get_data(as_text=True)

    assert "&lt;strong&gt;2.12&lt;/strong&gt;" in html
    assert "kept as its HTML" in html


def test_an_edit_that_leaves_inherited_html_keeps_it(
    test_client, make_user, make_dataset, login
):
    dataset_id = _dataset(
        test_client,
        make_user,
        make_dataset,
        doi=None,
        description=LEGACY,
        description_format=descriptions.HTML_LEGACY,
    )
    login()

    # The textarea sends it back with the line ends a browser writes.
    response = _edit(test_client, dataset_id, f"\r\n{LEGACY}\r\n")

    assert response.status_code == 200, response.get_json()
    with test_client.application.app_context():
        meta = _meta(test_client, dataset_id)
        assert (meta.description, meta.description_format) == (
            LEGACY,
            descriptions.HTML_LEGACY,
        )


def test_an_edit_that_changes_inherited_html_makes_it_markdown_and_keeps_its_markup(
    test_client, make_user, make_dataset, login
):
    dataset_id = _dataset(
        test_client,
        make_user,
        make_dataset,
        doi=None,
        description=LEGACY,
        description_format=descriptions.HTML_LEGACY,
    )
    login()

    response = _edit(test_client, dataset_id, f"{LEGACY}\n\nAnd **more**.")

    assert response.status_code == 200, response.get_json()
    with test_client.application.app_context():
        meta = _meta(test_client, dataset_id)
        assert meta.description_format == descriptions.MARKDOWN
        html = str(meta.description_html)
    assert "From <strong>2.12</strong>" in html
    assert "And <strong>more</strong>." in html


def test_a_new_version_keeps_the_format(test_client, make_user, make_dataset):
    from splent_io.splent_feature_dataset.lineage import LineageService

    with test_client.application.app_context():
        user = make_user()
        dataset = make_dataset(
            user, description=LEGACY, description_format=descriptions.HTML_LEGACY
        )
        clone = LineageService()._clone(dataset, user)

        assert (
            clone.ds_meta_data.description,
            clone.ds_meta_data.description_format,
        ) == (
            LEGACY,
            descriptions.HTML_LEGACY,
        )


# ── API v1, the deposit and the words ───────────────────────────────────────


def test_api_v1_answers_html_and_the_markdown_beside_it(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.api_export import dataset_payload
    from splent_io.splent_feature_dataset.models import DataSet

    dataset_id = _dataset(
        test_client,
        make_user,
        make_dataset,
        description="Some **models**",
        description_format=descriptions.MARKDOWN,
    )
    with test_client.application.test_request_context("/"):
        payload = dataset_payload(DataSet.query.get(dataset_id))

    assert payload["description"] == "<p>Some <strong>models</strong></p>"
    assert payload["description_markdown"] == "Some **models**"
    assert payload["description_format"] == "markdown"
    # The keys v1 always had come first (CO-1: additive only).
    keys = list(payload)
    assert keys.index("description") < keys.index("description_markdown")


@pytest.fixture
def serves_v1(test_client):
    if "dataset.api_upload_dataset" not in test_client.application.view_functions:
        pytest.skip("dataset_api serves API v1 here, and tests its upload itself")


@pytest.mark.parametrize(
    "fields, stored, fmt",
    [
        (
            {"description": "<p>From <b>2.12</b><script>x()</script></p>"},
            "<p>From <b>2.12</b></p>",
            descriptions.HTML_LEGACY,
        ),
        (
            {
                "description": "<p>ignored</p>",
                "description_markdown": "From **3.0**",
            },
            "From **3.0**",
            descriptions.MARKDOWN,
        ),
    ],
)
def test_api_v1_takes_the_html_of_212_and_markdown(
    test_client, make_user, login, storage, serves_v1, fields, stored, fmt
):
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        make_user()
    login()

    response = test_client.post(
        UPLOAD_URL,
        data={"uvl_file": (io.BytesIO(b"features\n    Root\n"), "model.uvl"), **fields},
        content_type="multipart/form-data",
    )

    assert response.status_code == 201, response.get_json()
    with test_client.application.app_context():
        meta = DataSet.query.get(response.get_json()["dataset_id"]).ds_meta_data
        assert (meta.description, meta.description_format) == (stored, fmt)


def test_a_deposit_carries_the_description_rendered(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.fair_metadata import deposit_for
    from splent_io.splent_feature_dataset.models import DataSet

    dataset_id = _dataset(
        test_client,
        make_user,
        make_dataset,
        description="Some **models**",
        description_format=descriptions.MARKDOWN,
    )
    with test_client.application.app_context():
        deposit = deposit_for(DataSet.query.get(dataset_id))

    assert deposit.description == "<p>Some <strong>models</strong></p>"


def test_the_metadata_says_the_html_the_words_and_the_markdown(
    test_client, make_user, make_dataset
):
    dataset_id = _dataset(
        test_client,
        make_user,
        make_dataset,
        description="Some **models**",
        description_format=descriptions.MARKDOWN,
    )
    with test_client.application.app_context():
        meta = _meta(test_client, dataset_id)

        assert str(meta.description_html) == "<p>Some <strong>models</strong></p>"
        assert meta.description_text == "Some models"
        assert meta.description_markdown == "Some **models**"
        meta.description_format = descriptions.HTML_LEGACY
        assert meta.description_markdown is None
