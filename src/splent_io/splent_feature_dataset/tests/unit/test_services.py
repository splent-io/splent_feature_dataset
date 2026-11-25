"""Pure helpers of the dataset feature: sizes, download formats, BibTeX, the
landing's address and the author a profile credits."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import pytz

from splent_io.splent_feature_dataset import downloads
from splent_io.splent_feature_dataset.authors import (
    AUTHOR_FIELD_MAX_LENGTH,
    profile_author,
)
from splent_io.splent_feature_dataset.citation import bibtex as _generate_bibtex
from splent_io.splent_feature_dataset.models import DataSet, DSMetaData
from splent_io.splent_feature_dataset.services import SizeService
from splent_io.splent_feature_dataset.sizes import human_size
from splent_io.splent_feature_dataset.urls import landing_url


@pytest.mark.parametrize(
    "size, expected",
    [
        (512, "512 bytes"),
        (2048, "2 KB"),
        (1536, "1.5 KB"),
        (5 * 1024**2, "5 MB"),
        (3 * 1024**3, "3 GB"),
    ],
)
def test_human_readable_size(size, expected):
    assert human_size(size) == expected
    # By the name hubfile 0.7.0 imports.
    assert SizeService().get_human_readable_size(size) == expected


@pytest.fixture
def uvl_folders(monkeypatch):
    """The folders of an archive on a hub of UVL models, outside an app (no hubfile to
    ask): the UVL models and their three formats."""
    monkeypatch.setattr(
        downloads,
        "available_formats",
        lambda: ["uvl", "glencoe", "dimacs", "splot"],
    )


def test_resolve_download_formats_defaults_to_all(uvl_folders):
    assert downloads.resolve_formats(None) == ["uvl", "glencoe", "dimacs", "splot"]


def test_resolve_download_formats_keeps_the_canonical_order(uvl_folders):
    assert downloads.resolve_formats([" SPLOT", "uvl"]) == ["uvl", "splot"]


def test_resolve_download_formats_rejects_unknown_or_empty(uvl_folders):
    with pytest.raises(ValueError, match="Invalid format"):
        downloads.resolve_formats(["uvl", "pdf"])
    with pytest.raises(ValueError, match="No download formats"):
        downloads.resolve_formats([" "])


def _fake_dataset(anonymous=False, description="<p>Some <b>text</b>\nhere</p>"):
    authors = [
        SimpleNamespace(name="Ada Lovelace"),
        SimpleNamespace(name="Alan Turing"),
    ]
    meta = SimpleNamespace(
        title="Models",
        dataset_doi="10.1234/x",
        authors=authors,
        dataset_anonymous=anonymous,
        description=description,
    )
    return SimpleNamespace(
        id=7, ds_meta_data=meta, created_at=datetime(2024, 5, 1, tzinfo=pytz.utc)
    )


def test_bibtex_entry():
    bibtex = _generate_bibtex(_fake_dataset())

    assert bibtex.startswith("@dataset{dataset7,")
    assert "title = {Models}" in bibtex
    assert "author = {Ada Lovelace and Alan Turing}" in bibtex
    assert "year = {2024}" in bibtex
    assert "doi = {10.1234/x}" in bibtex
    assert "url = {https://doi.org/10.1234/x}" in bibtex
    # HTML and line breaks are stripped from the description
    assert "description = {Some text here}" in bibtex


def test_bibtex_hides_the_authors_of_an_anonymous_dataset():
    assert "author =" not in _generate_bibtex(_fake_dataset(anonymous=True))


def test_a_draft_can_be_deleted_whatever_its_age_and_a_published_dataset_never():
    # Published datasets could be deleted within 30 days, which left their
    # DOI leading nowhere (DL-2); drafts had the same window for no reason.
    old_draft = DataSet(
        created_at=datetime.now(pytz.utc) - timedelta(days=400),
        ds_meta_data=DSMetaData(title="t", description="d", dataset_doi=None),
    )
    new_published = DataSet(
        created_at=datetime.now(pytz.utc) - timedelta(days=1),
        ds_meta_data=DSMetaData(title="t", description="d", dataset_doi="10.1/x"),
    )

    assert old_draft.is_deletable()
    assert not new_published.is_deletable()


def test_the_public_doi_url_outside_a_request_comes_from_the_environment(monkeypatch):
    from types import SimpleNamespace

    from flask import Flask

    monkeypatch.setenv("SERVER_NAME", "hub.example.org")
    monkeypatch.setenv("PREFERRED_URL_SCHEME", "https")
    dataset = SimpleNamespace(ds_meta_data=SimpleNamespace(dataset_doi="10.1/x"))

    with Flask(__name__).app_context():
        url = landing_url(dataset)

    assert url == "https://hub.example.org/doi/10.1/x/"


def test_a_draft_gets_a_doi_none_url_inside_a_request():
    from flask import Flask

    # A draft has no DOI to route to; it gets ".../doi/None" and the API
    # (to_dict's "url") must not fail building it.
    dataset = SimpleNamespace(
        ds_meta_data=SimpleNamespace(dataset_doi=None),
        is_synchronized=lambda: False,
        public_id="01J00000000000000000000000",
    )

    with Flask(__name__).test_request_context("/", base_url="http://hub.test"):
        url = landing_url(dataset)

    assert url == "http://hub.test/doi/None"


# ── the author a profile credits ─────────────────────────────────────────────


def test_a_profile_without_affiliation_credits_the_name_alone():
    """profile has no affiliation of its own; another feature adds it."""
    profile = SimpleNamespace(name="Ada", surname="Lovelace")

    assert profile_author(profile) == {
        "name": "Lovelace, Ada",
        "given_name": "Ada",
        "family_name": "Lovelace",
        "affiliation": "",
        "orcid": "",
        "myself": True,
    }


def test_a_profile_with_affiliation_and_orcid_credits_both():
    profile = SimpleNamespace(
        name="Ada",
        surname="Lovelace",
        affiliation="  Analytical Engine ",
        get_orcid=lambda: "0000-0002-1825-0097",
    )

    assert profile_author(profile) == {
        "name": "Lovelace, Ada",
        "given_name": "Ada",
        "family_name": "Lovelace",
        "affiliation": "Analytical Engine",
        "orcid": "0000-0002-1825-0097",
        "myself": True,
    }


def test_an_affiliation_is_cut_to_the_author_column():
    profile = SimpleNamespace(name="Ada", surname="", affiliation="x" * 255)

    author = profile_author(profile)

    assert author["name"] == "Ada"
    assert len(author["affiliation"]) == AUTHOR_FIELD_MAX_LENGTH


def test_a_profile_without_an_orcid_credits_none():
    profile = SimpleNamespace(
        name="Ada", surname="Lovelace", affiliation=None, get_orcid=lambda: None
    )

    assert profile_author(profile)["orcid"] == ""
    assert profile_author(profile)["affiliation"] == ""


@pytest.mark.parametrize(
    "profile",
    [None, SimpleNamespace(name="", surname=None), SimpleNamespace(name="  ")],
)
def test_a_profile_without_a_name_credits_nobody(profile):
    assert profile_author(profile) is None
