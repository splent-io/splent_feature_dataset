"""Signals for splent_feature_dataset.

Sent once per new visitor (the cookie decides), so whoever counts them
(the statistics feature, say) needs no import of this feature and this
feature needs none of it.

dataset listens to auth's ``user-deleting``: what the account keeps here goes
or lets go of it, in the same transaction as the account (see
forget_the_account below).
"""

import shutil

from sqlalchemy import event, or_

from splent_framework.db import db
from splent_framework.signals.signal_utils import connect_signal, define_signal

dataset_viewed = define_signal("dataset-viewed", "splent_feature_dataset")
dataset_downloaded = define_signal("dataset-downloaded", "splent_feature_dataset")

# The life of a dataset, for whoever mirrors it (search, statistics):
# published once it has a DOI, updated when its metadata changes, deleted
# with dataset_id/user_id (the row is gone by then).
dataset_published = define_signal("dataset-published", "splent_feature_dataset")
dataset_updated = define_signal("dataset-updated", "splent_feature_dataset")
dataset_deleted = define_signal("dataset-deleted", "splent_feature_dataset")


# ── An account that goes ─────────────────────────────────────────────────────
#
# Every dataset row points at its owner, the records of visits and downloads
# and the transfer offers at an account too, and dataset did not listen to
# user-deleting, so the database refused to delete any account that had ever
# opened a dataset page while signed in, and the accounts screen answered
# with AccountInUseError.

# Folders to remove once the deletion is committed, per database session.
_STORAGE_TO_REMOVE = "splent_feature_dataset.storage_to_remove"


@connect_signal("user-deleting", "splent_feature_dataset")
def forget_the_account(sender, user, session, **kwargs):
    """Let go of an account as it is deleted, through the session auth hands
    to user-deleting, in the same transaction as the account.

    - Its published datasets stay where they are. A DOI is permanent, so the
      database refuses to delete an account that still owns one, the whole
      deletion is rolled back, and the accounts screen says which table holds
      it: deactivating is the way out.
    - Its drafts go, with their metadata, authors and files; the folders go
      once the deletion is committed, so a refused deletion keeps them.
    - Its visits and downloads stay counted, as a visitor's without account.
    - It is no longer named as the API publisher of a dataset.
    - The transfer offers it made or received go.
    """
    from splent_io.splent_feature_dataset.models import (
        DataSet,
        DatasetTransferRequest,
        DSDownloadRecord,
        DSMetaData,
        DSViewRecord,
    )
    from splent_io.splent_feature_dataset.services import (
        _optional,
        dataset_storage_dir,
    )

    drafts = [
        dataset
        for dataset in session.query(DataSet).filter_by(user_id=user.id).all()
        if not dataset.is_synchronized()
    ]
    if drafts:
        draft_ids = [draft.id for draft in drafts]
        # The records of a draft's files, kept by hubfile, go before the files.
        hubfile_service = _optional("HubfileService")
        if hubfile_service is not None:
            hubfile_service.delete_records_of(
                [hubfile.id for draft in drafts for hubfile in draft.files()]
            )
        for model in (DSViewRecord, DSDownloadRecord):
            for record in session.query(model).filter(model.dataset_id.in_(draft_ids)):
                session.delete(record)
        folders = session.info.setdefault(_STORAGE_TO_REMOVE, [])
        for draft in drafts:
            folders.append(dataset_storage_dir(draft.user_id, draft.id))
            meta = draft.ds_meta_data
            session.delete(draft)
            if meta is not None:
                session.delete(meta)

    for model in (DSViewRecord, DSDownloadRecord):
        for record in session.query(model).filter_by(user_id=user.id):
            record.user_id = None

    for meta in session.query(DSMetaData).filter_by(api_publisher_user_id=user.id):
        meta.api_publisher_user_id = None

    offers = session.query(DatasetTransferRequest).filter(
        or_(
            DatasetTransferRequest.from_user_id == user.id,
            DatasetTransferRequest.to_user_id == user.id,
        )
    )
    for offer in offers:
        session.delete(offer)


def _remove_the_storage(session):
    for folder in session.info.pop(_STORAGE_TO_REMOVE, ()):
        shutil.rmtree(folder, ignore_errors=True)


def _keep_the_storage(session):
    session.info.pop(_STORAGE_TO_REMOVE, None)


# On the shared session, once however many apps are created.
for _name, _listener in (
    ("after_commit", _remove_the_storage),
    ("after_rollback", _keep_the_storage),
):
    if not event.contains(db.session, _name, _listener):
        event.listen(db.session, _name, _listener)
