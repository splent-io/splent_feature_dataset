"""Signals for splent_feature_dataset.

Sent once per new visitor (the cookie decides), so whoever counts them
(the statistics feature, say) needs no import of this feature and this
feature needs none of it.

dataset listens to auth's ``user-deleting``: what the account keeps here goes
or lets go of it, in the same transaction as the account (see
forget_the_account below).
"""

import logging

from splent_framework.signals.signal_utils import connect_signal, define_signal

logger = logging.getLogger(__name__)

dataset_viewed = define_signal("dataset-viewed", "splent_feature_dataset")
dataset_downloaded = define_signal("dataset-downloaded", "splent_feature_dataset")

# The life of a dataset, for whoever mirrors it (search, statistics):
# published once it has a DOI, updated when its metadata changes, deleted
# with dataset_id/user_id (the row is gone by then).
dataset_published = define_signal("dataset-published", "splent_feature_dataset")
dataset_updated = define_signal("dataset-updated", "splent_feature_dataset")
dataset_deleted = define_signal("dataset-deleted", "splent_feature_dataset")
# A published dataset taken down (DL-2): its DOI answers with a tombstone,
# and whoever mirrors it (the search index) lets go of it.
dataset_withdrawn = define_signal("dataset-withdrawn", "splent_feature_dataset")
dataset_hidden_changed = define_signal(
    "dataset-hidden-changed", "splent_feature_dataset"
)
# Review (PB-8, policy.py), for the reviewer (curation): a dataset the
# hub's policy sent to review instead of publishing it, and one its owner
# took back to a draft before a reviewer decided.
dataset_submitted = define_signal("dataset-submitted", "splent_feature_dataset")
dataset_submission_cancelled = define_signal(
    "dataset-submission-cancelled", "splent_feature_dataset"
)
# The people a dataset credits changed (DL-6, credits.py), once the change
# is committed: ``added`` and ``removed``, each author as {name, orcid,
# user_id}, user_id being the account the credit is linked to, or None. For
# whoever keeps a list of the credits of an account (academic_profile's
# "My credits"). Nothing is sent for what version 2.12 published.
dataset_credits_changed = define_signal(
    "dataset-credits-changed", "splent_feature_dataset"
)


@connect_signal("dataset-published", "splent_feature_dataset")
def tell_the_credited(sender, dataset, **kwargs):
    """A dataset published tells the accounts it credits, but its owner's,
    that it names them, and where to claim if it should not (D18)."""
    from splent_io.splent_feature_dataset.credits import notify_credited

    if not dataset.is_anonymous():
        notify_credited(dataset)


# ── The search ───────────────────────────────────────────────────────────────
#
# A version published, edited or withdrawn can change which version its
# lineage shows, so the lineage goes to the search again (search_sources.py);
# a vote changes the counts its document carries. Through the search
# feature's service, asked for by name: a hub without it loses nothing.


@connect_signal("dataset-published", "splent_feature_dataset")
def search_follows_a_publication(sender, dataset, **kwargs):
    from splent_io.splent_feature_dataset.search_sources import index_lineage

    index_lineage(dataset)


@connect_signal("dataset-updated", "splent_feature_dataset")
def search_follows_an_edit(sender, dataset, **kwargs):
    from splent_io.splent_feature_dataset.search_sources import index_lineage

    index_lineage(dataset)


@connect_signal("dataset-withdrawn", "splent_feature_dataset")
def search_follows_a_withdrawal(sender, dataset, **kwargs):
    from splent_io.splent_feature_dataset.search_sources import index_lineage

    index_lineage(dataset)


@connect_signal("dataset-hidden-changed", "splent_feature_dataset")
def search_follows_hiding(sender, dataset, **kwargs):
    from splent_io.splent_feature_dataset.search_sources import index_lineage

    index_lineage(dataset)


@connect_signal("dataset-rated", "splent_feature_dataset")
def search_follows_a_vote(sender, dataset, **kwargs):
    # rating announces a vote once per version of the lineage, which has
    # one document: it goes once, for its first version.
    if dataset.version_root().id != dataset.id:
        return
    from splent_io.splent_feature_dataset.search_sources import index_lineage

    index_lineage(dataset)


@connect_signal("dataset-deleted", "splent_feature_dataset")
def search_forgets_a_deletion(sender, dataset_id, **kwargs):
    from splent_io.splent_feature_dataset.search_sources import KEY, _search

    search = _search()
    if search is not None and hasattr(search, "remove_matching"):
        try:
            search.remove_matching(KEY, "dataset_id", dataset_id)
        except Exception as error:  # noqa: BLE001 - the deletion stands
            logger.warning("Search not updated for dataset %s: %s", dataset_id, error)


# ── The ZIP of every dataset ────────────────────────────────────────────────
#
# What anyone may read grew or shrank, so the ZIP of every public dataset
# follows (dump.py): a publication appends, a withdrawal rebuilds. A
# deletion only ever takes a draft, which the ZIP never held.


@connect_signal("dataset-published", "splent_feature_dataset")
def dump_follows_a_publication(sender, dataset, **kwargs):
    from splent_io.splent_feature_dataset.dump import ask_for_an_update

    ask_for_an_update()


@connect_signal("dataset-withdrawn", "splent_feature_dataset")
def dump_follows_a_withdrawal(sender, dataset, **kwargs):
    from splent_io.splent_feature_dataset.dump import ask_for_an_update

    ask_for_an_update()


@connect_signal("dataset-hidden-changed", "splent_feature_dataset")
def dump_follows_hiding(sender, dataset, **kwargs):
    from splent_io.splent_feature_dataset.dump import ask_for_an_update

    ask_for_an_update()


# ── An account that goes ─────────────────────────────────────────────────────
#
# Every dataset row points at its owner, the records of visits and downloads
# at an account too, and dataset did not listen to
# user-deleting, so the database refused to delete any account that had ever
# opened a dataset page while signed in, and the accounts screen answered
# with AccountInUseError.


@connect_signal("user-deleting", "splent_feature_dataset")
def forget_the_account(sender, user, session, **kwargs):
    """Let go of an account as it is deleted, through the session auth hands
    to user-deleting, in the same transaction as the account.

    - Its published datasets stay where they are. A DOI is permanent, so the
      database refuses to delete an account that still owns one, the whole
      deletion is rolled back, and the accounts screen says which table holds
      it: deactivating is the way out.
    - Its drafts go, with their metadata, authors and files; the folders go
      to the trash once the deletion is committed, so a refused deletion
      keeps them.
    - Its visits and downloads stay counted, as a visitor's without account.
    - It is no longer named as the API publisher of a dataset.
    - The credits linked to it stay, as the credits of a co-author without
      an account (DL-6), and so do the declarations it made.

    The transfer offers it made or received are dataset_transfer's, which
    lets go of them itself (DL-17).
    """
    from splent_io.splent_feature_dataset.models import (
        DataSet,
        DSDownloadRecord,
        DSMetaData,
        DSViewRecord,
    )
    from splent_io.splent_feature_dataset.credits import forget_account
    from splent_io.splent_feature_dataset.stacked import optional, storage

    drafts = [
        dataset
        for dataset in session.query(DataSet).filter_by(user_id=user.id).all()
        if not dataset.is_synchronized()
    ]
    if drafts:
        draft_ids = [draft.id for draft in drafts]
        # The records of a draft's files, kept by hubfile, go before the files.
        hubfile_service = optional("HubfileService")
        if hubfile_service is not None:
            hubfile_service.delete_records_of(
                [hubfile.id for draft in drafts for hubfile in draft.files()]
            )
        for model in (DSViewRecord, DSDownloadRecord):
            for record in session.query(model).filter(model.dataset_id.in_(draft_ids)):
                session.delete(record)
        files = storage()
        for draft in drafts:
            if files is not None:
                files.discard_dataset(draft, session)
            meta = draft.ds_meta_data
            session.delete(draft)
            if meta is not None:
                session.delete(meta)

    for model in (DSViewRecord, DSDownloadRecord):
        for record in session.query(model).filter_by(user_id=user.id):
            record.user_id = None

    for meta in session.query(DSMetaData).filter_by(api_publisher_user_id=user.id):
        meta.api_publisher_user_id = None

    forget_account(session, user.id)
