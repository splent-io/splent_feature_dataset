"""The downloads of a dataset: the formats its menus name, and its ZIPs.

The formats are the folders of a dataset's archive, hubfile's: those of the
file types the hub takes and what is derived from them (StorageService
.archive_formats). Their names are the features' that register them, here
(register_format_label): uvl names "uvl" UVL and its derived formats
Glencoe, DIMACS and SPLOT. A format nobody names is called by its folder.
Each may say in a line what it is and what it is for
(register_format_description), which the menus write under its name.
A format the dataset does not have yet is offered disabled (ready_formats).

The archives themselves are hubfile's StorageService's, built from the
rows of the dataset's files (write_archive): a dataset's ZIP a visitor
downloads (zip_of) and the ZIP of every dataset anyone may read
(zip_all). Without hubfile a dataset has no files, and no format.
"""

import json
import logging
import os
import shutil
import zipfile
from typing import List, Optional

from splent_framework.cache import feature_cache

from splent_io.splent_feature_dataset.stacked import storage

logger = logging.getLogger(__name__)

#: How long the formats a dataset has now are kept, in seconds.
READY_FORMATS_TTL = 600

_cache = feature_cache(__name__)
_labels: dict[str, str] = {}
_descriptions: dict[str, str] = {}


def register_format_label(name: str, label: str) -> None:
    """Call the format ``name`` (a folder of the archive) ``label`` in the
    download menus."""
    _labels[name] = label


def format_label(name: str) -> str:
    return _labels.get(name) or name.replace("_", " ").capitalize()


def register_format_description(name: str, text: str) -> None:
    """Say in a line what the format ``name`` is ("Converted from the UVL,
    for SPLOT and FeatureIDE"), under its name in the download menus."""
    _descriptions[name] = text


def format_description(name: str) -> str:
    """What register_format_description says of ``name``, or ""."""
    return _descriptions.get(name, "")


def available_formats() -> List[str]:
    """The folders of a dataset's archive, in their order: none without
    hubfile."""
    files = storage()
    return [] if files is None else files.archive_formats()


def download_formats() -> list[tuple[str, str]]:
    """The formats a dataset may be downloaded in, with their names, in the
    order of the archive's folders."""
    return [(name, format_label(name)) for name in available_formats()]


def ready_formats(dataset) -> set[str]:
    """The formats ``dataset`` has now, kept for a few minutes: the menus of a
    page ask for several datasets, and making a format is a matter of minutes
    anyway. Every one when the hub cannot tell."""
    files = storage()
    if files is None:
        return set(available_formats())
    key = f"formats:{dataset.id}"
    cached = _cache.get(key)
    if cached is not None:
        return set(json.loads(cached))
    ready = files.formats_of(dataset)
    _cache.set(key, json.dumps(sorted(ready)).encode(), READY_FORMATS_TTL)
    return ready


def resolve_formats(formats: Optional[List[str]]) -> List[str]:
    """The formats a request asks for, every one for None; ValueError for
    one the archive does not have, or none at all."""
    available = available_formats()
    if formats is None:
        return available
    asked = [fmt.strip().lower() for fmt in formats if fmt and fmt.strip()]
    invalid = sorted(set(asked) - set(available))
    if invalid:
        raise ValueError(f"Invalid format(s): {', '.join(invalid)}")
    selected = [fmt for fmt in available if fmt in asked]
    if not selected:
        raise ValueError("No download formats selected.")
    return selected


def zip_of(dataset, formats: Optional[List[str]] = None) -> Optional[str]:
    """The ZIP of ``dataset`` a visitor downloads, with the ``formats`` asked
    for (every one when None), or None when it would be empty. The caller
    removes its folder once it is sent."""
    selected = resolve_formats(formats)
    files = storage()
    if files is None:
        return None
    path = files.temporary_file(f"dataset_{dataset.id}.zip")
    with zipfile.ZipFile(path, "w") as archive:
        written = files.write_archive(archive, dataset, selected)
    if written == 0:
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)
        logger.warning(
            "[ZIP] No files found for selected formats in dataset %s", dataset.id
        )
        return None
    return path


def zip_all(path: str, formats: Optional[List[str]] = None) -> None:
    """Every dataset anyone may read, in the ZIP at ``path``, each one under
    dataset_<id>/ as its own archive lays it out: no drafts and nothing
    withdrawn (DatasetAccessPolicy)."""
    from splent_io.splent_feature_dataset.access import DatasetAccessPolicy
    from splent_io.splent_feature_dataset.models import DataSet

    selected = resolve_formats(formats)
    files = storage()
    with zipfile.ZipFile(path, "w") as archive:
        if files is None:
            return
        public = (
            DataSet.query.filter(DatasetAccessPolicy.public_clause())
            .order_by(DataSet.id)
            .all()
        )
        for dataset in public:
            files.write_archive(
                archive, dataset, selected, prefix=f"dataset_{dataset.id}/"
            )
