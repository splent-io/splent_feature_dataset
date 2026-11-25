"""The hub's datasets as a public source of the framework's search
(search_sources.py), built from a real database.

One document per lineage, at the version it shows: its newest one anyone
may read (D15, DS-2), so no draft and nothing withdrawn is ever indexed.
The signals of a dataset's life keep the search in step through the search
feature's service, asked for by name: ``search`` stands in for it and keeps
what it is sent, as an index would.
"""

from types import SimpleNamespace

import pytest
from splent_framework.db import db

from splent_io.splent_feature_dataset import search_sources
from splent_io.splent_feature_dataset.models import DatasetStatus, PublicationType

REASON = "Requested by its authors"


@pytest.fixture
def search(test_app, monkeypatch):
    """The search feature's service, as dataset asks for it by name: one
    that keeps the documents it is sent, by source and id, as an index
    would (``held``), and what it was asked (``asked``). ``broken`` makes
    it fail as a node that is down does."""
    from splent_framework.search import search_document
    from splent_framework.services.service_locator import register_service

    index = SimpleNamespace(held={}, asked=[], broken=False)

    class FakeSearch:
        def _answer(self, *asked):
            index.asked.append(asked)
            if index.broken:
                raise RuntimeError("the search node is down")

        def index_item(self, source_key, item):
            self._answer("index", source_key, item.id)
            document = search_document(source_key, item)
            if document is None:
                return False
            index.held[(source_key, document["id"])] = document
            return True

        def remove_item(self, source_key, doc_id):
            self._answer("remove", source_key, doc_id)
            return index.held.pop((source_key, doc_id), None) is not None

        def remove_matching(self, source_key, field_name, value):
            self._answer("remove_matching", source_key, field_name, value)
            gone = [
                key
                for key, document in index.held.items()
                if key[0] == source_key and document.get(field_name) == value
            ]
            for key in gone:
                del index.held[key]
            return len(gone)

    def documents(source_key="dataset"):
        return {key[1]: doc for key, doc in index.held.items() if key[0] == source_key}

    index.documents = documents
    monkeypatch.setattr(
        test_app, "splent_services", dict(getattr(test_app, "splent_services", {}))
    )
    register_service(test_app, "SearchService", FakeSearch)
    return index


def _withdraw(dataset):
    from splent_io.splent_feature_dataset.services import DataSetService

    return DataSetService().withdraw(dataset, REASON)


# ── The document ─────────────────────────────────────────────────────────────


def test_a_published_dataset_is_the_document_of_its_lineage(
    clean_database, make_user, make_dataset
):
    dataset = make_dataset(make_user())

    doc = search_sources.document(dataset)

    assert (doc["id"], doc["type"]) == (f"dataset-{dataset.id}", "dataset")
    assert doc["dataset_id"] == doc["lineage_id"] == dataset.id
    assert (doc["version"], doc["versions_count"]) == (1, 1)
    assert doc["title"] == "Test dataset"
    assert doc["dataset_doi"] == doc["doi"] == doc["pid"] == "10.1234/test1"
    assert (doc["pid_scheme"], doc["identifier_label"], doc["has_doi"]) == (
        "doi",
        "DOI",
        True,
    )
    assert doc["landing_path"].rstrip("/") == "/doi/10.1234/test1"
    # Its absolute address is the answer's, at the host it is asked at.
    assert "url" not in doc
    assert doc["published_at"] and doc["created_at"]
    assert doc["tags"] == ["uvl", "test"]
    assert doc["publication_type"] == PublicationType.JOURNAL_ARTICLE.value
    assert doc["authors"] == [
        {
            "name": "Ada Lovelace",
            "affiliation": "Analytical Engine",
            "orcid": "0000-0002-1825-0097",
        }
    ]
    assert doc["named_authors"] is True and doc["authors_is_anonymous"] is False
    assert doc["size_bytes"] == doc["total_size_in_bytes"]
    assert [d.id for d in search_sources.items()] == [dataset.id]


def test_what_a_page_shows_of_a_dataset_found(
    test_app, clean_database, make_user, make_dataset
):
    """present(): its landing at the site's own address, its DOI to copy,
    its date and size in words, and the id a client of schema_version 1
    reads, the version shown's."""
    from splent_framework.urls import site_root

    dataset = make_dataset(make_user())
    doc = search_sources.document(dataset)

    with test_app.test_request_context("/"):
        shown = search_sources.present(dict(doc))
        root = site_root()

    assert shown["id"] == dataset.id
    assert shown["url"] == f"{root}{doc['landing_path']}"
    assert shown["identifier_text"] == "10.1234/test1"
    assert shown["identifier_copy"] == "https://doi.org/10.1234/test1"
    assert shown["total_size_in_human_format"]
    assert shown["created_at"] != doc["created_at"]


def test_a_lineage_is_one_document_at_its_newest_public_version(
    clean_database, make_user, make_dataset
):
    user = make_user()
    first = make_dataset(user, doi="10.1234/v1", title="Pizza v1")
    second = make_dataset(user, doi="10.1234/v2", title="Pizza v2", origin=first)

    doc = search_sources.document(first)

    assert search_sources.document(second) == doc
    assert (doc["id"], doc["dataset_id"], doc["title"], doc["doi"]) == (
        f"dataset-{first.id}",
        second.id,
        "Pizza v2",
        "10.1234/v2",
    )
    assert (doc["lineage_id"], doc["version"], doc["versions_count"]) == (
        first.id,
        2,
        2,
    )
    assert [(v["id"], v["doi"]) for v in doc["versions"]] == [
        (first.id, "10.1234/v1"),
        (second.id, "10.1234/v2"),
    ]
    assert [shown.id for shown in search_sources.items()] == [second.id]


def test_a_version_draft_does_not_shadow_the_version_shown(
    clean_database, make_user, make_dataset
):
    user = make_user()
    first = make_dataset(user, doi="10.1234/v1")
    make_dataset(user, doi=None, title="The next version", origin=first)

    doc = search_sources.document(first)

    assert (doc["dataset_id"], doc["versions_count"]) == (first.id, 1)


def test_an_unpublished_dataset_is_not_indexed(
    clean_database, make_user, make_dataset, search
):
    draft = make_dataset(make_user(), doi=None)

    search_sources.index_lineage(draft)

    assert search_sources.document(draft) is None
    assert list(search_sources.items()) == []
    assert search.held == {}


def test_an_anonymous_dataset_is_indexed_without_its_authors(
    clean_database, make_user, make_dataset
):
    dataset = make_dataset(make_user())
    # An author row an anonymous dataset kept before its authorship went
    # private: the search names it no more than any other output.
    dataset.ds_meta_data.dataset_anonymous = True
    dataset.visibility = "anonymous"
    db.session.commit()

    doc = search_sources.document(dataset)

    assert doc["authors"] == []
    assert doc["authors_is_anonymous"] is True and doc["named_authors"] is False
    assert "Ada" not in doc["content"]


def test_an_identifier_of_the_hubs_own_is_no_doi(
    test_app, clean_database, make_user, make_dataset
):
    """A dataset published on the hub (local_publication's) holds its
    identifier under pid, and nothing under doi, which only a DOI fills."""
    dataset = make_dataset(make_user(), doi=None)
    dataset.pid, dataset.pid_scheme = dataset.public_id, "local"
    dataset.status = DatasetStatus.PUBLISHED.value
    db.session.commit()

    doc = search_sources.document(dataset)
    with test_app.test_request_context("/"):
        shown = search_sources.present(dict(doc))

    assert doc["doi"] is None and doc["dataset_doi"] is None
    assert doc["has_doi"] is False
    assert (doc["pid"], doc["pid_scheme"], doc["identifier_label"]) == (
        dataset.public_id,
        "local",
        "ID",
    )
    assert doc["versions"][0]["pid"] == dataset.public_id
    assert shown["identifier_label"] == "ID"
    assert shown["identifier_text"] == doc["landing_path"]
    assert shown["identifier_copy"] == shown["url"]


def test_a_description_is_indexed_as_its_words_and_drawn_as_its_markup(
    test_app, clean_database, make_user, make_dataset
):
    """The search matches the words of a description, Markdown or the HTML
    inherited from version 2.12, and a page draws its markup, cleaned (D21)."""
    dataset = make_dataset(make_user())
    meta = dataset.ds_meta_data
    meta.description = "Feature **models** of _pizzas_\n\n- one"
    meta.description_format = "markdown"
    db.session.commit()

    doc = search_sources.document(dataset)

    assert "Feature models of pizzas one" in doc["content"]
    assert "**" not in doc["content"]
    assert doc["description"].startswith(
        "<p>Feature <strong>models</strong> of <em>pizzas</em></p>"
    )

    meta.description = (
        "<p>Inherited <b>HTML</b></p><p>words</p>"
        "<script>alert('x')</script><img src=x onerror=alert(1)>"
    )
    meta.description_format = "html_legacy"
    db.session.commit()

    doc = search_sources.document(dataset)
    with test_app.test_request_context("/"):
        shown = search_sources.present(dict(doc))

    assert "Inherited HTML words" in doc["content"]
    assert "<p>Inherited <b>HTML</b></p><p>words</p>" in shown["description"]
    assert "<script" not in shown["description"]
    assert "onerror" not in shown["description"]


# ── What a source registers ──────────────────────────────────────────────────


def test_the_facets_and_orders_a_dataset_is_narrowed_by(test_app):
    from splent_framework.search import (
        BOOLEAN_FACET,
        DATE_FACET,
        TERMS,
        get_search_facet,
        get_search_sort,
        get_search_source,
    )

    source = get_search_source("dataset")
    kinds = {
        key: get_search_facet(key).kind
        for key in ("publication_type", "tags", "published", "has_doi", "named_authors")
    }

    assert source["public"] and source["card"] == "dataset/_search_card.html"
    assert kinds == {
        "publication_type": TERMS,
        "tags": TERMS,
        "published": DATE_FACET,
        "has_doi": BOOLEAN_FACET,
        "named_authors": BOOLEAN_FACET,
    }
    assert get_search_facet("tags").sources == ("dataset",)
    assert get_search_facet("publication_type").label_of("book") == "Book"
    assert get_search_sort("newest").clauses == (("published_at", "desc"),)
    assert get_search_sort("oldest").clauses == (("published_at", "asc"),)


def test_the_search_finds_a_published_dataset_by_its_words(
    test_app, clean_database, make_user, make_dataset, monkeypatch
):
    """Browsed in memory, as a hub without a search node does: the words of
    its title and of its authors find it, a draft is never found, and the
    facets count it."""
    memory = pytest.importorskip("splent_io.splent_feature_search.memory")
    from splent_io.splent_feature_search.faceted import Browse
    from splent_io.splent_feature_search.services import SearchService

    monkeypatch.setattr(SearchService, "engine", lambda self: None)
    memory.forget()
    user = make_user()
    make_dataset(user, title="Pizza models", tags="food, uvl")
    make_dataset(user, doi=None, title="Pizza draft")

    try:
        by_title = SearchService().browse(Browse(query="pizza", sources=("dataset",)))
        by_author = SearchService().browse(Browse(query="lovelace"))
    finally:
        memory.forget()

    assert [r["document"]["title"] for r in by_title["results"]] == ["Pizza models"]
    assert [r["document"]["title"] for r in by_author["results"]] == ["Pizza models"]
    tags = {item["value"]: item["count"] for item in by_title["facets"]["tags"]}
    assert tags == {"food": 1, "uvl": 1}
    assert by_title["facets"]["has_doi"][0]["value"] is True


# ── Keeping the search in step ───────────────────────────────────────────────


def test_publishing_indexes_the_lineage(
    test_app, clean_database, make_user, make_dataset, search
):
    from splent_io.splent_feature_dataset.signals import dataset_published

    dataset = make_dataset(make_user())

    dataset_published.send(test_app, dataset=dataset)

    assert list(search.documents()) == [f"dataset-{dataset.id}"]


def test_a_withdrawn_newest_version_shows_the_one_before(
    clean_database, make_user, make_dataset, search
):
    """dataset-withdrawn indexes the lineage again: its DOI answers with a
    tombstone, and the version before it is what anyone may read (DL-2)."""
    user = make_user()
    first = make_dataset(user, doi="10.1234/v1")
    second = make_dataset(user, doi="10.1234/v2", origin=first)
    search_sources.index_lineage(first)
    assert search.documents()[f"dataset-{first.id}"]["dataset_id"] == second.id

    _withdraw(second)

    doc = search.documents()[f"dataset-{first.id}"]
    assert (doc["dataset_id"], doc["versions_count"]) == (first.id, 1)


def test_a_withdrawn_dataset_leaves_the_search(
    clean_database, make_user, make_dataset, search
):
    """A lineage nobody may read any version of leaves the search, and
    indexing it again adds nothing: the search holds what anyone may read
    (DS-2, DL-2)."""
    dataset = make_dataset(make_user())
    search_sources.index_lineage(dataset)
    assert search.documents()

    _withdraw(dataset)

    assert search.documents() == {}
    search_sources.index_lineage(dataset)
    assert search.documents() == {}
    assert list(search_sources.items()) == []


def test_a_deleted_dataset_leaves_the_search(
    test_app, clean_database, make_user, make_dataset, search
):
    from splent_io.splent_feature_dataset.signals import dataset_deleted

    user = make_user()
    dataset = make_dataset(user)
    search_sources.index_lineage(dataset)

    dataset_deleted.send(test_app, dataset_id=dataset.id, user_id=user.id)

    assert search.documents() == {}


def test_a_vote_reindexes_the_lineage_once(
    test_app, clean_database, make_user, make_dataset, search
):
    """rating announces a vote for every version of the lineage, which has
    one document: it is indexed once."""
    from splent_framework.signals.registry import get_signal

    rated = get_signal("dataset-rated")
    if rated is None:
        pytest.skip("the votes are rating's, which this app does not have")
    user = make_user()
    first = make_dataset(user, doi="10.1234/v1")
    second = make_dataset(user, doi="10.1234/v2", origin=first)

    for version in (first, second):
        rated.send(test_app, dataset=version)

    assert [a for a in search.asked if a[0] == "index"] == [
        ("index", "dataset", second.id)
    ]
    assert search.documents()[f"dataset-{first.id}"]["dataset_id"] == second.id


def test_a_search_outage_does_not_fail_the_change(
    test_app, clean_database, make_user, make_dataset, search
):
    from splent_io.splent_feature_dataset.signals import dataset_published

    dataset = make_dataset(make_user())
    search.broken = True

    dataset_published.send(test_app, dataset=dataset)
    _withdraw(dataset)

    assert search.asked and search.held == {}
    db.session.expire_all()
    assert dataset.status == DatasetStatus.WITHDRAWN.value


def test_a_hub_without_a_search_feature_loses_nothing(
    test_app, clean_database, make_user, make_dataset, monkeypatch
):
    services = dict(getattr(test_app, "splent_services", {}))
    services.pop("SearchService", None)
    monkeypatch.setattr(test_app, "splent_services", services)
    dataset = make_dataset(make_user())

    search_sources.index_lineage(dataset)
    search_sources.remove_lineage(dataset.id)
    _withdraw(dataset)

    assert dataset.status == DatasetStatus.WITHDRAWN.value
