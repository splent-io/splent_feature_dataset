"""Every public dataset in one ZIP, kept up to date by adding, not rebuilding
(DL-16).

uvlhub's "Download all" zipped the whole hub in the request that asked,
every time, so each download took longer as the hub grew. Building the ZIP
ahead and rebuilding it on every publication only moves that cost.

The files of a published version never change: an edit of its metadata
leaves them alone, a new version is another dataset with files of its own,
and only drafts are deleted. What anyone may read only grows, except when
a version is withdrawn, which is rare. So the ZIP grows by adding: a
publication appends that version's files (the ZIP format takes new entries
without rewriting the ones before), and only a withdrawal rebuilds it.

- The ZIP holds each public version's original files, under
  ``dataset_<id>/<folder>/...`` as its own archive lays them out. The
  derived formats (Glencoe, CNF, SPLOT...) are made later by tasks that may
  lag; a dataset's own download offers them.
- Next to it, what it holds: the version ids, how many files, when.
- ``update_dump`` converges: it compares the ids it holds with the public
  versions there are, appends the missing ones, and rebuilds only if one it
  holds is no longer public. It works on a copy (bytes, no compression) and
  puts it in place whole, so a download in progress never reads a half
  written file. Every publication and withdrawal asks for it, the asks
  while one waits are one, and a periodic run (``splent feature:dataset
  dump``) catches any missed.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import zipfile
from datetime import datetime, timezone

from splent_framework.storage import feature_storage
from splent_framework.tasks import enqueue, report_progress, task

logger = logging.getLogger(__name__)

FOLDER = "dump"
ZIP = "all_datasets.zip"
ABOUT = "all_datasets.json"
KEY = "hub-dump"


def _storage():
    return feature_storage(__name__)


def _read_about(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            about = json.load(handle)
    except (OSError, ValueError):
        return {}
    return about if isinstance(about, dict) else {}


def info() -> dict | None:
    """{url, size, updated_at, datasets, files} of the ZIP there is, or None."""
    files = _storage()
    try:
        zip_path = files.path(FOLDER, ZIP, public=True)
        about = _read_about(files.path(FOLDER, ABOUT, public=True))
    except RuntimeError:
        return None
    if not os.path.isfile(zip_path) or not about:
        return None
    try:
        updated = datetime.fromisoformat(about.get("updated_at", ""))
    except (TypeError, ValueError):
        updated = None
    return {
        "url": files.url(FOLDER, ZIP),
        "size": os.path.getsize(zip_path),
        "updated_at": updated,
        "datasets": len(about.get("ids", [])),
        "files": about.get("files", 0),
    }


def _public_versions() -> list:
    from splent_io.splent_feature_dataset.access import DatasetAccessPolicy
    from splent_io.splent_feature_dataset.models import DataSet

    return (
        DataSet.query.filter(DatasetAccessPolicy.public_clause())
        .order_by(DataSet.id)
        .all()
    )


def _originals(store) -> list[str] | None:
    """The archive folders of the files as uploaded (uvl, files...), none of
    the derived formats; every folder with a hubfile older than that."""
    folders = getattr(store, "original_formats", None)
    return folders() if folders else None


def _append(archive, dataset, store) -> int:
    return store.write_archive(
        archive, dataset, _originals(store), prefix=f"dataset_{dataset.id}/"
    )


@task(timeout=3600)
def update_dump():
    """Bring the ZIP of every public dataset in step with what is public:
    append what is missing, rebuild only when something it holds is not
    public any more."""
    from splent_io.splent_feature_dataset import downloads

    store = downloads.storage()
    if store is None:
        return
    files = _storage()
    target = files.ensure(FOLDER, public=True)
    zip_path = os.path.join(target, ZIP)
    about = _read_about(os.path.join(target, ABOUT))
    held = set(about.get("ids", [])) if os.path.isfile(zip_path) else set()

    with files.lock("dump"):
        public = _public_versions()
        public_ids = {dataset.id for dataset in public}
        # A ZIP that does not say what it holds (none yet, or one of before)
        # is built whole; otherwise only a version no longer public does.
        rebuild = (
            not os.path.isfile(zip_path)
            or "ids" not in about
            or bool(held - public_ids)
        )
        missing = [d for d in public if rebuild or d.id not in held]
        if not missing and not rebuild:
            return
        with files.temp("dump-") as scratch:
            work = os.path.join(scratch, ZIP)
            if not rebuild:
                # A copy, bytes as they are: the one served stays whole.
                shutil.copyfile(zip_path, work)
            count = 0 if rebuild else about.get("files", 0)
            with zipfile.ZipFile(
                work, "w" if rebuild else "a", zipfile.ZIP_DEFLATED
            ) as archive:
                for done, dataset in enumerate(missing, start=1):
                    count += _append(archive, dataset, store)
                    report_progress(done, len(missing), f"dataset {dataset.id}")
            about_path = os.path.join(scratch, ABOUT)
            with open(about_path, "w", encoding="utf-8") as handle:
                json.dump(
                    {
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                        "ids": sorted(public_ids if rebuild else held | public_ids),
                        "files": count,
                    },
                    handle,
                )
            # The ZIP first, then what it holds: a reader that sees the new
            # date finds the new file.
            os.replace(work, zip_path)
            os.replace(about_path, os.path.join(target, ABOUT))
    logger.info(
        "[DUMP] %s %s version(s) into the hub's ZIP",
        "rebuilt with" if rebuild else "appended",
        len(missing),
    )


def ask_for_an_update() -> None:
    """Ask for the ZIP to follow a change. Asks while one waits are one; a
    failure to ask never fails the change."""
    try:
        enqueue(update_dump, {}, key=KEY)
    except Exception as error:  # noqa: BLE001 - the change itself stands
        logger.warning("The hub's ZIP was not asked to follow a change: %s", error)
