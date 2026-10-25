"""How a dataset is cited: its BibTeX, and the line its tombstone keeps.

What the citation feature takes when it comes (CT-1..CT-4, H9). Both name
the authors every public output names (DataSet.public_authors): nobody for
an anonymous dataset.
"""

import re

from splent_io.splent_feature_dataset.fair_metadata import site_publisher
from splent_io.splent_feature_dataset.models import public_authors


def bibtex(dataset) -> str:
    """The BibTeX entry of a dataset with a DOI."""
    meta = dataset.ds_meta_data
    title = (meta.title or "").strip()
    doi = (meta.dataset_doi or "").strip()

    names = [(author.name or "").strip() for author in public_authors(dataset)]
    authors = " and ".join(name for name in names if name)

    year = dataset.created_at.year if dataset.created_at else ""

    description = ""
    if meta.description:
        text = re.sub(r"<[^>]+>", "", meta.description.strip())
        description = " ".join(text.replace("\n", " ").replace("\r", " ").split())

    entry = f"@dataset{{dataset{dataset.id},\n  title = {{{title}}},\n"
    if authors:
        entry += f"  author = {{{authors}}},\n"
    if year:
        entry += f"  year = {{{year}}},\n"
    if doi:
        entry += f"  doi = {{{doi}}},\n"
        entry += f"  url = {{https://doi.org/{doi}}},\n"
    if description:
        entry += f"  description = {{{description}}},\n"
    return entry + "}\n"


def citation(dataset, host_url=None) -> str:
    """How to cite ``dataset``: its authors (or Anonymous), year, title,
    publisher and DOI (or its landing, for an identifier of the hub's own),
    the citation a tombstone keeps."""
    meta = dataset.ds_meta_data
    names = [a.name.strip() for a in public_authors(dataset) if a.name]
    year = (dataset.published_at or dataset.created_at).year
    parts = [
        f"{'; '.join(names) or 'Anonymous'} ({year}).",
        f"{(meta.title or '').strip()}.",
        f"{site_publisher(host_url).name}.",
    ]
    if meta.dataset_doi:
        parts.append(f"https://doi.org/{meta.dataset_doi}")
    elif dataset.is_synchronized():
        parts.append(dataset.get_uvlhub_doi())
    return " ".join(parts)
