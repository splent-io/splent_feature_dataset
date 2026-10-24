"""Where a dataset's files live on disk.

The app serves them behind an access check, so they live under the product's
protected uploads directory, which production mounts as a volume, in the
layout uvlhub used: <root>/user_<owner>/dataset_<id>/<format>/<path>.

The folder belongs to the dataset: deleting a dataset removes it, a download
zips it, a transfer moves it to the new owner. So this feature owns the
layout, and the features stacked on top (hubfile, which writes the files,
featuremodel, the format writers) build on these helpers instead of building
the path themselves. hubfile hands them on from its own storage module.

The root keeps the name "hubfile" it was given when hubfile owned the
layout, so the files already stored there are found where they are.
"""

import os
import shutil
from datetime import datetime

import pytz
from sqlalchemy import event

from splent_framework.db import db
from splent_framework.utils.path_utils import protected_uploads_dir

#: The folder under the protected uploads directory that holds every dataset.
STORAGE_FOLDER = "hubfile"
#: Where the folders of deleted drafts and purged datasets go, under the
#: storage root, until an operator empties it.
TRASH_FOLDER = "trash"


def storage_root() -> str:
    return os.path.join(protected_uploads_dir(), STORAGE_FOLDER)


def dataset_dir(user_id: int, dataset_id: int) -> str:
    """One folder per format inside (uvl, glencoe, dimacs, splot)."""
    return os.path.join(storage_root(), f"user_{user_id}", f"dataset_{dataset_id}")


def trash_root() -> str:
    return os.path.join(storage_root(), TRASH_FOLDER)


# ── The trash, after the commit (DL-2) ───────────────────────────────────────
#
# A deletion removed the folder before the database commit, so a failed
# commit left a dataset without its files. A folder to discard is noted on
# the session instead, and moved to the trash once the transaction commits;
# a rollback forgets it, and the folder stays where it was.

# Folders to move to the trash once the transaction commits, per session.
_TO_TRASH = "splent_feature_dataset.storage_to_trash"


def discard_after_commit(session, folder: str) -> None:
    """Move ``folder`` to the trash once ``session`` commits."""
    session.info.setdefault(_TO_TRASH, []).append(folder)


def move_to_trash(folder: str) -> str | None:
    """Move ``folder`` into the trash, under a name that says when and what
    it was, and answer where it went (None when there was nothing)."""
    if not os.path.isdir(folder):
        return None
    stamp = datetime.now(pytz.utc).strftime("%Y%m%dT%H%M%S%f")
    owner = os.path.basename(os.path.dirname(folder))
    target = os.path.join(trash_root(), f"{stamp}_{owner}_{os.path.basename(folder)}")
    os.makedirs(trash_root(), exist_ok=True)
    shutil.move(folder, target)
    return target


def _empty_into_the_trash(session):
    for folder in session.info.pop(_TO_TRASH, ()):
        try:
            move_to_trash(folder)
        except OSError:
            # The rows are gone already; a folder left behind is only space.
            shutil.rmtree(folder, ignore_errors=True)


def _keep_the_storage(session):
    session.info.pop(_TO_TRASH, None)


# On the shared session, once however many apps are created.
for _name, _listener in (
    ("after_commit", _empty_into_the_trash),
    ("after_rollback", _keep_the_storage),
):
    if not event.contains(db.session, _name, _listener):
        event.listen(db.session, _name, _listener)
