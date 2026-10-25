"""What a dataset's metadata says, for every record of it: who publishes it,
under which license, its identifier and its landing, the article it
supplements, its keywords, and the formats of its files.

The FAIR descriptions of a dataset (schema.org JSON-LD, DataCite JSON,
Turtle, RDF/XML), its citations, the signposting of its landing and the
meta tags of its page are splent_feature_citation's since 0.13.0 (CT-1),
which builds them from these: this module wrote each serialisation on its
own, with the creation date for every date and version 1 for every
version. build_datacite_json stays one minor, as the record zenodo's tests
compare a deposit with.

Every record names the same organisation as its publisher, its provider and
its data catalog: DATASET_PUBLISHER_NAME and DATASET_CATALOG_URL, read by
site_publisher() (see config.py for their defaults), and the same license,
DATASET_LICENSE, read by dataset_license().

The record a publication provider deposits comes from here too
(deposit_for): the same authors, keywords, license and related article as
the DataCite record, so the two cannot drift (PB-6).

A dataset is identified by its DOI, or by the identifier its provider
minted when it is not a DOI (local_publication's): that one has no
doi.org address, and its landing is the one the provider names.

What format a dataset's files are in is the file types' to say: the feature
that knows a type registers its media type, and the specification its files
conform to, with register_format (uvl registers the UVL model's). A file of a
type nobody registered is application/octet-stream and conforms to nothing.
"""

from __future__ import annotations

import os
import re
from typing import NamedTuple
from urllib.parse import urlsplit

from flask import current_app, has_app_context, has_request_context, request

from splent_io.splent_feature_dataset import descriptions
from splent_io.splent_feature_dataset.models import LEGACY_PROVIDER, public_authors
from splent_io.splent_feature_dataset.publication import (
    DOI,
    Creator,
    Deposit,
    RelatedIdentifier,
    provider_of,
)


class License(NamedTuple):
    """A license a dataset is published under: its SPDX identifier, its
    name and the address of its text."""

    spdx: str
    name: str
    url: str


#: The licenses DATASET_LICENSE may name, by their SPDX identifier.
LICENSES = {
    "CC-BY-4.0": License(
        "CC-BY-4.0",
        "Creative Commons Attribution 4.0 International",
        "https://creativecommons.org/licenses/by/4.0/",
    ),
    "CC-BY-SA-4.0": License(
        "CC-BY-SA-4.0",
        "Creative Commons Attribution Share Alike 4.0 International",
        "https://creativecommons.org/licenses/by-sa/4.0/",
    ),
    "CC0-1.0": License(
        "CC0-1.0",
        "Creative Commons Zero v1.0 Universal",
        "https://creativecommons.org/publicdomain/zero/1.0/",
    ),
}
DEFAULT_LICENSE = "CC-BY-4.0"


class Format(NamedTuple):
    """What the files of a type are: their media type, and the address of
    the specification they conform to, if any."""

    media_type: str
    conforms_to: str | None = None


#: A file of a type nobody registered.
UNKNOWN_FORMAT = Format("application/octet-stream")

_formats: dict[str, Format] = {}


def register_format(artifact_type: str, media_type: str, conforms_to=None) -> None:
    """Say what the files of ``artifact_type`` (hubfile's type of a file)
    are, for the metadata of every dataset that holds one."""
    _formats[artifact_type] = Format(media_type, conforms_to)


def file_format(hubfile) -> Format:
    return _formats.get(getattr(hubfile, "artifact_type", None), UNKNOWN_FORMAT)


def dataset_formats(dataset) -> list[Format]:
    """The formats of a dataset's files, each once, in the order of its
    files."""
    return list(dict.fromkeys(file_format(f) for f in dataset.files()))


def _media_types(dataset) -> list[str]:
    return list(dict.fromkeys(fmt.media_type for fmt in dataset_formats(dataset)))


def dataset_license() -> License:
    """The license every dataset is published under, DATASET_LICENSE (one of
    LICENSES; the schema refuses another), CC-BY-4.0 by default."""
    config = current_app.config if has_app_context() else {}
    spdx = str(config.get("DATASET_LICENSE") or DEFAULT_LICENSE)
    return LICENSES.get(spdx, LICENSES[DEFAULT_LICENSE])


class Publisher(NamedTuple):
    """Who publishes the datasets, and the address of the catalog holding
    them: the publisher, the provider and the data catalog of every record."""

    name: str
    url: str


def site_publisher(host_url: str | None = None) -> Publisher:
    """The publisher the metadata names, from the product's settings.

    The address is DATASET_CATALOG_URL, else the site's own: ``host_url``,
    the root the request reached, or outside a request PREFERRED_URL_SCHEME
    and SERVER_NAME. The name is DATASET_PUBLISHER_NAME, else SITE_NAME,
    else the host name of that address, since DataCite requires a
    publisher. Both are read on every call, because SITE_NAME may come from
    a feature that loads after this one.
    """
    config = current_app.config
    url = (
        str(config.get("DATASET_CATALOG_URL") or "").strip()
        or host_url
        or _site_root(config)
    ).rstrip("/")
    name = (
        str(config.get("DATASET_PUBLISHER_NAME") or "").strip()
        or str(config.get("SITE_NAME") or "").strip()
        or urlsplit(url).netloc
    )
    return Publisher(name, url)


def _site_root(config) -> str:
    if has_request_context():
        return request.host_url
    # The same settings landing_url builds a link from outside a request.
    scheme = (
        os.getenv("PREFERRED_URL_SCHEME")
        or config.get("PREFERRED_URL_SCHEME")
        or "http"
    )
    server = config.get("SERVER_NAME") or os.getenv("SERVER_NAME") or "localhost"
    return f"{scheme}://{server}"


def _doi_url(doi):
    if not doi:
        return None
    return doi if doi.startswith("http") else f"https://doi.org/{doi}"


def _zenodo_url(deposition_id):
    return f"https://zenodo.org/record/{deposition_id}" if deposition_id else None


def normalized_keywords(tags) -> list[str]:
    """The tags of a dataset as every record names them: trimmed, without
    blanks, and each once whatever its case, in the order they were
    written. ``tags`` is the comma separated column, or a list."""
    if isinstance(tags, str) or tags is None:
        tags = (tags or "").split(",")
    keywords, seen = [], set()
    for tag in tags:
        keyword = " ".join(str(tag).split())
        if keyword and keyword.casefold() not in seen:
            seen.add(keyword.casefold())
            keywords.append(keyword)
    return keywords


def _keywords(dataset):
    return normalized_keywords(dataset.ds_meta_data.tags)


#: A DOI, bare or inside an address such as https://doi.org/10.1234/abcd.
DOI_PATTERN = re.compile(r"10\.\d{4,9}/[^\s\"<>]*[^\s\"<>.,;:)]")


def article_identifier(meta) -> tuple[str, str] | None:
    """The article a dataset supplements, read from its publication DOI
    field, as (identifier, scheme): its DOI when one can be read in it,
    else the field when it is an http or https address, else None. A
    record names nothing it cannot read: a provider refuses the whole
    record over an identifier it does not understand."""
    raw = (getattr(meta, "publication_doi", None) or "").strip()
    match = DOI_PATTERN.search(raw)
    if match:
        return match.group(0), DOI
    if raw.lower().startswith(("http://", "https://")):
        return raw, "url"
    return None


def dataset_pid(dataset) -> tuple[str | None, str | None]:
    """(identifier, scheme) of a published dataset: its DOI, or what its
    provider minted (DataSet.pid). (None, None) for a draft."""
    doi = dataset.ds_meta_data.dataset_doi
    if doi:
        return doi, DOI
    pid = getattr(dataset, "pid", None)
    if pid:
        return pid, getattr(dataset, "pid_scheme", None)
    return None, None


def provider_landing(dataset) -> str | None:
    """Where the record of a dataset that has no DOI is read, as its
    provider says (local_publication's /records/<pid>/), or None."""
    pid, scheme = dataset_pid(dataset)
    if not pid or scheme == DOI:
        return None
    provider = provider_of(dataset)
    return provider.landing_url(pid) if provider is not None else None


def record_url(dataset) -> str | None:
    """The page of the dataset's record at its provider (Zenodo's record),
    or None for a provider without one. A dataset with a Zenodo deposition
    whose provider the product no longer installs, or from before the
    providers, gets zenodo.org's address, as it always had; one of any other
    provider the product no longer installs, none."""
    record_id = getattr(dataset, "publisher_record_id", None)
    provider = provider_of(dataset)
    if provider is not None and record_id:
        return provider.record_url(str(record_id))
    if (getattr(dataset, "provider", None) or LEGACY_PROVIDER) != LEGACY_PROVIDER:
        return None
    return _zenodo_url(dataset.ds_meta_data.deposition_id)


def _version(dataset) -> str:
    return str(getattr(dataset, "dataset_version", None) or 1)


def _orcid_url(raw):
    if not raw:
        return None
    return raw if raw.startswith("http") else f"https://orcid.org/{raw}"


def _date(dataset):
    return dataset.created_at.strftime("%Y-%m-%d") if dataset.created_at else None


def _year(dataset):
    return dataset.created_at.year if dataset.created_at else None


def build_datacite_json(dataset, publisher: Publisher | None = None):
    """The DataCite record a deposit says the same as (PB-6). Deprecated:
    citation's ``datacite`` is the record the landing serves (CT-1); this
    one stays one minor, for zenodo's tests, which compare a deposit with
    it."""
    meta = dataset.ds_meta_data
    publisher = publisher or site_publisher()
    license = dataset_license()
    creators = []
    for a in public_authors(dataset):
        c = {"name": a.name, "nameType": "Personal"}
        if getattr(a, "family_name", None):
            c["familyName"] = a.family_name
            if getattr(a, "given_name", None):
                c["givenName"] = a.given_name
        if a.affiliation:
            c["affiliation"] = [{"name": a.affiliation}]
        orcid = _orcid_url(a.orcid)
        if orcid:
            c["nameIdentifiers"] = [
                {
                    "nameIdentifier": orcid,
                    "nameIdentifierScheme": "ORCID",
                    "schemeUri": "https://orcid.org",
                }
            ]
        creators.append(c)
    if not creators:
        # DataCite asks for a creator, and an anonymous record names nobody:
        # the same "Anonymous" the deposit at the publisher carries.
        creators = [{"name": "Anonymous"}]
    attrs = {
        "doi": meta.dataset_doi,
        "url": _doi_url(meta.dataset_doi) or provider_landing(dataset),
        "titles": [{"title": meta.title, "lang": "en"}],
        "creators": creators,
        "publisher": publisher.name,
        "publicationYear": _year(dataset),
        "types": {
            "resourceType": "Dataset",
            "resourceTypeGeneral": "Dataset",
            "schemaOrg": "Dataset",
        },
        "descriptions": [
            {
                "description": str(descriptions.html_of(meta)),
                "descriptionType": "Abstract",
                "lang": "en",
            }
        ],
        "subjects": [{"subject": k, "lang": "en"} for k in _keywords(dataset)],
        "rightsList": [
            {
                "rights": license.name,
                "rightsUri": license.url,
                "rightsIdentifier": license.spdx.lower(),
                "rightsIdentifierScheme": "SPDX",
                "schemeUri": "https://spdx.org/licenses/",
            }
        ],
        "language": "en",
        "formats": _media_types(dataset),
        "version": _version(dataset),
        "dates": [{"date": _date(dataset), "dateType": "Issued"}]
        if _date(dataset)
        else [],
    }
    relations = []
    source = record_url(dataset)
    if source:
        relations.append(
            {
                "relatedIdentifier": source,
                "relatedIdentifierType": "URL",
                "relationType": "IsIdenticalTo",
            }
        )
    article = article_identifier(meta)
    if article:
        relations.append(
            {
                "relatedIdentifier": article[0],
                "relatedIdentifierType": "DOI" if article[1] == DOI else "URL",
                "relationType": "IsSupplementTo",
            }
        )
    if relations:
        attrs["relatedIdentifiers"] = relations
    return {"data": {"type": "dois", "id": meta.dataset_doi or "", "attributes": attrs}}


def _anonymous(dataset) -> bool:
    """Whether ``dataset`` names nobody, read from the dataset itself: its
    visibility, or the flag of its metadata."""
    is_anonymous = getattr(dataset, "is_anonymous", None)
    if callable(is_anonymous) and is_anonymous() is True:
        return True
    return getattr(dataset.ds_meta_data, "dataset_anonymous", False) is True


def provenance_note(dataset) -> str | None:
    """Say, on the record itself, who published it through the API.

    Author credit sent by an API client is a claim about somebody else, and
    a published record is permanent. Without this the record carries a
    name and possibly an ORCID with no indication of where the attribution
    came from, so it can be neither traced nor contested. Web uploads are
    attributed to the account that filled the form, and get no note. Only
    the account id is published: it identifies the publisher for the hub's
    staff without putting an email address on a public page. The hub is
    named by SITE_NAME, and without one it is "the hub". An anonymous
    record gets none: the account id would undo the anonymity.
    """
    publisher_id = getattr(dataset.ds_meta_data, "api_publisher_user_id", None)
    if not isinstance(publisher_id, int) or _anonymous(dataset):
        return None
    site = (
        str(current_app.config.get("SITE_NAME") or "").strip()
        if has_app_context()
        else ""
    )
    if not site:
        return (
            f"Published through the hub's API by account {publisher_id}. "
            "The author credit on this record was supplied by that client "
            "and is not verified by the hub."
        )
    return (
        f"Published through the {site} API by {site} account {publisher_id}. "
        "The author credit on this record was supplied by that client and "
        f"is not verified by {site}."
    )


def deposit_for(dataset) -> Deposit:
    """What a publication provider deposits for ``dataset`` (PB-6).

    The DataCite record above, field by field: the public authors, or a
    single "Anonymous" when there are none to name; the tags, normalized;
    the license of the hub; the article the dataset supplements, when its
    identifier can be read. A dataset is a dataset, whatever the article
    is: the publication type describes the article, not the record.
    """
    meta = dataset.ds_meta_data
    anonymous = _anonymous(dataset)
    creators = (
        ()
        if anonymous
        else tuple(
            Creator(a.name, a.affiliation or "", a.orcid or "")
            for a in public_authors(dataset)
        )
    )
    article = article_identifier(meta)
    return Deposit(
        title=meta.title,
        # Shown, rendered and cleaned: a provider's record takes HTML (D21).
        description=str(descriptions.html_of(meta)),
        creators=creators or (Creator("Anonymous"),),
        keywords=tuple(normalized_keywords(meta.tags)),
        license=dataset_license().spdx,
        resource_type="dataset",
        related=(
            (RelatedIdentifier(article[0], "IsSupplementTo", article[1]),)
            if article
            else ()
        ),
        version=_version(dataset),
        anonymous=anonymous,
        notes=None if anonymous else provenance_note(dataset),
        dataset_id=getattr(dataset, "id", None),
    )
