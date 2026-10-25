"""What API v1 answers about a dataset, its files and its versions.

The bodies its routes send (routes_api.py), built here, apart from the
routes and from the model: what dataset_api takes with it when the API
leaves this feature (H7). They keep v1's keys, and what came later goes
after them (CO-1: additive only).
"""

from splent_io.splent_feature_dataset import descriptions
from splent_io.splent_feature_dataset.sizes import human_size
from splent_io.splent_feature_dataset.urls import download_url, site_root


def dataset_payload(dataset) -> dict:
    """A dataset, as v1's list and detail answer it (DataSet.to_dict)."""
    meta = dataset.ds_meta_data
    files = dataset.files()
    size = sum(file.size for file in files)
    return {
        "title": meta.title,
        "id": dataset.id,
        "created_at": dataset.created_at.isoformat() if dataset.created_at else None,
        "created_at_timestamp": int(dataset.created_at.timestamp()),
        # HTML, as v1 always answered it: the description as a reader is
        # shown it, rendered and cleaned (D21).
        "description": str(meta.description_html),
        "authors": [author.to_dict() for author in dataset.public_authors()],
        "publication_type": dataset.get_cleaned_publication_type(),
        "publication_doi": meta.publication_doi,
        "dataset_doi": meta.dataset_doi,
        "dataset_concept_doi": meta.dataset_concept_doi,
        "dataset_version": dataset.dataset_version,
        "dataset_origin_id": dataset.dataset_origin_id,
        "metadata_synced": meta.metadata_synced,
        "tags": meta.tags.split(",") if meta.tags else [],
        "url": dataset.landing_url(),
        "download": download_url(dataset),
        "zenodo": dataset.record_url(),
        "files": [file.to_dict() for file in files],
        "files_count": len(files),
        "total_size_in_bytes": size,
        "total_size_in_human_format": human_size(size),
        # Added in dataset 0.7.0, after the keys v1 always had: the
        # lifecycle, and the identifier whatever its scheme (F5-3).
        "status": dataset.get_status().value,
        "provider": dataset.provider,
        "pid": dataset.get_pid(),
        "pid_scheme": dataset.pid_scheme or ("doi" if dataset.has_doi() else None),
        "landing_url": dataset.landing_url() if dataset.is_synchronized() else None,
        # Added in dataset 0.13.0 (D21): the Markdown its author wrote, None
        # for one inherited as HTML, and which of the two it is.
        "description_markdown": meta.description_markdown,
        "description_format": descriptions.of(meta)[1],
    }


def files_payload(dataset) -> list[dict]:
    """A dataset's files, with the public raw URL (/doi/<doi>/files/raw/
    <name>/) when the dataset has a DOI, and hubfile's (/hubfiles/raw/<id>/
    <name>) when it is published under an identifier that is no DOI."""
    doi = dataset.ds_meta_data.dataset_doi
    published = doi or dataset.is_synchronized()
    root = site_root()
    files = []
    for hubfile in dataset.files():
        entry = {"name": hubfile.name}
        if doi:
            entry["raw_url"] = f"{root}/doi/{doi}/files/raw/{hubfile.name}/"
        elif published:
            entry["raw_url"] = f"{root}/hubfiles/raw/{hubfile.id}/{hubfile.name}"
        files.append(entry)
    return files


def published_payload(dataset, message: str) -> dict:
    """What publish answers for a published dataset, v1's keys first, then
    those added in dataset 0.7.0 (pid, pid_scheme, provider, landing_url)."""
    meta = dataset.ds_meta_data
    return {
        "message": message,
        "dataset_id": dataset.id,
        "doi": meta.dataset_doi,
        "concept_doi": meta.dataset_concept_doi,
        "deposition_id": dataset.deposition_id(),
        "files": files_payload(dataset),
        "pid": dataset.get_pid(),
        "pid_scheme": dataset.pid_scheme or ("doi" if dataset.has_doi() else None),
        "provider": dataset.provider,
        "landing_url": dataset.landing_url(),
    }


def version_payload(version) -> dict:
    """What new-version answers for the version it published."""
    meta = version.ds_meta_data
    return {
        "message": "New version published.",
        "dataset_id": version.id,
        "doi": meta.dataset_doi,
        "concept_doi": meta.dataset_concept_doi,
        "version": version.dataset_version,
        "files": files_payload(version),
        "pid": version.get_pid(),
        "pid_scheme": version.pid_scheme or ("doi" if version.has_doi() else None),
        "provider": version.provider,
        "landing_url": version.landing_url(),
    }


def version_entry(dataset, latest_id: int) -> dict:
    """One node of a version lineage.

    ``publication_date`` is the moment the version record was created, which is
    when it was published for datasets minted through the API. It is null while
    a version has no DOI, so an unpublished draft never looks published.
    """
    doi = dataset.ds_meta_data.dataset_doi
    return {
        "dataset_id": dataset.id,
        "version": dataset.dataset_version,
        "doi": doi,
        "publication_date": dataset.created_at.isoformat()
        if (doi and dataset.created_at)
        else None,
        "created_at": dataset.created_at.isoformat() if dataset.created_at else None,
        "is_latest": dataset.id == latest_id,
    }


def latest_of(lineage: list):
    """The version a client should be sent to.

    Published versions win over unpublished ones. The last element of the
    lineage is not good enough on its own: a version whose publication failed
    would be advertised as the newest record with a null DOI, sending clients
    at something that does not exist on Zenodo.
    """
    published = [dataset for dataset in lineage if dataset.ds_meta_data.dataset_doi]
    return (published or lineage)[-1]


def lineage_payload(lineage: list) -> dict:
    """A whole version lineage, oldest first."""
    latest = latest_of(lineage)
    concept_doi = next(
        (
            ds.ds_meta_data.dataset_concept_doi
            for ds in lineage
            if ds.ds_meta_data.dataset_concept_doi
        ),
        None,
    )
    return {
        "concept_doi": concept_doi,
        "total_versions": len(lineage),
        "latest": {
            "dataset_id": latest.id,
            "version": latest.dataset_version,
            "doi": latest.ds_meta_data.dataset_doi,
        },
        "versions": [version_entry(dataset, latest.id) for dataset in lineage],
    }
