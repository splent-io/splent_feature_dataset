"""Serialisers that expose dataset metadata under FAIR-friendly shapes.

Emitted representations:
    * schema.org Dataset JSON-LD (embedded and content-negotiated)
    * Dublin Core / DCTERMS HTML meta tags
    * Datacite JSON
    * Turtle (hand-serialised, no rdflib dependency)

Every record names the same organisation as its publisher, its provider and
its data catalog: DATASET_PUBLISHER_NAME and DATASET_CATALOG_URL, read by
site_publisher() (see config.py for their defaults).
"""

from __future__ import annotations

import os
from typing import NamedTuple
from urllib.parse import quote, urlsplit

from flask import current_app, has_request_context, request

from splent_io.splent_feature_dataset.models import public_authors

CC_BY_40 = "https://creativecommons.org/licenses/by/4.0/"
CC_BY_40_NAME = "Creative Commons Attribution 4.0 International"
UVL_SPEC = "https://universal-variability-language.github.io/"
UVL_MEDIA_TYPE = "text/plain"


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
    # The same settings get_uvlhub_doi builds a link from outside a request.
    scheme = (
        os.getenv("PREFERRED_URL_SCHEME")
        or config.get("PREFERRED_URL_SCHEME")
        or "http"
    )
    server = config.get("SERVER_NAME") or os.getenv("SERVER_NAME") or "localhost"
    return f"{scheme}://{server}"


def _organization(publisher: Publisher, kind: str = "Organization") -> dict:
    return {"@type": kind, "name": publisher.name, "url": publisher.url}


def _doi_url(doi):
    if not doi:
        return None
    return doi if doi.startswith("http") else f"https://doi.org/{doi}"


def _zenodo_url(deposition_id):
    return f"https://zenodo.org/record/{deposition_id}" if deposition_id else None


def _keywords(dataset):
    tags = dataset.ds_meta_data.tags
    if not tags:
        return []
    return [t.strip() for t in tags.split(",") if t.strip()]


def _landing_url(dataset, host_url):
    doi = dataset.ds_meta_data.dataset_doi
    if not doi:
        return host_url.rstrip("/")
    return f"{host_url.rstrip('/')}/doi/{doi}/"


def _distributions(dataset, host_url):
    base = host_url.rstrip("/")
    doi = dataset.ds_meta_data.dataset_doi or ""
    out = []
    for f in dataset.files():
        out.append(
            {
                "name": f.name,
                "url": f"{base}/doi/{doi}/files/raw/{quote(f.name, safe='')}",
                "size": int(f.size) if f.size is not None else 0,
            }
        )
    return out


def _orcid_url(raw):
    if not raw:
        return None
    return raw if raw.startswith("http") else f"https://orcid.org/{raw}"


def _authors_jsonld(dataset):
    out = []
    for a in public_authors(dataset):
        person = {"@type": "Person", "name": a.name}
        if a.affiliation:
            person["affiliation"] = {"@type": "Organization", "name": a.affiliation}
        orcid = _orcid_url(a.orcid)
        if orcid:
            person["@id"] = orcid
            person["identifier"] = {
                "@type": "PropertyValue",
                "propertyID": "ORCID",
                "value": a.orcid,
                "url": orcid,
            }
        out.append(person)
    return out


def _date(dataset):
    return dataset.created_at.strftime("%Y-%m-%d") if dataset.created_at else None


def _year(dataset):
    return dataset.created_at.year if dataset.created_at else None


def build_json_ld(dataset, host_url, publisher: Publisher | None = None):
    meta = dataset.ds_meta_data
    publisher = publisher or site_publisher(host_url)
    doi = meta.dataset_doi
    doi_url = _doi_url(doi)
    landing = _landing_url(dataset, host_url)
    zenodo = _zenodo_url(meta.deposition_id)

    identifiers = []
    if doi:
        identifiers.append(
            {
                "@type": "PropertyValue",
                "propertyID": "DOI",
                "value": doi,
                "url": doi_url,
            }
        )
    if zenodo:
        identifiers.append(
            {
                "@type": "PropertyValue",
                "propertyID": "Zenodo",
                "value": str(meta.deposition_id),
                "url": zenodo,
            }
        )

    distributions = [
        {
            "@type": "DataDownload",
            "name": d["name"],
            "encodingFormat": UVL_MEDIA_TYPE,
            "contentUrl": d["url"],
            "contentSize": str(d["size"]),
        }
        for d in _distributions(dataset, host_url)
    ]

    same_as = [u for u in (doi_url, zenodo) if u]

    doc = {
        "@context": {
            "@vocab": "https://schema.org/",
            "schema": "https://schema.org/",
            "dcterms": "http://purl.org/dc/terms/",
            "foaf": "http://xmlns.com/foaf/0.1/",
        },
        "@type": "Dataset",
        "@id": doi_url or landing,
        "url": landing,
        "identifier": identifiers,
        "name": meta.title,
        "description": meta.description,
        "creator": _authors_jsonld(dataset),
        "publisher": _organization(publisher),
        "provider": _organization(publisher),
        "datePublished": _date(dataset),
        "dateCreated": _date(dataset),
        "dateModified": _date(dataset),
        "inLanguage": "en",
        "keywords": _keywords(dataset),
        "license": CC_BY_40,
        "isAccessibleForFree": True,
        "conditionsOfAccess": "Open Access",
        "accessMode": "textual",
        "accessModeSufficient": ["textual"],
        "version": "1.0",
        "encodingFormat": UVL_MEDIA_TYPE,
        "sameAs": same_as,
        "includedInDataCatalog": _organization(publisher, "DataCatalog"),
        "distribution": distributions,
        "conformsTo": UVL_SPEC,
        "dcterms:conformsTo": {"@id": UVL_SPEC},
        "dcterms:license": {"@id": CC_BY_40},
        "dcterms:type": "http://purl.org/dc/dcmitype/Dataset",
    }
    if meta.publication_doi:
        doc["citation"] = _doi_url(meta.publication_doi)
        doc["isBasedOn"] = _doi_url(meta.publication_doi)
    return {k: v for k, v in doc.items() if v not in (None, [], "")}


def build_dublin_core_tags(dataset, publisher: Publisher | None = None):
    """Returns (name, content) pairs to be emitted as <meta> tags."""
    meta = dataset.ds_meta_data
    publisher = publisher or site_publisher()
    doi = meta.dataset_doi
    doi_url = _doi_url(doi)
    date = _date(dataset)
    pairs = []
    base = [
        ("DC.title", meta.title),
        ("DCTERMS.title", meta.title),
        ("DC.description", meta.description),
        ("DCTERMS.description", meta.description),
        ("DC.publisher", publisher.name),
        ("DCTERMS.publisher", publisher.name),
        ("DC.type", "Dataset"),
        ("DCTERMS.type", "http://purl.org/dc/dcmitype/Dataset"),
        ("DC.format", UVL_MEDIA_TYPE),
        ("DCTERMS.format", UVL_MEDIA_TYPE),
        ("DC.language", "en"),
        ("DCTERMS.language", "en"),
        ("DC.rights", CC_BY_40_NAME),
        ("DCTERMS.rights", CC_BY_40_NAME),
        ("DCTERMS.license", CC_BY_40),
        ("DCTERMS.accessRights", "Open Access"),
        ("DC.date", date),
        ("DCTERMS.issued", date),
        ("DCTERMS.created", date),
        ("DCTERMS.modified", date),
    ]
    if doi:
        base.append(("DC.identifier", f"doi:{doi}"))
        base.append(("DCTERMS.identifier", f"doi:{doi}"))
        base.append(("DC.identifier.URI", doi_url))
    if meta.deposition_id:
        base.append(("DC.source", _zenodo_url(meta.deposition_id)))
        base.append(("DCTERMS.source", _zenodo_url(meta.deposition_id)))
    if meta.publication_doi:
        base.append(("DCTERMS.isReferencedBy", _doi_url(meta.publication_doi)))
    base.append(("DCTERMS.conformsTo", UVL_SPEC))
    for name, content in base:
        if content:
            pairs.append((name, content))
    for author in public_authors(dataset):
        pairs.append(("DC.creator", author.name))
        pairs.append(("DCTERMS.creator", author.name))
        orcid = _orcid_url(author.orcid)
        if orcid:
            pairs.append(("DCTERMS.creator.ORCID", orcid))
    for kw in _keywords(dataset):
        pairs.append(("DC.subject", kw))
        pairs.append(("DCTERMS.subject", kw))
    if doi:
        pairs.append(("citation_doi", doi))
    pairs.append(("citation_title", meta.title))
    if date:
        pairs.append(("citation_publication_date", date.replace("-", "/")))
    for author in public_authors(dataset):
        pairs.append(("citation_author", author.name))
    pairs.append(("citation_publisher", publisher.name))
    pairs.append(("citation_language", "en"))
    return pairs


def build_datacite_json(dataset, publisher: Publisher | None = None):
    meta = dataset.ds_meta_data
    publisher = publisher or site_publisher()
    creators = []
    for a in public_authors(dataset):
        c = {"name": a.name, "nameType": "Personal"}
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
    if not creators and meta.dataset_anonymous:
        # DataCite asks for a creator, and an anonymous record names nobody:
        # the same "Anonymous" the deposit at the publisher carries.
        creators = [{"name": "Anonymous"}]
    attrs = {
        "doi": meta.dataset_doi,
        "url": _doi_url(meta.dataset_doi),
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
                "description": meta.description,
                "descriptionType": "Abstract",
                "lang": "en",
            }
        ],
        "subjects": [{"subject": k, "lang": "en"} for k in _keywords(dataset)],
        "rightsList": [
            {
                "rights": CC_BY_40_NAME,
                "rightsUri": CC_BY_40,
                "rightsIdentifier": "cc-by-4.0",
                "rightsIdentifierScheme": "SPDX",
                "schemeUri": "https://spdx.org/licenses/",
            }
        ],
        "language": "en",
        "formats": [UVL_MEDIA_TYPE],
        "version": "1.0",
        "dates": [{"date": _date(dataset), "dateType": "Issued"}]
        if _date(dataset)
        else [],
    }
    relations = []
    if meta.deposition_id:
        relations.append(
            {
                "relatedIdentifier": str(meta.deposition_id),
                "relatedIdentifierType": "URL",
                "relationType": "IsIdenticalTo",
            }
        )
    if meta.publication_doi:
        relations.append(
            {
                "relatedIdentifier": meta.publication_doi,
                "relatedIdentifierType": "DOI",
                "relationType": "IsSupplementTo",
            }
        )
    if relations:
        attrs["relatedIdentifiers"] = relations
    return {"data": {"type": "dois", "id": meta.dataset_doi or "", "attributes": attrs}}


def build_turtle(dataset, host_url, publisher: Publisher | None = None):
    """Minimal Turtle serialisation. No rdflib required."""
    meta = dataset.ds_meta_data
    publisher = publisher or site_publisher(host_url)
    doi_url = _doi_url(meta.dataset_doi)
    landing = _landing_url(dataset, host_url)
    subject_iri = doi_url or landing
    zenodo = _zenodo_url(meta.deposition_id)
    date = _date(dataset)

    def esc(s):
        return (
            str(s)
            .replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "")
        )

    lines = [
        "@prefix schema: <https://schema.org/> .",
        "@prefix dcterms: <http://purl.org/dc/terms/> .",
        "@prefix dcat: <http://www.w3.org/ns/dcat#> .",
        "@prefix foaf: <http://xmlns.com/foaf/0.1/> .",
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .",
        "",
        f"<{subject_iri}> a schema:Dataset , dcat:Dataset ;",
        f'    schema:name "{esc(meta.title)}" ;',
        f'    dcterms:title "{esc(meta.title)}" ;',
        f'    schema:description "{esc(meta.description)}" ;',
        f'    dcterms:description "{esc(meta.description)}" ;',
        f"    schema:url <{landing}> ;",
        "    schema:publisher [ a schema:Organization ; "
        f'schema:name "{esc(publisher.name)}" ; schema:url <{publisher.url}> ] ;',
        f'    dcterms:publisher "{esc(publisher.name)}" ;',
        f"    schema:license <{CC_BY_40}> ;",
        f"    dcterms:license <{CC_BY_40}> ;",
        f'    dcterms:rights "{CC_BY_40_NAME}" ;',
        '    dcterms:accessRights "Open Access" ;',
        "    schema:isAccessibleForFree true ;",
        '    schema:conditionsOfAccess "Open Access" ;',
        '    schema:inLanguage "en" ;',
        '    dcterms:language "en" ;',
        f'    schema:encodingFormat "{UVL_MEDIA_TYPE}" ;',
        f'    dcterms:format "{UVL_MEDIA_TYPE}" ;',
        "    dcterms:type <http://purl.org/dc/dcmitype/Dataset> ;",
        f"    schema:conformsTo <{UVL_SPEC}> ;",
        f"    dcterms:conformsTo <{UVL_SPEC}> ;",
        '    schema:version "1.0" ;',
        f'    dcterms:identifier "{esc(meta.dataset_doi or "")}" ;',
    ]
    if date:
        lines.append(f'    schema:datePublished "{date}"^^xsd:date ;')
        lines.append(f'    dcterms:issued "{date}"^^xsd:date ;')
        lines.append(f'    schema:dateCreated "{date}"^^xsd:date ;')
        lines.append(f'    dcterms:created "{date}"^^xsd:date ;')
        lines.append(f'    dcterms:modified "{date}"^^xsd:date ;')
    for kw in _keywords(dataset):
        lines.append(f'    schema:keywords "{esc(kw)}" ;')
        lines.append(f'    dcterms:subject "{esc(kw)}" ;')
    for a in public_authors(dataset):
        orcid = _orcid_url(a.orcid)
        if orcid:
            lines.append(f"    schema:creator <{orcid}> ;")
            lines.append(f"    dcterms:creator <{orcid}> ;")
        else:
            lines.append(
                f'    schema:creator [ a schema:Person ; schema:name "{esc(a.name)}" ] ;'
            )
            lines.append(f'    dcterms:creator "{esc(a.name)}" ;')
    if zenodo:
        lines.append(f"    schema:sameAs <{zenodo}> ;")
        lines.append(f"    dcterms:isVersionOf <{zenodo}> ;")
    if meta.publication_doi:
        pub_url = _doi_url(meta.publication_doi)
        lines.append(f"    schema:citation <{pub_url}> ;")
        lines.append(f"    dcterms:isReferencedBy <{pub_url}> ;")
    lines.append(
        "    schema:includedInDataCatalog [ a schema:DataCatalog ; "
        f'schema:name "{esc(publisher.name)}" ; schema:url <{publisher.url}> ] ;'
    )

    dists = _distributions(dataset, host_url)
    if dists:
        dist_iris = " , ".join(f"<{d['url']}>" for d in dists)
        lines.append(f"    schema:distribution {dist_iris} ;")
        lines.append(f"    dcat:distribution {dist_iris} .")
        for d in dists:
            lines.append("")
            lines.append(f"<{d['url']}> a schema:DataDownload , dcat:Distribution ;")
            lines.append(f'    schema:encodingFormat "{UVL_MEDIA_TYPE}" ;')
            lines.append(f'    dcat:mediaType "{UVL_MEDIA_TYPE}" ;')
            lines.append(f'    schema:contentSize "{d["size"]}"^^xsd:integer ;')
            lines.append(f'    dcat:byteSize "{d["size"]}"^^xsd:integer ;')
            lines.append(f"    schema:contentUrl <{d['url']}> ;")
            lines.append(f"    dcat:downloadURL <{d['url']}> ;")
            lines.append(f'    schema:name "{esc(d["name"])}" .')
    else:
        lines[-1] = lines[-1].rstrip(" ;") + " ."
    return "\n".join(lines) + "\n"


def build_link_header(dataset, host_url):
    """RFC 9264 signposting Link header value."""
    meta = dataset.ds_meta_data
    doi_url = _doi_url(meta.dataset_doi)
    landing = _landing_url(dataset, host_url)
    parts = []
    if doi_url:
        parts.append(f'<{doi_url}>; rel="cite-as"')
    parts.append(f'<{landing}>; rel="describedby"; type="application/ld+json"')
    parts.append(f'<{landing}>; rel="describedby"; type="text/turtle"')
    parts.append(
        f'<{landing}>; rel="describedby"; type="application/vnd.datacite.datacite+json"'
    )
    parts.append(f'<{CC_BY_40}>; rel="license"')
    parts.append('<https://schema.org/Dataset>; rel="type"')
    parts.append('<http://purl.org/dc/dcmitype/Dataset>; rel="type"')
    for author in public_authors(dataset):
        orcid = _orcid_url(author.orcid)
        if orcid:
            parts.append(f'<{orcid}>; rel="author"')
    if meta.publication_doi:
        pub_url = _doi_url(meta.publication_doi)
        parts.append(f'<{pub_url}>; rel="cite-as"')
    return ", ".join(parts)
