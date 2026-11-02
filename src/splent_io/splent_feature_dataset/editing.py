"""What changes a dataset that exists (DL-8): DatasetCommands.

Its metadata and its authors, from the edit form or an API edit; its files
while it is a draft (a new version is one, DL-4): added from an upload,
replaced, removed; who it names (DS-3); its deletion, while it is a draft,
and the withdrawal and purge of a published one (DL-2); and the decisions
of a review (PB-8). Creating a dataset is creation.py's, publishing it
publishing.py's, its versions and its owner lineage.py's, and the offers of
it to another account dataset_transfer's.

Each command checks before it changes anything and commits once, so a
refused change leaves the dataset as it was.
"""

import logging
import os
from datetime import datetime

import pytz
from flask import current_app
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.datastructures import MultiDict

from splent_framework.db import db

from splent_io.splent_feature_dataset import authors as author_rules
from splent_io.splent_feature_dataset import credits, descriptions
from splent_io.splent_feature_dataset.errors import (
    DatasetMetadataUpdateError,
    DatasetMetadataValidationError,
    DatasetStateError,
)
from splent_io.splent_feature_dataset.fair_metadata import deposit_for
from splent_io.splent_feature_dataset.lifecycle import DatasetLifecycle
from splent_io.splent_feature_dataset.models import (
    DataSet,
    DatasetStatus,
    DatasetVisibility,
    DSDownloadRecord,
    DSViewRecord,
    PublicationType,
    WithdrawalReason,
)
from splent_io.splent_feature_dataset.publication import (
    ProviderError,
    ProviderUnavailable,
    provider_of,
)
from splent_io.splent_feature_dataset.signals import (
    dataset_deleted,
    dataset_hidden_changed,
    dataset_submission_cancelled,
    dataset_withdrawn,
)
from splent_io.splent_feature_dataset.stacked import (
    optional,
    required,
    storage,
    upload_error,
)

logger = logging.getLogger(__name__)

# The field of the edit form (or of an API edit) that confirms an anonymous
# draft names its authors from now on (DS-3).
CONFIRM_NAMED_FIELD = "confirm_named"


def _now():
    return datetime.now(pytz.utc)


def _yes(value) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def take_out(dataset: DataSet, hubfile) -> None:
    """Take ``hubfile`` out of ``dataset``, in the caller's transaction:
    hubfile's remove, which runs the removal handlers of its type, or, with
    hubfile older than 0.8.0, its records and its row; its content goes
    once the transaction commits."""
    hubfile_service = required("HubfileService")
    remove = getattr(hubfile_service, "remove", None)
    if remove is not None:
        remove(hubfile)
        return
    hubfile_service.delete_records_of([hubfile.id])
    dataset.hubfiles.remove(hubfile)
    db.session.flush()


class DatasetCommands:
    """The changes of an existing dataset (see the module doc)."""

    def __init__(self):
        self.session = db.session

    # ── Metadata and authors ─────────────────────────────────────────────

    def update_metadata(self, dataset: DataSet, form, user=None) -> dict:
        """Save the edit form (or an API edit) on ``dataset``, by ``user``
        (its owner, by default).

        Before publication the type says who the dataset names, nothing is
        published (that is a step of its own: publishing.py), and the form
        may add the files of an upload to it. After it, the type and the
        anonymity stay as they were published (DS-4), and the new metadata
        goes to the provider that holds the record, or waits as
        sync_pending while it cannot be reached (the reconciliation sends
        it later).

        A form that sends authors replaces them, checked as every credit is
        (authors.py); one that sends none leaves them. A credit that now
        names co-authors other than before takes the depositor's
        declaration (credits.py, D18).
        """
        form = form if isinstance(form, MultiDict) else MultiDict(form or {})
        user = user or dataset.user
        lifecycle = DatasetLifecycle()
        was_published = dataset.is_synchronized()
        before = credits.snapshot(dataset.ds_meta_data)
        sync_deferred = False
        try:
            if dataset.get_status() in (
                DatasetStatus.PUBLISHING,
                DatasetStatus.WITHDRAWN,
            ):
                raise DatasetStateError(
                    "This dataset cannot be edited: it is "
                    f"{dataset.get_status().value}."
                )
            current_type = self._current_type(dataset)
            dataset_type = self._requested_type(form, default=current_type)
            if was_published and dataset_type != current_type:
                # A published dataset has a DOI that cannot be taken back,
                # and its record credits its authors, or nobody, for good.
                # Going back to draft cleared the DOI, and switching the
                # anonymity rewrote the record's creators (DS-4).
                raise DatasetMetadataValidationError(
                    "A published dataset stays published, with the authorship "
                    "it was published with: it cannot go back to draft, and "
                    "its anonymity cannot change."
                )
            if not was_published:
                self.set_visibility(
                    dataset,
                    self._visibility_of(dataset_type),
                    confirmed=_yes(form.get(CONFIRM_NAMED_FIELD)),
                )
            self._apply_metadata(dataset, form)
            self._replace_authors(dataset, form)
            self._settle_declaration(dataset, before, form, user)
            if not was_published:
                self._take_uploaded_files(dataset, form, user)
            dataset.updated_at = _now()
            if was_published:
                try:
                    self.sync_metadata(dataset)
                    lifecycle.metadata_in_sync(dataset)
                except ProviderUnavailable:
                    lifecycle.metadata_out_of_sync(dataset)
                    sync_deferred = True
                    logger.warning(
                        "The provider of dataset %s is unavailable. Its metadata "
                        "changes are saved locally, and sent later.",
                        getattr(dataset, "id", "unknown"),
                    )
            self.session.commit()
        except (
            DatasetMetadataValidationError,
            DatasetMetadataUpdateError,
            ProviderError,
        ):
            self.session.rollback()
            raise
        except Exception as exc:
            self.session.rollback()
            raise DatasetMetadataUpdateError(str(exc))
        credits.announce(dataset, before)
        author_rules.check_later(credits.snapshot(dataset.ds_meta_data))
        return {
            "metadata_synced": bool(dataset.ds_meta_data.metadata_synced),
            "sync_deferred": sync_deferred,
        }

    def _apply_metadata(self, dataset: DataSet, form) -> None:
        # Checked before anything changes, with the rules of a new dataset
        # (creation.py), so a refused field leaves the dataset as it was.
        from splent_io.splent_feature_dataset.creation import (
            clean_description,
            clean_publication_doi,
            clean_tags,
            clean_title,
            tags_from_form,
        )

        meta = dataset.ds_meta_data
        publication_doi = clean_publication_doi(form.get("publication_doi"))
        title = clean_title(form.get("title", ""))
        tags = clean_tags(tags_from_form(form))
        description = clean_description(form.get("description", ""))
        meta.title = title
        # An inherited HTML description (D21) stays as it is while the form
        # sends it back as it offered it, its HTML; once it changes it is
        # Markdown, which shows the HTML kept in it as before.
        if not self._unchanged_legacy_description(meta, description):
            meta.description = description
            meta.description_format = descriptions.MARKDOWN
        meta.publication_doi = publication_doi
        meta.tags = ",".join(tags)

        kind = form.get("publication_type")
        if not kind:
            meta.publication_type = None
            return
        try:
            meta.publication_type = PublicationType(kind)
        except ValueError:
            meta.publication_type = PublicationType.OTHER

    @staticmethod
    def _unchanged_legacy_description(meta, description: str) -> bool:
        """Whether ``description`` is the inherited HTML of ``meta`` as the
        edit form offered it."""
        text, fmt = descriptions.of(meta)
        return fmt == descriptions.HTML_LEGACY and descriptions.normalized(
            text
        ) == descriptions.normalized(description)

    def _replace_authors(self, dataset: DataSet, form) -> None:
        """The form's authors in place of the dataset's, checked. Those of
        an anonymous dataset go to its private authorship (DS-3). A form
        without authors leaves them."""
        raw = author_rules.authors_from_form(form)
        if not raw:
            return
        meta = dataset.ds_meta_data
        anonymous = bool(meta.dataset_anonymous)
        authors = author_rules.AuthorValidator().clean(
            raw, depositor=dataset.user, required=not anonymous
        )
        if anonymous:
            meta.private_authors = authors or None
            return
        # The authors taken out of the list are deleted with it (its
        # delete-orphan cascade), before the new ones take their places.
        meta.authors.clear()
        self.session.flush()
        meta.authors.extend(author_rules.author_rows(authors))

    def _settle_declaration(self, dataset, before, form, user) -> None:
        """A credit that names other people than before, and someone but
        the depositor, takes the declaration (credits.py); one that names
        nobody but the depositor needs none."""
        meta = dataset.ds_meta_data
        if credits.declared(form.get(credits.DECLARATION_FIELD)):
            credits.declare(meta, user)
            return
        if not credits.credited_changed(dataset, before):
            return
        if credits.co_authors(credits.snapshot(meta), dataset.user_id):
            if dataset.is_anonymous():
                # Nobody is published while it is anonymous: the
                # declaration is asked when it names them.
                credits.withdraw_declaration(meta)
                return
            raise DatasetMetadataValidationError(
                f"Confirm that you may credit your co-authors: {credits.DECLARATION_TEXT}"
            )
        credits.withdraw_declaration(meta)

    def name_authors(self, dataset: DataSet) -> None:
        """Make an anonymous draft name its authors, the ones its private
        authorship holds: the step the request has to confirm (DS-3)."""
        before = credits.snapshot(dataset.ds_meta_data)
        try:
            self.set_visibility(dataset, DatasetVisibility.PUBLIC, confirmed=True)
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise
        credits.announce(dataset, before)

    def set_visibility(
        self, dataset: DataSet, visibility: DatasetVisibility, confirmed=False
    ) -> bool:
        """Change who ``dataset`` names, through the lifecycle, which refuses
        it once published and asks for ``confirmed`` to name the authors of
        an anonymous one. A new version names its authors, or nobody, as the
        record it is a version of does (lineage.py)."""
        if (
            dataset.dataset_origin_id is not None
            and DatasetVisibility(visibility) is not dataset.get_visibility()
        ):
            raise DatasetStateError(
                "A new version names its authors as the version it comes from "
                "does: its anonymity cannot change."
            )
        return DatasetLifecycle().set_visibility(
            dataset, visibility, confirmed=confirmed
        )

    @staticmethod
    def _requested_type(form, default: str = "draft") -> str:
        from splent_io.splent_feature_dataset.creation import read_dataset_type

        return read_dataset_type(form.get("dataset_type"), default)

    @staticmethod
    def _current_type(dataset: DataSet) -> str:
        """The dataset_type that reflects a dataset as it is.

        The default when editing, so a request that omits dataset_type
        changes neither the publication nor who the dataset names: a
        published one stays published, or anonymous, and an anonymous draft
        stays anonymous.
        """
        if dataset.ds_meta_data.dataset_anonymous:
            return "anonymous"
        if dataset.is_synchronized():
            return "published"
        return "draft"

    @staticmethod
    def _visibility_of(dataset_type: str) -> DatasetVisibility:
        """Who a dataset of this type names. Before publication the type is
        only that: an upload or an edit never publishes (DS-4)."""
        if dataset_type == "anonymous":
            return DatasetVisibility.ANONYMOUS
        return DatasetVisibility.PUBLIC

    # ── The metadata of a published dataset, at its provider ────────────

    def sync_metadata(self, dataset: DataSet) -> None:
        """Send the metadata of a published dataset to the provider that
        holds its record (publication.py). Raises the ProviderError that
        stopped it; nothing happens to a draft."""
        if not dataset.is_synchronized():
            return
        provider = provider_of(dataset)
        if provider is None or not dataset.publisher_record_id:
            raise DatasetMetadataUpdateError(
                "This dataset is published, but no provider of this product "
                "holds its record, so its metadata cannot be sent there."
            )
        provider.update_metadata(dataset.publisher_record_id, deposit_for(dataset))

    def mark_metadata_synced(self, dataset: DataSet) -> None:
        DatasetLifecycle().metadata_in_sync(dataset)
        self.session.commit()

    # ── The files of a draft ─────────────────────────────────────────────

    @staticmethod
    def _draft_only(dataset: DataSet) -> None:
        if dataset.is_synchronized() or dataset.get_status() not in (
            DatasetStatus.DRAFT,
            DatasetStatus.FAILED,
        ):
            raise DatasetMetadataUpdateError(
                "Only the files of a draft change: a published dataset is "
                "versioned instead, in a new version."
            )

    @staticmethod
    def _file_of(dataset: DataSet, hubfile_id):
        """The file ``hubfile_id`` of ``dataset``, or the refusal."""
        try:
            target = int(hubfile_id)
        except (TypeError, ValueError):
            target = None
        hubfile = next(
            (hubfile for hubfile in dataset.files() if hubfile.id == target), None
        )
        if hubfile is None:
            raise DatasetMetadataValidationError(
                "The file does not belong to this dataset."
            )
        return hubfile

    def replace_file(self, dataset: DataSet, hubfile_id, file_storage):
        """Give a file of a draft the content of a new upload.

        The file keeps its stored name and its type, whose checks the new
        content passes (hubfile's replace_content); only its content (and
        its checksum and size) and what the domain features derive from it
        change. A published dataset is versioned instead (lineage.py).
        """
        self._draft_only(dataset)
        hubfile = self._file_of(dataset, hubfile_id)
        if not (file_storage and file_storage.filename):
            raise DatasetMetadataValidationError("A file is required.")

        # The new content is checked as the file's type asks, and goes
        # under a key of its own: the old one stays until this commits.
        hubfile_service = required("HubfileService")
        files = required("StorageService")
        with files.temporary_dir() as folder:
            path = os.path.join(folder, "replacement")
            file_storage.save(path)
            try:
                hubfile_service.replace_content(hubfile, path)
                dataset.updated_at = _now()
                self.session.commit()
            except upload_error() as exc:
                self.session.rollback()
                raise DatasetMetadataValidationError(str(exc))

        # The domain processing the creation signal triggers, again, on the
        # new content (uvl's formats, factlabel's label).
        hubfile_service.notify_changed(hubfile)
        return hubfile

    def remove_file(self, dataset: DataSet, hubfile_id) -> None:
        """Take a file out of a draft, which keeps one at least: a dataset
        without files is never published (DL-4). What its type made of it
        goes with it (hubfile's removal handlers: uvl's feature model), and
        its content goes to the trash once the removal commits."""
        self._draft_only(dataset)
        hubfile = self._file_of(dataset, hubfile_id)
        if len(dataset.files()) <= 1:
            raise DatasetMetadataValidationError(
                "A dataset keeps one file at least. Add another before removing "
                "this one, or replace it."
            )
        try:
            take_out(dataset, hubfile)
            dataset.updated_at = _now()
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise

    def add_files(self, dataset: DataSet, user, upload_id, parts) -> list:
        """Add to a draft the files of the upload ``upload_id`` that the form
        names (``parts``), checked as their types ask when they came in, in
        the caller's transaction. A file at the place of one the draft has
        is refused, unless it is the same content (it is that file): the
        draft replaces a file explicitly (replace_file)."""
        self._draft_only(dataset)
        uploads = required("UploadSessionService")
        try:
            upload, staged = uploads.manifest(user, upload_id, parts)
        except uploads.UploadError as error:
            raise DatasetMetadataValidationError(str(error))
        held = {hubfile.relative_path: hubfile for hubfile in dataset.files()}
        taken = []
        for file in staged:
            existing = held.get(file.relative_path)
            if existing is None:
                taken.append(file)
            elif (existing.content_sha256 or existing.checksum) != file.checksum:
                raise DatasetMetadataValidationError(
                    f"The dataset has a file at {file.relative_path} already. "
                    "Replace that file, or give the new one another name."
                )
        try:
            return uploads.ingest(dataset, upload, taken)
        except uploads.UploadError as error:
            raise DatasetMetadataValidationError(str(error))

    def _take_uploaded_files(self, dataset: DataSet, form, user) -> None:
        from flask import has_request_context, request

        from splent_io.splent_feature_dataset.creation import upload_parts_of

        upload_id = form.get("upload_id")
        # The JSON file of the parts travels in the request's files; a form
        # built outside one (a test, a command) names them as fields.
        parts = upload_parts_of(form, request.files if has_request_context() else None)
        if upload_id and parts:
            self.add_files(dataset, user, upload_id, parts)

    # ── Deleting a draft, withdrawing and purging a published one ───────

    def delete(self, dataset: DataSet) -> None:
        """Delete a draft, with its metadata and its files.

        Only what is_deletable allows: nothing that was ever published (it
        is withdrawn instead) and no version others were made from (DL-2).
        The files go to the trash once the deletion is committed, so a
        deletion that fails keeps them.
        """
        dataset_id = dataset.id
        user_id = dataset.user_id
        if not dataset.is_deletable():
            raise DatasetStateError(
                f"Dataset {dataset_id} cannot be deleted: it was published, it "
                "is being published, or other versions were made from it."
            )
        session = self.session
        try:
            files = storage()
            if files is not None:
                files.discard_dataset(dataset)
            # The records of its files, kept by hubfile, go before the files.
            hubfile_service = optional("HubfileService")
            if hubfile_service is not None:
                hubfile_service.delete_records_of([hf.id for hf in dataset.files()])
            for model in (DSViewRecord, DSDownloadRecord):
                session.query(model).filter(model.dataset_id == dataset_id).delete(
                    synchronize_session=False
                )
            # Feature models and hubfiles go with it (their features declare
            # those backrefs with delete cascades), and so does its metadata,
            # authors and all: left behind, it answered DOI lookups for a
            # dataset that no longer existed (DL-2).
            meta = dataset.ds_meta_data
            session.delete(dataset)
            if meta is not None:
                session.delete(meta)
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            logger.exception("Database error deleting dataset %s", dataset_id)
            raise DatasetMetadataUpdateError(f"Could not delete dataset: {exc}")
        except Exception as exc:
            session.rollback()
            logger.exception("Error deleting dataset %s", dataset_id)
            raise DatasetMetadataUpdateError(f"Could not delete dataset: {exc}")
        logger.info("Dataset %s deleted", dataset_id)
        # The search index and the statistics listen; the row is gone, so a
        # listener that fails does not undo the deletion.
        try:
            dataset_deleted.send(
                current_app._get_current_object(),
                dataset_id=dataset_id,
                user_id=user_id,
            )
        except Exception as exc:  # noqa: BLE001 - the deletion is committed
            logger.warning(
                "A listener failed after deleting dataset %s: %s", dataset_id, exc
            )

    def withdraw(
        self,
        dataset: DataSet,
        reason: str,
        code: WithdrawalReason = WithdrawalReason.OTHER,
        actor=None,
    ) -> DataSet:
        """Withdraw a published dataset (DL-2).

        Its DOI is permanent at the publisher, so it is never deleted: it
        stops being served, its DOI answers with a tombstone that keeps its
        citation and says why (``reason``, shown as written), and a 451 when
        ``code`` is a legal one (copyright, personal data). The files stay
        where they are until purge takes them, and the search index lets
        go of it (dataset-withdrawn).
        """
        if not (reason or "").strip():
            raise DatasetMetadataValidationError(
                "Say why the dataset is withdrawn: the tombstone shows it."
            )
        try:
            DatasetLifecycle().withdraw(dataset, code, note=reason, actor=actor)
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise
        logger.info(
            "[WITHDRAW] Dataset %s (DOI %s) withdrawn by %s: %s",
            dataset.id,
            dataset.ds_meta_data.dataset_doi,
            getattr(actor, "id", "an operator"),
            dataset.withdrawal_reason,
        )
        try:
            dataset_withdrawn.send(current_app._get_current_object(), dataset=dataset)
        except Exception as exc:  # noqa: BLE001 - the withdrawal is committed
            logger.warning(
                "A listener failed after withdrawing %s: %s", dataset.id, exc
            )
        return dataset

    def set_hidden(self, dataset: DataSet, hidden: bool) -> bool:
        """Keep a published dataset out of the listings, or bring it back, and
        say whether anything changed.

        Every version of its lineage, which has one place in them. Its DOI
        goes on leading to it, so the record at its publisher stays true: this
        is not a withdrawal, which takes it down and says why.
        """
        if not dataset.is_published():
            raise DatasetStateError("Only a published dataset can be hidden.")
        if dataset.is_hidden() == bool(hidden):
            return False
        moment = _now() if hidden else None
        try:
            for version in dataset.all_versions():
                version.hidden_at = moment
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise
        try:
            dataset_hidden_changed.send(
                current_app._get_current_object(), dataset=dataset
            )
        except Exception as exc:  # noqa: BLE001 - the change is committed
            logger.warning(
                "A listener failed after hiding or showing %s: %s", dataset.id, exc
            )
        return True

    def purge(self, dataset: DataSet) -> None:
        """Take a withdrawn dataset's files away, and keep its tombstone.

        Only a withdrawn dataset is purged (DL-2): its files, and the rows
        of what was derived from them (feature models, hubfiles, labels),
        go, the folder to the trash once the purge is committed, and so do
        its description and tags. The dataset, its title, its authors and
        its DOI stay, so the DOI keeps answering with the tombstone.
        """
        if not dataset.is_withdrawn():
            raise DatasetStateError(
                f"Dataset {dataset.id} is not withdrawn: only a withdrawn "
                "dataset is purged."
            )
        session = self.session
        try:
            hubfile_service = optional("HubfileService")
            if hubfile_service is not None:
                hubfile_service.delete_records_of([hf.id for hf in dataset.files()])
            # The features stacked on top hang these off the dataset as
            # backrefs with delete-orphan cascades (see DataSet).
            for backref in ("feature_models", "hubfiles"):
                collection = getattr(dataset, backref, None)
                if collection is not None:
                    collection.clear()
            dataset.feature_model_count = 0
            dataset.ds_meta_data.description = ""
            dataset.ds_meta_data.tags = ""
            dataset.updated_at = _now()
            files = storage()
            if files is not None:
                files.discard_dataset(dataset)
            session.commit()
        except Exception:
            session.rollback()
            raise
        logger.info("[PURGE] Dataset %s purged", dataset.id)

    # ── Review (PB-8) ────────────────────────────────────────────────────
    #
    # What the reviewer (curation, policy.PublicationReviewer) calls to
    # decide on a dataset the hub's policy sent to review, and what its
    # owner calls to take it back.

    def approve_submission(self, dataset: DataSet, actor=None):
        """A reviewer approved ``dataset``, submitted: it is published as it
        stands, through the provider its owner chose, in the background.

        Answers the publication's Outcome (publishing.Outcome). A
        publication that cannot start now (publication is paused, the
        provider is not set up or cannot be reached) leaves it approved,
        with why in the log, and the reconciliation starts it later
        (publication-reconcile).
        """
        from splent_io.splent_feature_dataset.policy import PublicationHeld
        from splent_io.splent_feature_dataset.publishing import (
            APPROVED,
            Outcome,
            PublishDataset,
        )

        try:
            DatasetLifecycle().approve(dataset)
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise
        logger.info(
            "[REVIEW] Dataset %s approved by %s",
            dataset.id,
            getattr(actor, "id", "an operator"),
        )
        try:
            return PublishDataset().request(
                dataset, dataset.provider, asynchronous=True
            )
        except (PublicationHeld, ProviderError, DatasetMetadataValidationError) as exc:
            self.session.rollback()
            logger.warning(
                "[REVIEW] Dataset %s is approved, and its publication waits: %s",
                dataset.id,
                exc,
            )
            return Outcome(dataset, APPROVED)

    def reject_submission(self, dataset: DataSet, actor=None) -> DataSet:
        """A reviewer rejected ``dataset``, submitted: a draft again, which
        its owner changes and sends again. Why goes to its owner from the
        reviewer, which keeps it."""
        self._back_to_draft(dataset)
        logger.info(
            "[REVIEW] Dataset %s rejected by %s",
            dataset.id,
            getattr(actor, "id", "an operator"),
        )
        return dataset

    def cancel_submission(self, dataset: DataSet) -> DataSet:
        """Its owner takes ``dataset`` back from review, to change it: a
        draft again, and the reviewer lets go of it
        (dataset-submission-cancelled)."""
        if dataset.get_status() is not DatasetStatus.SUBMITTED:
            raise DatasetStateError(
                "Only a dataset waiting for review is taken back; this one is "
                f"{dataset.get_status().value.replace('_', ' ')}."
            )
        self._back_to_draft(dataset)
        try:
            dataset_submission_cancelled.send(
                current_app._get_current_object(), dataset=dataset
            )
        except Exception as exc:  # noqa: BLE001 - the draft is committed
            logger.warning(
                "A listener failed after %s was taken back from review: %s",
                dataset.id,
                exc,
            )
        return dataset

    def _back_to_draft(self, dataset: DataSet) -> None:
        try:
            DatasetLifecycle().back_to_draft(dataset)
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise
