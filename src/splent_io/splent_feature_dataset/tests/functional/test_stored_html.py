"""What a dataset's stored values can put on its pages.

Any registered user writes a dataset's title, description, tags, authors
and publication DOI, and the dataset page and the home section show them to
every visitor. The description is Markdown from the forms, or the HTML
version 2.12 stored and a client of it still sends (D21), so the pages draw
it rendered and cleaned by the one sanitiser (descriptions.py), never with
| safe, and inherited HTML is cleaned with the same allowlist when it is
saved. The publication DOI is linked as https://doi.org/<doi>, or as the
http(s) address it is, and the forms that store one refuse anything else.

Each hostile part below carries a marker. A page passes when no marker
reaches a script a browser would run, an event handler or a javascript:
address, and the ordinary formatting is still there.
"""

import re
from html.parser import HTMLParser

import pytest

from splent_io.splent_feature_dataset import descriptions
from splent_io.splent_feature_dataset.creation import clean_description
from splent_io.splent_feature_dataset.models import DSMetaData

DOI_PAGE = "/doi/10.1234/test1/"

# Ordinary formatting, then the three ways a stored body could run a script.
DESCRIPTION = (
    "<p>Plain <strong>bold</strong>, <em>italic</em> and <u>underlined</u> "
    'text with <a href="https://example.org/docs">a link</a>.</p>'
    "<ul><li>One item</li></ul><ol><li>First step</li></ol>"
    '<script>document.title = "desc-script"</script>'
    '<img src="/static/photo.png" alt="A photo" '
    "onerror=\"alert('desc-onerror')\">"
    "<a href=\"javascript:alert('desc-js-link')\">A bad link</a>"
)

# What the cleaned description keeps, as the page writes it.
KEPT = (
    "<strong>bold</strong>",
    "<em>italic</em>",
    "<u>underlined</u>",
    'href="https://example.org/docs"',
    "<li>One item</li>",
    "<li>First step</li>",
    "A bad link",
)

# The same three in the plain text fields, which the pages escape. The
# columns hold 120 characters, so their markers are short: zz, the field
# (t, g, a) and the way in (s for script, o for onerror, j for javascript:).
TITLE = "Title <script>zzts()</script><img src=x onerror=zzto()><a href=javascript:zztj()>t</a>"
TAG = "<script>zzgs()</script><img src=x onerror=zzgo()><a href=javascript:zzgj()>g</a>"
AUTHOR = "Ada <script>zzas()</script><img src=x onerror=zzao()><a href=javascript:zzaj()>a</a>"

# The code each hostile script would run, were it a script on the page.
HOSTILE_SCRIPTS = {'document.title = "desc-script"', "zzts()", "zzgs()", "zzas()"}

# What an event handler or a javascript: address would carry.
MARKERS = (
    "desc-onerror",
    "desc-js-link",
    "zzto",
    "zztj",
    "zzgo",
    "zzgj",
    "zzao",
    "zzaj",
)

#: The data-link of the paper's link on the dataset page.
PUBLICATION_LINK = "publication"

# Scripts a browser reads as data and never runs.
DATA_SCRIPT_TYPES = {"application/ld+json", "x-tmpl-mustache", "text/template"}


class _Page(HTMLParser):
    """The elements of a page, the scripts it would run and the text it
    shows, read as a browser reads them."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.running_scripts = []
        self.text = []
        self._script = None
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        attributes = {name: value or "" for name, value in attrs}
        self.elements.append((tag, attributes))
        if tag == "script":
            self._in_script = True
            kind = attributes.get("type", "").strip().lower()
            self._script = None if kind in DATA_SCRIPT_TYPES else []

    def handle_endtag(self, tag):
        if tag == "script":
            if self._script is not None:
                self.running_scripts.append("".join(self._script))
            self._script = None
            self._in_script = False

    def handle_data(self, data):
        if self._script is not None:
            self._script.append(data)
        elif not self._in_script:
            self.text.append(data)


def _read(html):
    page = _Page()
    page.feed(html)
    page.close()
    return page


def _runs_script(url):
    return re.sub(r"[\x00-\x20]", "", url).lower().startswith("javascript:")


def assert_inert(html):
    """No hostile script would run, and no marker sits in an event handler
    or a javascript: address."""
    page = _read(html)
    for script in page.running_scripts:
        assert script.strip() not in HOSTILE_SCRIPTS, f"the page runs {script!r}"
    for tag, attributes in page.elements:
        for name, value in attributes.items():
            if not any(marker in value for marker in MARKERS):
                continue
            assert not name.startswith("on"), f"<{tag} {name}> runs {value!r}"
            assert not _runs_script(value), f"<{tag} {name}> is {value!r}"


def _text(html):
    return "".join(_read(html).text)


def _links(html, kind):
    return [
        attributes
        for tag, attributes in _read(html).elements
        if tag == "a" and attributes.get("data-link") == kind
    ]


def _setup(test_client, make_user, make_dataset, **kwargs):
    with test_client.application.app_context():
        user = make_user()
        dataset = make_dataset(user, **kwargs)
        return user.id, dataset.id


def _hostile_dataset(
    test_client,
    make_user,
    make_dataset,
    description=DESCRIPTION,
    description_format=descriptions.HTML_LEGACY,
):
    """A published dataset whose every stored text field is hostile: its
    description inherited HTML, unless it says otherwise."""
    from splent_framework.db import db

    from splent_io.splent_feature_dataset.models import Author

    with test_client.application.app_context():
        user = make_user()
        dataset = make_dataset(
            user,
            title=TITLE,
            description=description,
            description_format=description_format,
            tags=f"{TAG}, models",
        )
        db.session.add(
            Author(
                name=AUTHOR, affiliation="Lab", ds_meta_data_id=dataset.ds_meta_data_id
            )
        )
        db.session.commit()
        return dataset.id


def _home_section(test_client):
    from splent_io.splent_feature_dataset.hooks import home_datasets

    with test_client.application.test_request_context("/"):
        return str(home_datasets())


# ── What the pages draw ─────────────────────────────────────────────────────


@pytest.mark.parametrize("fmt", descriptions.FORMATS)
def test_the_dataset_page_draws_a_stored_description_without_its_scripts(
    test_client, make_user, make_dataset, fmt
):
    # Markdown passes raw HTML on to the sanitiser, which cuts it down alike.
    _hostile_dataset(test_client, make_user, make_dataset, description_format=fmt)

    response = test_client.get(DOI_PAGE)

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert_inert(html)
    for kept in KEPT:
        assert kept in html


def test_the_home_section_draws_a_stored_description_without_its_scripts(
    test_client, make_user, make_dataset
):
    _hostile_dataset(test_client, make_user, make_dataset)

    html = _home_section(test_client)

    assert_inert(html)
    for kept in KEPT:
        assert kept in html


def test_the_home_page_draws_a_stored_description_without_its_scripts(
    test_client, make_user, make_dataset
):
    _hostile_dataset(test_client, make_user, make_dataset)

    html = test_client.get("/").get_data(as_text=True)

    assert "<strong>bold</strong>" in html
    assert_inert(html)


@pytest.mark.parametrize("page", ["dataset", "home"])
def test_a_stored_title_tag_and_author_name_show_as_text(
    test_client, make_user, make_dataset, page
):
    # The pages already escaped these fields. This keeps them escaped.
    _hostile_dataset(
        test_client, make_user, make_dataset, description="<p>Plain words</p>"
    )

    html = (
        test_client.get(DOI_PAGE).get_data(as_text=True)
        if page == "dataset"
        else _home_section(test_client)
    )

    assert_inert(html)
    # The words are on the page, as text a reader sees.
    text = _text(html)
    for field in (TITLE, TAG, AUTHOR):
        assert field in text


def test_a_stored_javascript_publication_doi_links_nowhere(
    test_client, make_user, make_dataset
):
    _setup(
        test_client,
        make_user,
        make_dataset,
        publication_doi="javascript:alert('pub-doi')",
    )

    html = test_client.get(DOI_PAGE).get_data(as_text=True)

    # Neither a DOI nor an http(s) address: no link at all.
    assert _links(html, PUBLICATION_LINK) == []
    # Nowhere else on the page is it an address a click would run.
    for _, attributes in _read(html).elements:
        for value in attributes.values():
            assert not ("pub-doi" in value and _runs_script(value))


def test_an_ordinary_publication_doi_keeps_its_link(
    test_client, make_user, make_dataset
):
    _setup(
        test_client,
        make_user,
        make_dataset,
        publication_doi="https://doi.org/10.1000/xyz",
    )

    html = test_client.get(DOI_PAGE).get_data(as_text=True)

    (link,) = _links(html, PUBLICATION_LINK)
    assert link["href"] == "https://doi.org/10.1000/xyz"
    assert "noopener" in link["rel"]


@pytest.mark.parametrize(
    "stored, address",
    [
        ("10.1000/xyz", "https://doi.org/10.1000/xyz"),
        ("doi:10.1000/xyz", "https://doi.org/10.1000/xyz"),
        ("https://example.org/paper", "https://example.org/paper"),
    ],
)
def test_a_publication_doi_is_linked_at_doi_org(
    test_client, make_user, make_dataset, stored, address
):
    # A bare DOI linked as itself was a path on the hub (DS-1).
    _setup(test_client, make_user, make_dataset, publication_doi=stored)

    html = test_client.get(DOI_PAGE).get_data(as_text=True)

    (link,) = _links(html, PUBLICATION_LINK)
    assert link["href"] == address


# ── What is stored ──────────────────────────────────────────────────────────


def test_inherited_html_keeps_what_its_editor_writes():
    # version 2.12's editor wrote strong, em, u, lists and links.
    cleaned = clean_description(DESCRIPTION, descriptions.HTML_LEGACY)

    for kept in KEPT:
        assert kept in cleaned


def test_inherited_html_loses_its_scripts_and_their_text():
    cleaned = clean_description(DESCRIPTION, descriptions.HTML_LEGACY)

    for marker in ("desc-script", "desc-onerror", "desc-js-link"):
        assert marker not in cleaned
    assert "javascript:" not in cleaned
    assert "<script" not in cleaned
    # No image by default (DATASET_DESCRIPTION_ALLOWED_TAGS): one loads from
    # wherever it names for every visitor.
    assert "<img" not in cleaned
    # Every link says it is the author's, not the hub's.
    assert 'rel="nofollow ugc noopener"' in cleaned


def test_markdown_is_kept_as_its_author_wrote_it():
    # Rendered whenever it is shown, never before.
    assert clean_description("**bold**\r\n\r\n- one\r\n") == "**bold**\n\n- one"


def _upload(test_client, stage, **fields):
    """Send the upload form, with a model staged the way the zone stages it."""
    from splent_io.splent_feature_auth.models import User

    with test_client.application.app_context():
        user = User.query.filter_by(email="ada@example.com").one()
        upload_id, parts = stage(user)
    data = {
        "dataset_type": "draft",
        "title": "Uploaded dataset",
        "description": "<p>A description</p>",
        "publication_type": "",
        "publication_doi": "",
        "authors[0][name]": "Ada Lovelace",
        "authors[0][affiliation]": "Analytical Engine",
        "authors[0][orcid]": "",
        # The depositor's own credit ("Add myself").
        "authors[0][myself]": "1",
        "upload_id": upload_id,
        "upload_parts[]": parts,
    }
    data.update(fields)
    return test_client.post("/datasets/upload", data=data)


def _stored(test_client, title):
    with test_client.application.app_context():
        meta = DSMetaData.query.filter_by(title=title).first()
        return None if meta is None else (meta.description, meta.publication_doi)


def test_the_upload_stores_markdown_and_its_page_draws_it_clean(
    test_client, make_user, login, stage
):
    with test_client.application.app_context():
        make_user()
    login()

    response = _upload(test_client, stage, description=DESCRIPTION)

    assert response.status_code == 200, response.get_data(as_text=True)
    with test_client.application.app_context():
        meta = DSMetaData.query.filter_by(title="Uploaded dataset").one()
        assert (meta.description, meta.description_format) == (
            DESCRIPTION,
            descriptions.MARKDOWN,
        )
        html = str(meta.description_html)
    for kept in KEPT:
        assert kept in html
    for marker in ("desc-script", "desc-onerror", "desc-js-link"):
        assert marker not in html


def test_the_upload_refuses_a_javascript_publication_doi(
    test_client, make_user, login, stage
):
    with test_client.application.app_context():
        make_user()
    login()

    response = _upload(test_client, stage, publication_doi="javascript:alert(1)")

    assert response.status_code == 400
    assert "The publication DOI must be a DOI" in response.get_json()["error"]
    assert _stored(test_client, "Uploaded dataset") is None


def test_the_upload_keeps_a_bare_doi(test_client, make_user, login, stage):
    with test_client.application.app_context():
        make_user()
    login()

    response = _upload(test_client, stage, publication_doi=" 10.1000/xyz ")

    assert response.status_code == 200, response.get_data(as_text=True)
    assert _stored(test_client, "Uploaded dataset")[1] == "10.1000/xyz"


def _edit_form(**fields):
    data = {
        "dataset_type": "draft",
        "title": "Edited dataset",
        "description": "<p>Edited</p>",
        "publication_type": "",
        "publication_doi": "",
        "authors[0][name]": "Ada Lovelace",
        "authors[0][affiliation]": "Analytical Engine",
        "authors[0][orcid]": "",
        # The depositor's own credit ("Add myself").
        "authors[0][myself]": "1",
    }
    data.update(fields)
    return data


def test_the_edit_form_refuses_a_javascript_publication_doi(
    test_client, make_user, make_dataset, login
):
    _, dataset_id = _setup(test_client, make_user, make_dataset, doi=None)
    login()

    response = test_client.post(
        f"/dataset/edit/{dataset_id}",
        data=_edit_form(publication_doi="javascript:alert(1)"),
    )

    # The form again, with the reason.
    assert response.status_code == 302
    assert response.location.endswith(f"/dataset/edit/{dataset_id}")
    page = test_client.get(response.location).get_data(as_text=True)
    assert "The publication DOI must be a DOI" in page
    assert _stored(test_client, "Edited dataset") is None
    assert _stored(test_client, "Test dataset")[1] in (None, "")


def test_the_edit_request_refuses_a_javascript_publication_doi(
    test_client, make_user, make_dataset, login
):
    _, dataset_id = _setup(test_client, make_user, make_dataset, doi=None)
    login()

    response = test_client.post(
        f"/dataset/edit/{dataset_id}",
        data=_edit_form(publication_doi=" JavaScript:alert(1)"),
        headers={"X-Requested-With": "XMLHttpRequest"},
    )

    assert response.status_code == 400
    assert "The publication DOI must be a DOI" in response.get_json()["message"]
    assert _stored(test_client, "Edited dataset") is None


def test_the_edit_form_draws_its_description_clean_and_keeps_the_doi(
    test_client, make_user, make_dataset, login
):
    _, dataset_id = _setup(test_client, make_user, make_dataset, doi=None)
    login()

    response = test_client.post(
        f"/dataset/edit/{dataset_id}",
        data=_edit_form(
            description=DESCRIPTION, publication_doi="https://doi.org/10.1000/xyz"
        ),
        headers={"X-Requested-With": "XMLHttpRequest"},
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    with test_client.application.app_context():
        meta = DSMetaData.query.filter_by(title="Edited dataset").one()
        html = str(meta.description_html)
        # The DOI the address names, bare (DS-1).
        assert meta.publication_doi == "10.1000/xyz"
    assert "<strong>bold</strong>" in html
    assert "desc-onerror" not in html
