"""Functional tests for the dataset pages: the DOI landing page and its
machine-readable variants, BibTeX, QR, downloads, My datasets, the profile
summary and what the feature adds to the layout and the home."""

import io
import json
import re

import pytest
from splent_framework.db import db
from splent_framework.hooks.template_hooks import (
    get_template_hooks,
    register_template_hook,
)

from splent_io.splent_feature_dataset.models import DataSet, DOIMapping


def _setup(test_client, make_user, make_dataset, **kwargs):
    with test_client.application.app_context():
        user = make_user()
        dataset = make_dataset(user, **kwargs)
        return user.id, dataset.id


# ── DOI landing page ─────────────────────────────────────────────────────────


def test_doi_page_shows_the_dataset(test_client, make_user, make_dataset):
    from splent_io.splent_feature_dataset.models import DataSet

    _, dataset_id = _setup(test_client, make_user, make_dataset)
    with test_client.application.app_context():
        # Deposition 42 at its provider: zenodo's page of it, on the Zenodo
        # the hub uses, or zenodo.org's without zenodo installed.
        record = DataSet.query.get(dataset_id).record_url()

    response = test_client.get("/doi/10.1234/test1/")

    assert response.status_code == 200
    body = response.data.decode()
    assert "Test dataset" in body
    assert "Ada Lovelace" in body and "0000-0002-1825-0097" in body
    assert "Journal Article" in body
    assert "10.1234/test1" in body
    # citation's "Cite" offers the BibTeX with every other format; without
    # it, the page offers its own, at 2.12's address.
    cited = "citation.cite_dataset" in test_client.application.view_functions
    assert ('id="dataset-export-bibtex"' in body) is not cited
    assert record.endswith("/42") and record in body
    if cited:
        assert "Accept" in response.headers["Vary"]
    assert "cite-as" in response.headers["Link"]
    assert "view_cookie=" in response.headers["Set-Cookie"]


def test_doi_page_is_laid_out_as_a_repository(test_client, make_user, make_dataset):
    """The header names it and says what it is in one line, with Download
    and Cite at its right; About holds its authors, tags, license and
    identifier; the description is the main column's README, after the
    files (UXA-27)."""
    _setup(test_client, make_user, make_dataset)

    body = test_client.get("/doi/10.1234/test1/").data.decode()
    # The shell's own header and sidebar close before the page's.
    start = body.index('<header class="dataset-header">')
    header = body[start : body.index("</header>", start)]
    start = body.index('<aside class="dataset-about"')
    about = body[start : body.index("</aside>", start)]
    main = body[body.index('<div class="dataset-main">') :]

    # The page's one heading is the dataset's title, so the shell draws none.
    assert re.search(r'<h1 class="dataset-title">\s*Test dataset\s*</h1>', header)
    assert body.count("<h1") == 1
    assert "Version 1" in header and "Journal Article" in header
    assert "Published" in header and "<time datetime=" in header
    assert "10.1234/test1" in header
    assert "dataset-download" in header
    for words in ("Ada Lovelace", "uvl", "License", "Identifier"):
        assert words in about, words
    assert 'href="https://orcid.org/0000-0002-1825-0097"' in about
    # The pill of the header copies nothing, so the page has one copy source.
    assert body.count('id="dataset_doi_url_') == 1
    # About folds under the header on a narrow screen, with a real button.
    assert re.search(
        r'<button type="button" class="btn dataset-about-toggle"[^>]*'
        r'aria-expanded="false" aria-controls="dataset-about-body"',
        about,
    )
    assert re.search(
        r'<section class="card dataset-readme"[^>]*>.*?<h2[^>]*>Description</h2>.*?'
        r"A <b>test</b> dataset",
        main,
        re.S,
    )


def test_doi_page_without_file_features_shows_the_empty_workbench(
    test_client, make_user, make_dataset
):
    _setup(test_client, make_user, make_dataset)

    body = test_client.get("/doi/10.1234/test1/").data.decode()

    if not get_template_hooks("dataset.view.workbench"):
        assert "No models in this dataset yet" in body


def test_doi_page_draws_the_workbench_hooks_with_the_dataset(
    test_client, make_user, make_dataset, monkeypatch
):
    from splent_framework.hooks import template_hooks

    _setup(test_client, make_user, make_dataset)
    # A copy of each slot's list too: the product's own workbench slot is
    # already there, and appending to the shared list would leave this
    # callback on every dataset page the later tests draw.
    monkeypatch.setattr(
        template_hooks,
        "_hooks",
        {name: list(hooks) for name, hooks in template_hooks._hooks.items()},
    )
    register_template_hook(
        "dataset.view.workbench",
        lambda dataset: f'<div id="wb">{dataset.ds_meta_data.title}</div>',
    )

    body = test_client.get("/doi/10.1234/test1/").data.decode()

    assert '<div id="wb">Test dataset</div>' in body
    assert "No models in this dataset yet" not in body


def test_unknown_doi_is_404(test_client):
    assert test_client.get("/doi/10.9999/nothing/").status_code == 404


def test_superseded_doi_redirects(test_client, make_user, make_dataset):
    _setup(test_client, make_user, make_dataset)
    with test_client.application.app_context():
        db.session.add(
            DOIMapping(dataset_doi_old="10.1234/old", dataset_doi_new="10.1234/test1")
        )
        db.session.commit()

    response = test_client.get("/doi/10.1234/old/")

    assert response.status_code == 302
    assert "/doi/10.1234/test1" in response.location


# What the landing negotiates is citation's to write (CT-1): these skip in an
# app without it, whose landing answers its page alone.


def test_doi_page_negotiates_json_ld(test_client, make_user, make_dataset, cites):
    _setup(test_client, make_user, make_dataset)

    response = test_client.get(
        "/doi/10.1234/test1/", headers={"Accept": "application/ld+json"}
    )

    assert response.content_type.startswith("application/ld+json")
    data = json.loads(response.data)
    assert data["@type"] == "Dataset"
    assert data["name"] == "Test dataset"


def test_doi_page_negotiates_turtle_and_datacite(
    test_client, make_user, make_dataset, cites
):
    _setup(test_client, make_user, make_dataset)

    turtle = test_client.get("/doi/10.1234/test1/", headers={"Accept": "text/turtle"})
    datacite = test_client.get(
        "/doi/10.1234/test1/",
        headers={"Accept": "application/vnd.datacite.datacite+json"},
    )

    assert turtle.content_type.startswith("text/turtle")
    assert datacite.content_type.startswith("application/vnd.datacite.datacite+json")
    for response in (turtle, datacite):
        assert "Accept" in response.headers["Vary"]
        assert 'rel="cite-as"' in response.headers["Link"]


def test_without_citation_the_landing_is_its_page_cited_as_its_doi(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.stacked import optional

    with test_client.application.app_context():
        if optional("CitationService") is not None:
            pytest.skip("this app has citation, which describes the landing")
    _setup(test_client, make_user, make_dataset)

    response = test_client.get("/doi/10.1234/test1/", headers={"Accept": "text/turtle"})

    assert response.status_code == 200 and response.mimetype == "text/html"
    assert response.headers["Link"] == '<https://doi.org/10.1234/test1>; rel="cite-as"'
    html = response.get_data(as_text=True)
    assert '<link rel="canonical" href="http://localhost/doi/10.1234/test1/">' in html
    assert '<link rel="cite-as" href="https://doi.org/10.1234/test1">' in html


# ── Who publishes the datasets ──────────────────────────────────────────────


@pytest.fixture
def publisher_settings(test_client, monkeypatch):
    """Set the settings the FAIR metadata reads its publisher from, the
    ones a test leaves out empty, so the product's own values never leak in."""

    def _set(**settings):
        for key in ("DATASET_PUBLISHER_NAME", "DATASET_CATALOG_URL", "SITE_NAME"):
            monkeypatch.setitem(
                test_client.application.config, key, settings.get(key, "")
            )

    return _set


def _fair(test_client, accept):
    return test_client.get("/doi/10.1234/test1/", headers={"Accept": accept})


def test_the_fair_metadata_names_the_configured_publisher(
    test_client, make_user, make_dataset, publisher_settings, cites
):
    _setup(test_client, make_user, make_dataset)
    publisher_settings(
        DATASET_PUBLISHER_NAME="Model Archive",
        DATASET_CATALOG_URL="https://models.example.org/",
        SITE_NAME="Another name",
    )
    organization = {"name": "Model Archive", "url": "https://models.example.org"}

    json_ld = json.loads(_fair(test_client, "application/ld+json").data)
    datacite = json.loads(
        _fair(test_client, "application/vnd.datacite.datacite+json").data
    )
    turtle = _fair(test_client, "text/turtle").data.decode()
    html = test_client.get("/doi/10.1234/test1/").data.decode()

    assert json_ld["publisher"] == {"@type": "Organization", **organization}
    assert json_ld["provider"] == {"@type": "Organization", **organization}
    assert json_ld["includedInDataCatalog"] == {"@type": "DataCatalog", **organization}
    assert datacite["data"]["attributes"]["publisher"] == "Model Archive"
    assert '"Model Archive"' in turtle and "<https://models.example.org>" in turtle
    # The shell names the site in the page's title. The metadata the page
    # writes, its meta tags and its JSON-LD, name the publisher instead.
    metadata = re.findall(r"<meta name=[^>]*>", html) + re.findall(
        r'<script type="application/ld\+json">.*?</script>', html, re.S
    )
    assert "Another name" not in json.dumps(json_ld) + turtle + "".join(metadata)


def test_the_publisher_defaults_to_the_site_name_and_address(
    test_client, make_user, make_dataset, publisher_settings, cites
):
    _setup(test_client, make_user, make_dataset)
    publisher_settings(SITE_NAME="Model Archive")

    json_ld = json.loads(_fair(test_client, "application/ld+json").data)

    # The test client reaches the app at http://localhost/.
    assert json_ld["publisher"] == {
        "@type": "Organization",
        "name": "Model Archive",
        "url": "http://localhost",
    }
    assert json_ld["includedInDataCatalog"]["url"] == "http://localhost"


def test_without_a_site_name_the_publisher_is_the_catalog_host(
    test_client, make_user, make_dataset, publisher_settings, cites
):
    _setup(test_client, make_user, make_dataset)
    publisher_settings(DATASET_CATALOG_URL="https://models.example.org")

    datacite = json.loads(
        _fair(test_client, "application/vnd.datacite.datacite+json").data
    )
    turtle = _fair(test_client, "text/turtle").data.decode()

    assert datacite["data"]["attributes"]["publisher"] == "models.example.org"
    assert '"models.example.org"' in turtle


# ── BibTeX and QR ────────────────────────────────────────────────────────────
# version 2.12's addresses, citation's once it takes them and this feature's
# otherwise (routes_citation.py): the same answers either way.


def test_bibtex_download_and_content(test_client, make_user, make_dataset):
    _, dataset_id = _setup(test_client, make_user, make_dataset)

    download = test_client.get(f"/datasets/export-bibtex/{dataset_id}")
    content = test_client.get(f"/datasets/export-bibtex-content/{dataset_id}")
    by_doi = test_client.get("/doi/10.1234/test1/bibtex/")

    assert download.mimetype == "application/x-bibtex"
    assert b"@dataset{" in download.data
    assert content.get_json()["filename"] == f"{dataset_id}_bibtex.bib"
    assert by_doi.data == download.data


def test_bibtex_needs_a_doi(test_client, make_user, make_dataset, login):
    _, dataset_id = _setup(test_client, make_user, make_dataset, doi=None)
    login()

    assert test_client.get(f"/datasets/export-bibtex/{dataset_id}").status_code == 400


def test_the_bibtex_of_someone_elses_draft_does_not_exist(
    test_client, make_user, make_dataset
):
    _, dataset_id = _setup(test_client, make_user, make_dataset, doi=None)

    assert test_client.get(f"/datasets/export-bibtex/{dataset_id}").status_code == 404


def test_qr_codes(test_client, make_user, make_dataset):
    _, dataset_id = _setup(test_client, make_user, make_dataset)

    png = test_client.get(f"/datasets/{dataset_id}/qr")
    svg = test_client.get("/doi/10.1234/test1/qr/?format=svg&download=1")

    assert png.mimetype == "image/png" and png.data[:4] == b"\x89PNG"
    assert svg.mimetype == "image/svg+xml"
    assert "attachment" in svg.headers["Content-Disposition"]


def _qr_image(test_client, dataset_id):
    response = test_client.get(f"/datasets/{dataset_id}/qr?format=png")
    assert response.status_code == 200
    Image = pytest.importorskip("PIL.Image")
    return Image.open(io.BytesIO(response.data)).convert("RGB")


def test_the_qr_code_has_no_logo_unless_the_product_names_one(
    test_client, make_user, make_dataset, monkeypatch
):
    _, dataset_id = _setup(test_client, make_user, make_dataset)
    config = test_client.application.config

    for logo in ("", "../../../../etc/hostname", "media/no-such-logo.png"):
        monkeypatch.setitem(config, "DATASET_QR_LOGO", logo)
        image = _qr_image(test_client, dataset_id)

        # Black modules on white, with grey only at their rounded edges: the
        # image is its own greyscale copy.
        greyscale = image.convert("L").convert("RGB")
        ImageChops = pytest.importorskip("PIL.ImageChops")
        assert ImageChops.difference(image, greyscale).getbbox() is None, logo


def test_the_qr_code_draws_the_logo_the_product_names(
    test_client, make_user, make_dataset, monkeypatch, tmp_path
):
    _, dataset_id = _setup(test_client, make_user, make_dataset)
    (tmp_path / "brand").mkdir()
    Image = pytest.importorskip("PIL.Image")
    Image.new("RGB", (64, 64), (255, 0, 0)).save(tmp_path / "brand" / "logo.png")
    monkeypatch.setattr(test_client.application, "static_folder", str(tmp_path))
    monkeypatch.setitem(
        test_client.application.config, "DATASET_QR_LOGO", "brand/logo.png"
    )

    image = _qr_image(test_client, dataset_id)

    assert image.getpixel((image.width // 2, image.height // 2)) == (255, 0, 0)


def test_qr_needs_a_doi(test_client, make_user, make_dataset):
    _, dataset_id = _setup(test_client, make_user, make_dataset, doi=None)

    assert test_client.get(f"/datasets/{dataset_id}/qr").status_code == 404


# ── Downloads ────────────────────────────────────────────────────────────────


def test_download_of_a_dataset_without_files_is_404(
    test_client, make_user, make_dataset, storage
):
    # An empty storage: the product's own uploads may hold files for this id.
    _, dataset_id = _setup(test_client, make_user, make_dataset)

    assert test_client.get(f"/datasets/download/{dataset_id}").status_code == 404


@pytest.mark.uvl_layer
def test_download_zips_the_stored_files(
    test_client, make_user, make_dataset, store_file, store
):
    _, dataset_id = _setup(test_client, make_user, make_dataset)
    with test_client.application.app_context():
        store_file(db.session.get(DataSet, dataset_id), content="features")

    response = test_client.get(f"/datasets/download/{dataset_id}?formats=uvl")

    assert response.status_code == 200
    assert response.mimetype == "application/zip"
    assert "download_cookie=" in response.headers["Set-Cookie"]
    # The ZIP was a temporary of the storage, and it is gone once opened.
    assert not (store / "tmp").exists() or not list((store / "tmp").iterdir())


def test_download_rejects_unknown_formats(test_client, make_user, make_dataset):
    _, dataset_id = _setup(test_client, make_user, make_dataset)

    assert (
        test_client.get(f"/datasets/download/{dataset_id}?formats=pdf").status_code
        == 400
    )


def test_download_all_answers_while_the_zip_is_prepared(test_client, monkeypatch):
    """No ZIP of every dataset yet: a 503 with Retry-After, and the build
    asked for (dump.py), never a ZIP made in the request."""
    from splent_io.splent_feature_dataset import dump

    asked = []
    monkeypatch.setattr(dump, "info", lambda: None)
    monkeypatch.setattr(dump, "ask_for_an_update", lambda: asked.append(True))

    response = test_client.get("/datasets/download/all")

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "60"
    assert response.get_json()["error"] == "preparing"
    assert asked == [True]


# ── My datasets, local datasets, profile summary ─────────────────────────────


def test_my_datasets_requires_login(test_client):
    response = test_client.get("/datasets/list")
    assert response.status_code == 302
    assert "/login" in response.location


def test_my_datasets_lists_published_and_local(
    test_client, make_user, make_dataset, login
):
    with test_client.application.app_context():
        user = make_user()
        make_dataset(user, title="Published one")
        make_dataset(user, doi=None, title="Local one")
    login()

    body = test_client.get("/datasets/list").data.decode()

    assert "Published one" in body
    assert "Local one" in body


def test_local_dataset_is_only_for_its_owner(
    test_client, make_user, make_dataset, login
):
    with test_client.application.app_context():
        owner = make_user()
        local_id = make_dataset(owner, doi=None, title="Local one").id
        make_user("other@example.com")

    login()
    assert test_client.get(f"/datasets/unsynchronized/{local_id}/").status_code == 200
    test_client.get("/logout")
    login("other@example.com")
    # pass_or_abort answers 404: someone else's draft is not shown to exist.
    assert test_client.get(f"/datasets/unsynchronized/{local_id}/").status_code == 404


def _notice(body):
    """The notice at the top of a dataset page, as text."""
    match = re.search(
        r'<div class="alert alert-\w+[^"]*">(.*?)</div>\s*</div>', body, re.S
    )
    assert match, "the page shows no notice"
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", match.group(1))).strip()


def test_a_local_dataset_says_so_in_plain_sentences(
    test_client, make_user, make_dataset, login, provider
):
    # The fake provider syncs metadata as zenodo does, so the draft is
    # local until it is synchronized with it.
    with test_client.application.app_context():
        local_id = make_dataset(make_user(), doi=None, title="Local one").id
    login()

    notice = _notice(
        test_client.get(f"/datasets/unsynchronized/{local_id}/").data.decode()
    )

    assert notice == (
        "This dataset is a draft. Only you see it until you publish it on Fake. "
        "Publish it from My datasets."
    )


def test_a_dataset_out_of_sync_says_so_in_plain_sentences(
    test_client, make_user, make_dataset
):
    _setup(test_client, make_user, make_dataset, metadata_synced=False)

    notice = _notice(test_client.get(DOI_PAGE).data.decode())

    assert notice == (
        "The latest changes are not on Zenodo yet. They are saved here, and "
        "the record on Zenodo shows the previous ones until they are sent."
    )


def test_the_notices_speak_spanish(spanish, make_user, make_dataset):
    _setup(spanish, make_user, make_dataset, metadata_synced=False)

    notice = _notice(spanish.get(DOI_PAGE).data.decode())

    assert notice.startswith("Los últimos cambios aún no están en Zenodo.")


def test_the_old_profile_summary_leads_to_my_datasets(test_client, make_user, login):
    with test_client.application.app_context():
        make_user()
    login()

    response = test_client.get("/profile/summary")

    assert response.status_code == 301
    assert response.headers["Location"].endswith("/datasets/list")


# ── Layout and home ──────────────────────────────────────────────────────────


# The DOI landing page extends shell('app'), the product's base_template.html,
# so it draws every slot of the product's layout. The home page may live in
# another shell.
DOI_PAGE = "/doi/10.1234/test1/"


def test_home_lists_the_top_datasets(test_client, make_user, make_dataset):
    _setup(test_client, make_user, make_dataset)

    body = test_client.get("/").data.decode()

    assert '<section class="container section datasets-home"' in body
    assert "Test dataset" in body


def _home_section(test_client):
    from splent_io.splent_feature_dataset.hooks import home_datasets

    with test_client.application.test_request_context("/"):
        return str(home_datasets())


def test_the_home_section_is_a_named_section(test_client, make_user, make_dataset):
    _setup(test_client, make_user, make_dataset)

    html = _home_section(test_client).strip()

    assert html.startswith(
        '<section class="container section datasets-home" aria-label="Top datasets">'
    )
    assert html.endswith("</section>")
    assert "Test dataset" in html


def test_the_home_says_top_datasets_once(test_client, make_user, make_dataset):
    """The page's title introduces the section, with its own
    heading the home said "Top datasets" twice (D23), under the shell's title,
    and its cards started lower than the column beside them."""
    _setup(test_client, make_user, make_dataset)

    html = _home_section(test_client)

    assert "<h2" not in html and "section-title" not in html
    body = test_client.get("/").data.decode()
    assert len(re.findall(r"<h[1-6][^>]*>\s*Top datasets", body)) <= 1


def test_the_home_section_is_empty_without_datasets(test_client):
    assert _home_section(test_client) == ""


def test_the_home_section_draws_a_dataset_without_tags(
    test_client, make_user, make_dataset
):
    # The column may be empty, as a dataset imported without keywords left it.
    _setup(test_client, make_user, make_dataset, tags=None)

    html = _home_section(test_client)

    assert "Test dataset" in html
    assert "datasets-home-tags" not in html


def test_the_home_section_has_no_inline_script_and_no_metronic_icons(
    test_client, make_user, make_dataset
):
    _setup(test_client, make_user, make_dataset)

    html = _home_section(test_client)

    assert "<script" not in html
    assert "onclick=" not in html
    assert "ki-duotone" not in html


def test_the_home_section_draws_its_own_icons(test_client, make_user, make_dataset):
    # The public shell loads no feather.js: an <i data-feather> stays blank.
    _setup(test_client, make_user, make_dataset)

    html = _home_section(test_client)

    assert "data-feather" not in html
    assert '<svg xmlns="http://www.w3.org/2000/svg" class="splent-icon' in html
    assert 'viewBox="0 0 24 24"' in html
    assert 'stroke="currentColor"' in html
    # Each icon is hidden from a screen reader but the ORCID iD, which says
    # what it is.
    for tag in re.findall(r"<svg\b[^>]*>", html):
        assert 'aria-hidden="true"' in tag or 'aria-label="ORCID"' in tag


def test_the_home_section_says_in_words_what_its_icons_mean(
    test_client, make_user, make_dataset
):
    if "dataset_rating_counts" not in test_client.application.jinja_env.globals:
        pytest.skip("the product has no rating feature")
    _setup(test_client, make_user, make_dataset)

    html = _home_section(test_client)

    assert "0 likes" in html
    assert "0 dislikes" in html
    assert ">View</span>" in html
    assert 'aria-label="Copy DOI"' in html
    assert 'aria-label="Show QR"' in html


@pytest.mark.parametrize(
    "name",
    [
        "check",
        "chevron-down",
        "copy",
        "download",
        "download-cloud",
        "eye",
        "search",
        "thumbs-down",
        "thumbs-up",
        "user",
    ],
)
def test_every_icon_has_a_drawing(test_client, name):
    from flask import render_template_string

    with test_client.application.test_request_context("/"):
        svg = render_template_string("{{ icon(name, size=18) }}", name=name)

    assert svg.startswith("<svg ")
    assert 'class="splent-icon splent-icon-' in svg
    assert 'width="18" height="18"' in svg
    assert re.search(r"<(path|polyline|line|circle|rect)\b", svg)


def test_every_icon_asked_for_is_in_the_set(test_client):
    from splent_framework.icons import has_icon

    from splent_io.splent_feature_dataset.tests.unit.test_icons import asked

    with test_client.application.app_context():
        missing = {name: page for name, page in asked().items() if not has_icon(name)}

    assert missing == {}


@pytest.mark.uvl_layer
def test_the_home_download_menu_needs_no_menu_script(
    test_client, make_user, make_dataset
):
    # The public shell loads no Metronic menu script, so a data-kt-menu
    # stays open with every checkbox showing. A <details> opens on a click.
    _, dataset_id = _setup(test_client, make_user, make_dataset)

    html = _home_section(test_client)

    assert "data-kt-menu" not in html
    assert re.search(r'<details class="datasets-home-download"[^>]*>', html)
    assert "<summary" in html
    assert re.search(
        rf'<form[^>]*method="get"[^>]*action="/datasets/download/{dataset_id}"',
        html,
    )
    formats = re.findall(r'<input type="checkbox" name="formats" value="(\w+)"', html)
    assert formats == ["uvl", "glencoe", "dimacs", "splot"]


@pytest.mark.uvl_layer
def test_the_home_download_form_downloads_the_ticked_formats(
    test_client, make_user, make_dataset, store_file
):
    user_id, dataset_id = _setup(test_client, make_user, make_dataset)
    with test_client.application.app_context():
        store_file(db.session.get(DataSet, dataset_id), content="features")

    html = _home_section(test_client)
    action = re.search(r'<form[^>]*action="([^"]+)"', html).group(1)
    name = re.search(r'<input type="checkbox" name="(\w+)" value="uvl"', html).group(1)
    response = test_client.get(action, query_string={name: "uvl"})

    assert response.status_code == 200
    assert response.mimetype == "application/zip"


def test_the_doi_pill_needs_no_inline_script(test_client, make_user, make_dataset):
    _, dataset_id = _setup(test_client, make_user, make_dataset)

    html = _home_section(test_client)

    assert "copyText(" not in html
    assert f'data-copy-target="dataset_doi_url_{dataset_id}"' in html
    assert f'id="dataset_doi_url_{dataset_id}" hidden' in html
    # Without the dialog's script, the QR button still shows the code.
    href = re.search(
        r'<a class="dataset-doi-action dataset-qr-trigger"\s+href="([^"]+)"', html
    ).group(1)
    assert href.startswith(f"/datasets/{dataset_id}/qr")
    qr = test_client.get(href)
    assert qr.status_code == 200
    assert qr.mimetype == "image/png"


# The QR dialog the pill's QR button opens: test_qr_dialog.py.


def test_the_pills_copy_with_the_frameworks_handler(
    test_client, make_user, make_dataset
):
    _setup(test_client, make_user, make_dataset)

    body = test_client.get("/").data.decode()

    # The pill names what it copies, and the framework's script, which every
    # shell loads, copies it.
    assert 'data-copy-target="dataset_doi_url_' in body
    assert "/splent/ui/splent-ui.js" in body


def test_the_home_section_shows_its_cards_without_javascript(
    test_client, make_user, make_dataset
):
    _setup(test_client, make_user, make_dataset)

    html = _home_section(test_client)
    body = test_client.get("/").data.decode()

    assert "Test dataset" in html
    assert "skeleton" not in html
    assert "d-none" not in html
    assert "/dataset/js/home.js" not in body


def test_the_home_section_has_no_inline_styles(test_client, make_user, make_dataset):
    _setup(test_client, make_user, make_dataset)

    html = _home_section(test_client)

    assert "style=" not in html
    assert "datasets-home-action" in html


def test_the_home_section_styles_are_the_features_stylesheet(
    test_client, make_user, make_dataset
):
    _setup(test_client, make_user, make_dataset)
    stylesheet = "/dataset/css/dataset.css"

    # The public shell reads the asset registry, the app shell layout.head.css.
    assert stylesheet in test_client.get("/").data.decode()
    assert stylesheet in test_client.get(DOI_PAGE).data.decode()
    asset = test_client.get(stylesheet)
    assert asset.status_code == 200
    assert b".datasets-home-action" in asset.data
    # The pill, the format menu and the QR dialog draw themselves in any shell.
    assert b".doi-pill-value" in asset.data
    assert b".datasets-home-download-menu" in asset.data
    assert b".dataset-qr-dialog::backdrop" in asset.data


@pytest.fixture
def spanish(test_client, monkeypatch):
    """The test client, reading the pages in Spanish."""
    app = test_client.application
    supported = list(app.config.get("BABEL_SUPPORTED_LOCALES") or ["en"])
    monkeypatch.setitem(app.config, "BABEL_SUPPORTED_LOCALES", [*supported, "es"])
    with test_client.session_transaction() as session:
        session["locale"] = "es"
    return test_client


def test_the_home_section_speaks_spanish(spanish, make_user, make_dataset):
    _setup(spanish, make_user, make_dataset)

    body = spanish.get("/").data.decode()

    assert "<legend>Formatos</legend>" in body
    assert 'aria-label="Copiar DOI"' in body
    if "dataset_rating_counts" in spanish.application.jinja_env.globals:
        assert "0 me gusta" in body


def test_the_orcid_mark_is_the_brand_icon(test_client, make_user, make_dataset):
    # ORCID's iD, simple-icons' (icon(set="brands")), drawn by the server in
    # ORCID's green (.orcid-icon); no copy of it ships with the feature.
    _setup(test_client, make_user, make_dataset)

    for body in (_home_section(test_client), test_client.get(DOI_PAGE).data.decode()):
        assert 'class="splent-icon orcid-icon splent-icon-orcid"' in body
        assert "/dataset/vendor/orcid" not in body
    # The dataset page names whose iD it leads to.
    page = test_client.get(DOI_PAGE).data.decode()
    assert 'aria-label="ORCID iD of Ada Lovelace"' in page


def test_every_dataset_is_offered_in_explore(test_client, make_user, make_dataset):
    """Explore offers the ZIP built ahead, with its size and date
    (explore.aside)."""
    _setup(test_client, make_user, make_dataset)

    from splent_io.splent_feature_dataset import dump
    from splent_io.splent_feature_dataset.hooks import explore_download_all

    # No ZIP built yet, whatever another test left in the storage.
    with test_client.application.test_request_context("/explore"):
        original = dump.info
        dump.info = lambda: None
        try:
            waiting = explore_download_all()
        finally:
            dump.info = original
    assert "explore-download-all" in waiting and "being prepared" in waiting

    ready = {
        "url": "/files/dataset/dump/all_datasets.zip",
        "size": 2048,
        "updated_at": None,
        "datasets": 3,
        "files": 9,
    }
    with test_client.application.test_request_context("/explore"):
        original = dump.info
        dump.info = lambda: ready
        try:
            offered = explore_download_all()
        finally:
            dump.info = original
    assert 'href="/files/dataset/dump/all_datasets.zip"' in offered
    assert "all 3 public datasets" in offered


def _format_menus(body):
    """The format menus of a page: the toggle that opens each, its boxes and
    the URL its Download button asks."""
    menus = []
    for match in re.finditer(
        r'(<(?:button|a)\b[^>]*data-bs-toggle="dropdown"[^>]*>)(?:(?!data-bs-toggle).)*?'
        r'<div class="dropdown-menu[^"]*dataset-format-menu"[^>]*>(.*?)</div>',
        body,
        re.S,
    ):
        toggle, menu = match.groups()
        menus.append(
            {
                "toggle": toggle,
                "formats": re.findall(
                    r'class="form-check-input download-format-checkbox" '
                    r'type="checkbox" value="(\w+)"',
                    menu,
                ),
                "url": re.search(r'data-download-base-url="([^"]+)"', menu).group(1),
            }
        )
    return menus


@pytest.mark.uvl_layer
def test_the_format_menus_are_bootstrap_dropdowns(
    test_client, make_user, make_dataset, login
):
    # A data-kt-menu needs the previous shell's menu script, and without it
    # the boxes and the button lay open under every download button.
    _, dataset_id = _setup(test_client, make_user, make_dataset)
    login()

    for page in (DOI_PAGE,):
        body = test_client.get(page).data.decode()
        menus = _format_menus(body)

        assert "data-kt-menu" not in "".join(menu["toggle"] for menu in menus)
        assert {menu["url"] for menu in menus} >= {
            f"/datasets/download/{dataset_id}",
        }, page
        for menu in menus:
            # It stays open while the boxes are ticked.
            assert 'data-bs-auto-close="outside"' in menu["toggle"]
            assert 'aria-expanded="false"' in menu["toggle"]
            assert menu["formats"] == ["uvl", "glencoe", "dimacs", "splot"]


def test_the_list_menus_escape_the_scrolling_table(
    test_client, make_user, make_dataset, login
):
    # The table scrolls sideways on a narrow screen (table-responsive), which
    # would clip a menu positioned inside it.
    with test_client.application.app_context():
        user = make_user()
        make_dataset(user)
        make_dataset(user, doi=None, title="Local one")
    login()

    body = test_client.get("/datasets/list").data.decode()
    toggles = re.findall(r'<button\b[^>]*aria-label="More actions for[^>]*>', body)

    assert len(toggles) == 2
    for toggle in toggles:
        assert """data-bs-popper-config='{"strategy":"fixed"}'""" in toggle


def test_my_datasets_needs_no_jquery_datatables_or_toastr(
    test_client, make_user, make_dataset, login
):
    # The previous shell loaded jQuery, DataTables and toastr for this page;
    # AdminKit loads none of them, so the list is a plain Bootstrap table,
    # and what publishing answers is said in its dialog or, once done, in a
    # banner over the list (UXA-50), never in a toast.
    with test_client.application.app_context():
        user = make_user()
        make_dataset(user)
        make_dataset(user, doi=None, title="Local one")
    login()

    body = test_client.get("/datasets/list").data.decode()

    assert '$("' not in body
    assert "DataTable" not in body
    assert "toastr" not in body
    assert "datasetToasts" not in body
    assert 'id="syncError"' in body
    assert "/dataset/dist/my_datasets.bundle.js" in body
    assert body.count('id="myDatasetsTable"') == 1


def test_my_datasets_buttons_carry_their_addresses(
    test_client, make_user, make_dataset, login, provider
):
    with test_client.application.app_context():
        user = make_user()
        published_id = make_dataset(user, metadata_synced=False, provider="fake").id
        local_id = make_dataset(user, doi=None, title="Local one").id
    login()

    body = test_client.get("/datasets/list").data.decode()

    # A published dataset is never deleted (DL-2): its row has no delete.
    assert f'action="/dataset/delete/{published_id}"' not in body
    assert "A published dataset cannot be deleted" in body
    assert f'action="/dataset/delete/{local_id}"' in body
    assert f'data-retry-url="/datasets/retry-sync/{published_id}"' in body
    assert f'data-sync-url="/datasets/{local_id}/publish"' in body
    # The check of the dataset's provider, where the provider says it is.
    assert 'data-health-url="/datasets/providers/fake/health"' in body
    assert "/zenodo/test" not in body


def _rows(body):
    """The rows of My datasets, by the title each links."""
    rows = re.findall(r'<tr role="row" id="dataset-\d+".*?</tr>', body, re.S)
    return {
        re.search(r'class="fw-semibold">([^<]+)<', row).group(1): row for row in rows
    }


def test_my_datasets_says_each_status_in_words(
    test_client, make_user, make_dataset, login
):
    # UXA-49: one list, a status in words, one action in words per row and
    # a menu for the rest, named for the dataset it acts on.
    with test_client.application.app_context():
        user = make_user()
        make_dataset(user, title="Out there")
        make_dataset(user, doi=None, title="Still mine")
        failed = make_dataset(user, doi=None, title="Went wrong")
        failed.status = "failed"
        failed.publication_error = {"message": "It timed out."}
        db.session.commit()
    login()

    rows = _rows(test_client.get("/datasets/list").data.decode())

    assert set(rows) == {"Out there", "Still mine", "Went wrong"}
    assert ">Published<" in rows["Out there"] and ">View<" in rows["Out there"]
    assert ">Draft<" in rows["Still mine"] and "btn-sync" in rows["Still mine"]
    assert ">Not published<" in rows["Went wrong"]
    assert "It timed out." in rows["Went wrong"]
    assert "Try again" in rows["Went wrong"]
    for title, row in rows.items():
        assert f'aria-label="More actions for {title}"' in row
        assert 'class="splent-icon' in row
        assert "<time datetime=" in row


def test_my_datasets_filters_by_status(test_client, make_user, make_dataset, login):
    with test_client.application.app_context():
        user = make_user()
        make_dataset(user, title="Out there")
        make_dataset(user, doi=None, title="Still mine")
    login()

    drafts = test_client.get("/datasets/list?status=draft").data.decode()
    every = test_client.get("/datasets/list?status=nonsense").data.decode()

    assert set(_rows(drafts)) == {"Still mine"}
    assert re.search(r'href="/datasets/list\?status=draft" aria-current="page"', drafts)
    assert set(_rows(every)) == {"Out there", "Still mine"}


def test_my_datasets_with_nothing_says_how_to_begin(test_client, make_user, login):
    with test_client.application.app_context():
        make_user()
    login()

    body = test_client.get("/datasets/list").data.decode()

    assert "You have no datasets yet" in body
    assert "Upload your first dataset" in body
    assert 'id="myDatasetsTable"' not in body


def test_my_datasets_says_how_the_publication_went(
    test_client, make_user, make_dataset, login
):
    # Where the publish dialog goes once a dataset is published (?done=).
    with test_client.application.app_context():
        user = make_user()
        published_id = make_dataset(user, title="Out there").id
        other_id = make_dataset(make_user("else@example.com"), title="Theirs").id
    login()

    body = test_client.get(f"/datasets/list?done={published_id}").data.decode()
    theirs = test_client.get(f"/datasets/list?done={other_id}").data.decode()

    banner = body[
        body.index('id="datasetDone"') : body.index('class="card dataset-list"')
    ]
    assert "Out there" in banner and "is published." in banner
    assert "10.1234/test1" in banner
    assert 'id="datasetDone"' not in theirs


def test_the_publish_dialog_sums_up_the_draft(
    test_client, make_user, make_dataset, login
):
    # UXA-51: what is about to be published, before it is.
    with test_client.application.app_context():
        draft_id = make_dataset(make_user(), doi=None, title="Still mine").id
    login()

    body = test_client.get("/datasets/list").data.decode()
    summary = body[body.index(f'id="publish-summary-{draft_id}"') :].split(
        "</template>"
    )[0]

    assert "Still mine" in summary
    assert "Ada Lovelace" in summary
    assert "Creative Commons Attribution 4.0" in summary
    assert f"/datasets/{draft_id}/draft/" in summary


def test_the_dataset_page_draws_its_actions_with_icons(
    test_client, make_user, make_dataset, login
):
    # Its links in words, each with its icon (UXA-31), and its owner's
    # actions apart from them (UXA-35).
    _setup(
        test_client,
        make_user,
        make_dataset,
        publication_doi="https://doi.org/10.1000/paper",
    )
    login()

    body = test_client.get(DOI_PAGE).data.decode()
    links = dict(re.findall(r'(?s)<a\b[^>]*data-link="(\w+)"[^>]*>(.*?)</a>', body))

    assert set(links) == {"record", "publication", "edit"}
    assert "Record on Zenodo" in links["record"]
    assert "The publication it comes with" in links["publication"]
    assert "Edit metadata" in links["edit"]
    for link in links.values():
        assert 'class="splent-icon' in link
    assert body.index('data-link="edit"') > body.index("dataset-owner-actions")
    # The page's own BibTeX dialogs, without citation's "Cite".
    cited = "citation.cite_dataset" in test_client.application.view_functions
    for dialog in () if cited else ("bibtexExportModal", "bibtexViewModal"):
        start = body.index(f'id="{dialog}"')
        assert 'class="btn-close"' in body[start : start + 600]
