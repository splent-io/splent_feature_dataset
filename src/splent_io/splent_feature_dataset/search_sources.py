"""The hub's datasets as a public source of the framework's search.

One document per lineage, the version it shows: its newest one anyone may
read (D15, dataset's access policy, DS-2), so no draft and nothing
withdrawn is ever indexed, and the index may answer from what it stores. A
search feature (splent_feature_search) indexes and browses it, and explore
draws it; neither knows what a dataset is. What the features that know the
files add (the number of models, of features, the votes) comes through
register_search_field, over the same documents.

The facets a dataset is narrowed by are registered here, its type, its
tags, its year, whether it has a DOI, whether it names its authors; and so
are the orders a page offers, the newest first and the oldest.

When a version is published, edited, withdrawn or deleted, the lineage is
indexed again (the version it shows may have changed) through the search
feature's service, asked for by name: a hub without it loses nothing.
"""

from __future__ import annotations

import logging
from datetime import datetime

from flask import current_app
from flask_babel import lazy_gettext as _l
from markupsafe import Markup

from splent_framework.search import (
    BOOLEAN_FACET,
    DATE_FACET,
    TERMS,
    boolean,
    date,
    integer,
    keyword,
    nested,
    register_search_facet,
    register_search_sort,
    register_search_source,
    text,
)

logger = logging.getLogger(__name__)

KEY = "dataset"

FIELDS = {
    "title": text(boost=3, suggest=True),
    "content": text(),
    "authors": nested(
        name=text(suggest=True), affiliation=text(suggest=True), orcid=keyword()
    ),
    "tags": keyword(text=True),
    "publication_type": keyword(),
    "doi": keyword(),
    "pid": keyword(),
    "named_authors": boolean(),
    "has_doi": boolean(),
    "created_at": date(),
    "published_at": date(),
    "files_count": integer(),
    "size_bytes": integer(),
    "lineage_id": integer(),
}


def _access():
    from splent_io.splent_feature_dataset.services import DatasetAccessPolicy

    return DatasetAccessPolicy


def public_versions(dataset) -> list:
    """The versions of its lineage the search may show: none of a hidden one."""
    policy = _access()
    return [v for v in dataset.all_versions() if policy.is_listed(v)]


def shown_version(dataset):
    """The version a lineage shows: its newest one anyone may read, or None
    when no version of it is public."""
    versions = public_versions(dataset)
    return versions[-1] if versions else None


def lineage_key(dataset) -> str:
    """The id of a lineage's document: its first version's."""
    return f"dataset-{dataset.version_root().id}"


def _iso(moment):
    return moment.isoformat() if moment else None


def published_at(dataset):
    return getattr(dataset, "published_at", None) or dataset.created_at


def landing_of(dataset) -> str | None:
    from splent_io.splent_feature_dataset.urls import landing_path

    try:
        return landing_path(dataset)
    except Exception:
        return None


def description_of(meta) -> tuple[str, str]:
    """(markup, words) of a dataset's description (D21)."""
    if hasattr(meta, "description_text"):
        return str(meta.description_html), meta.description_text
    html = meta.description or ""
    return html, " ".join(Markup(html).striptags().split())


def identity_of(dataset) -> dict:
    """Its DOI under ``doi`` when it has one, its identifier under ``pid``
    whatever its scheme, and what the pages call it (DOI, or ID)."""
    return {
        "doi": dataset.ds_meta_data.dataset_doi,
        "pid": dataset.get_pid(),
        "pid_scheme": "doi" if dataset.has_doi() else dataset.pid_scheme,
        "identifier_label": dataset.identifier_label(),
    }


def items():
    """The version every lineage with a public one shows."""
    from splent_io.splent_feature_dataset.models import DataSet

    for root in DataSet.query.filter(DataSet.dataset_origin_id.is_(None)):
        shown = shown_version(root)
        if shown is not None:
            yield shown


def document(dataset) -> dict | None:
    """The document of ``dataset``'s lineage, or None when no version of it
    may be read by anyone."""
    from splent_io.splent_feature_dataset.models import public_authors

    versions = public_versions(dataset)
    if not versions:
        return None
    shown = versions[-1]
    meta = shown.ds_meta_data
    authors = public_authors(shown)
    description_html, description_text = description_of(meta)
    identity = identity_of(shown)
    return {
        "id": lineage_key(shown),
        "type": "dataset",
        "dataset_id": shown.id,
        "lineage_id": shown.version_root().id,
        "version": shown.dataset_version or 1,
        "versions_count": len(versions),
        "versions": [
            {
                "id": version.id,
                "version": version.dataset_version or 1,
                "doi": version.ds_meta_data.dataset_doi,
                "pid": version.get_pid(),
                "published_at": _iso(published_at(version)),
            }
            for version in versions
        ],
        "title": meta.title,
        "description": description_html,
        "content": f"{description_text} {meta.publication_doi or ''}".strip(),
        "publication_doi": meta.publication_doi,
        "dataset_doi": meta.dataset_doi,
        **identity,
        "has_doi": bool(identity["doi"]),
        "concept_doi": shown.get_concept_doi(),
        "landing_path": landing_of(shown),
        "authors": [
            {
                "name": a.name,
                "affiliation": getattr(a, "affiliation", None),
                "orcid": getattr(a, "orcid", None),
            }
            for a in authors
        ],
        "authors_is_anonymous": shown.is_anonymous(),
        "named_authors": not shown.is_anonymous() and bool(authors),
        "tags": [t.strip() for t in meta.tags.split(",") if t.strip()]
        if meta.tags
        else [],
        "publication_type": (
            meta.publication_type.value if meta.publication_type else None
        ),
        "publication_type_label": shown.get_cleaned_publication_type(),
        "created_at": shown.created_at.isoformat(),
        "published_at": _iso(published_at(shown)),
        "total_size_in_bytes": shown.get_file_total_size(),
        "size_bytes": shown.get_file_total_size(),
        "files_count": shown.get_files_count(),
    }


def present(found: dict) -> dict:
    """What a page and /api/v1/search show of a dataset found: its landing
    and identifier at the site's own address, its description cleaned, its
    date and size in words (schema_version 1 of the search API)."""
    from splent_framework.dates import format_datetime
    from splent_framework.rich_text import sanitize_html
    from splent_framework.sizes import format_size
    from splent_framework.urls import site_root

    # The id a client of schema_version 1 reads: the version shown's.
    found["id"] = found.get("dataset_id", found.get("id"))
    landing = found.get("landing_path")
    address = f"{site_root()}{landing}" if landing else None
    found["url"] = address or found.get("url")
    found.setdefault("identifier_label", "DOI" if found.get("dataset_doi") else "ID")
    doi = found.get("dataset_doi")
    found["identifier_text"] = doi or landing or found.get("url")
    found["identifier_copy"] = f"https://doi.org/{doi}" if doi else found.get("url")
    if found.get("description"):
        found["description"] = str(sanitize_html(found["description"]))
    if found.get("created_at"):
        try:
            found["created_at"] = format_datetime(
                datetime.fromisoformat(found["created_at"])
            )
        except (TypeError, ValueError):
            pass
    if "total_size_in_bytes" in found:
        found["total_size_in_human_format"] = format_size(found["total_size_in_bytes"])
    return found


def register(app) -> None:
    """The source, its facets and its orders. From init_feature."""
    from splent_io.splent_feature_dataset.models import PUBLICATION_TYPE_LABELS

    register_search_source(
        KEY,
        _l("Datasets"),
        fetch=None,
        resolve=lambda doc_id, user: None,
        items=items,
        document=document,
        fields=FIELDS,
        public=True,
        present=present,
        card="dataset/_search_card.html",
        order=10,
    )
    register_search_facet(
        "publication_type",
        _l("Publication type"),
        field="publication_type",
        kind=TERMS,
        sources=(KEY,),
        group=_l("Datasets"),
        order=10,
        size=30,
        labels={kind.value: label for kind, label in PUBLICATION_TYPE_LABELS.items()},
    )
    register_search_facet(
        "tags",
        _l("Tags"),
        field="tags",
        kind=TERMS,
        sources=(KEY,),
        group=_l("Datasets"),
        order=20,
        size=15,
    )
    register_search_facet(
        "published",
        _l("Published"),
        field="published_at",
        kind=DATE_FACET,
        sources=(KEY,),
        group=_l("Datasets"),
        order=30,
    )
    register_search_facet(
        "has_doi",
        _l("With a DOI"),
        field="has_doi",
        kind=BOOLEAN_FACET,
        sources=(KEY,),
        group=_l("Datasets"),
        order=40,
        help=_l(
            "Published on Zenodo, with a DOI, rather than with an identifier of this hub."
        ),
    )
    register_search_facet(
        "named_authors",
        _l("Only datasets that name their authors"),
        field="named_authors",
        kind=BOOLEAN_FACET,
        sources=(KEY,),
        group=_l("Datasets"),
        order=50,
    )
    register_search_sort(
        "newest", _l("Newest first"), ("published_at", "desc"), order=10
    )
    register_search_sort(
        "oldest", _l("Oldest first"), ("published_at", "asc"), order=20
    )


# ── Keeping the index in step ───────────────────────────────────────────


def _search():
    from splent_framework.services.service_locator import get_service_class

    try:
        return get_service_class(current_app._get_current_object(), "SearchService")()
    except (KeyError, RuntimeError):
        return None


def index_lineage(dataset) -> None:
    """Index the lineage of ``dataset`` again, or take it out when no version
    of it may be read any more. Best effort: a search outage never fails
    the change that triggered it."""
    search = _search()
    if search is None or not hasattr(search, "index_item"):
        return
    try:
        shown = shown_version(dataset)
        if shown is None:
            search.remove_item(KEY, lineage_key(dataset))
        else:
            search.index_item(KEY, shown)
    except Exception as error:  # noqa: BLE001 - the change itself stands
        logger.warning("Search not updated for dataset %s: %s", dataset.id, error)


def remove_lineage(root_id) -> None:
    search = _search()
    if search is None or not hasattr(search, "remove_item"):
        return
    try:
        search.remove_item(KEY, f"dataset-{root_id}")
    except Exception as error:  # noqa: BLE001
        logger.warning("Search not updated for dataset %s: %s", root_id, error)
