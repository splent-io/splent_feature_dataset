"""The addresses of a dataset, built in one place (DL-8).

The models answer what a dataset is, and never read the request: its
landing and its download are built here, on the site's own address
(splent_framework.urls: the deployment's SERVER_NAME, else the request's).
"""

from urllib.parse import urlsplit

from flask import has_request_context, url_for


def site_root() -> str:
    """The site's own address, without a trailing slash: the framework's
    (splent_framework.urls), the deployment's SERVER_NAME whatever the
    request's Host says, else the request's own."""
    from splent_framework.urls import site_root as framework_site_root

    return framework_site_root()


def landing_url(dataset) -> str:
    """The public landing of ``dataset``: /doi/<doi>/ for a DOI, or the
    landing its provider names for an identifier of the hub's own, else
    the canonical /records/<public_id>/ (local_publication's). A draft has
    no DOI and gets ".../doi/None", which API v1 has always answered
    with."""
    from splent_io.splent_feature_dataset.fair_metadata import provider_landing

    doi = dataset.ds_meta_data.dataset_doi
    if not doi:
        landing = provider_landing(dataset) or record_url(dataset)
        if landing:
            return landing
    if has_request_context() and doi:
        # The route's path on the site's own address, never on the Host the
        # request carried.
        return site_root() + url_for("dataset.subdomain_index", doi=doi)
    # Outside a request, the address the route answers, with its slash; a
    # draft's ".../doi/None" stays as API v1 has always answered it.
    return f"{site_root()}/doi/{doi}/" if doi else f"{site_root()}/doi/{doi}"


def landing_path(dataset) -> str:
    """The path of the landing of ``dataset``, from /doi on."""
    url = landing_url(dataset)
    index = url.find("/doi")
    if index != -1:
        return url[index:]
    return urlsplit(url).path or url


def record_url(dataset) -> str | None:
    """The canonical landing of ``dataset`` (CO-5), /records/<public_id>/,
    or None for a draft, which has no landing."""
    if not dataset.is_synchronized() or not dataset.public_id:
        return None
    if has_request_context():
        return site_root() + url_for("dataset.record", pid=dataset.public_id)
    return f"{site_root()}/records/{dataset.public_id}/"


def download_url(dataset) -> str:
    """Where API v1 says a dataset is downloaded: /dataset/download/<id>,
    the address of version 2.12 (CO-1)."""
    return f"{site_root()}/dataset/download/{dataset.id}"
