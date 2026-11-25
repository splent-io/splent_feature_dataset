"""Publishing a dataset (PB-1, PB-3): the one orchestrator, PublishDataset.

Every publication goes through it, whatever asks for it (the web's publish
step, API v1's, a new version, a retry) and whichever provider makes it
(publication.py):

0. ``check_ready``: a dataset with no file, or that names no author and is
   not anonymous, is refused before anything is asked of anyone.
1. ``request``: the request claims the dataset (to publishing, in an UPDATE
   that a second request cannot also win) and hands the work to a run in
   the background, the framework's task executor (TASKS_MODE). It then
   waits for the run at most DATASET_PUBLISH_WAIT seconds, or not at all
   when the caller asked so (API v1's Prefer: respond-async).
2. ``run``: the background run packages the files (PB-7), opens the record
   at the provider, keeps its id, uploads and publishes, in that order.
   The record id is committed as soon as the provider gives it: it is the
   one handle that ties the dataset to the record when what follows fails.
3. A failure before the publish step is undone at the provider
   (delete_unpublished, PB-3), and leaves the dataset failed, to be tried
   again. A failure of the publish step that does not say whether the
   provider minted leaves it failed too, with the record named and
   ``minted`` unknown: the next attempt, and the reconciliation, ask the
   provider first (fetch_record), so a record is never minted twice.
4. ``reconcile``: what an operator runs periodically, from cron or a
   scheduler (``splent feature:dataset publication-reconcile``).

Before any of it, the hub's policy is asked (policy.py, PB-8): it may hold
the publication (paused, an address to confirm), or send the dataset to
review (submitted) instead, where a reviewer approves it and the
publication then starts from approved, in the background.

How a run ended is kept on the dataset (its status and
publication_error), so whoever waits for it, in another thread or
process, reads it there.
"""

import hashlib
import logging
import os
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from zipfile import ZipFile

import pytz
from flask import current_app
from splent_framework.db import db
from splent_framework.tasks import enqueue, get_run
from sqlalchemy import and_, or_

from splent_io.splent_feature_dataset.errors import (
    DatasetMetadataValidationError,
    DatasetStateError,
)
from splent_io.splent_feature_dataset.fair_metadata import deposit_for
from splent_io.splent_feature_dataset.lifecycle import PUBLIC, DatasetLifecycle
from splent_io.splent_feature_dataset.models import (
    LEGACY_PROVIDER,
    DataSet,
    DatasetStatus,
)
from splent_io.splent_feature_dataset.policy import REVIEW, PublicationHeld, decide
from splent_io.splent_feature_dataset.publication import (
    DOI,
    DepositPackage,
    PackageEntry,
    ProviderAuthError,
    ProviderError,
    ProviderUnavailable,
    ProviderValidationError,
    PublicationUnavailable,
    choose_provider,
    get_provider,
    provider_label,
    provider_of,
)
from splent_io.splent_feature_dataset.signals import (
    dataset_published,
    dataset_submitted,
)
from splent_io.splent_feature_dataset.stacked import required

logger = logging.getLogger(__name__)

S = DatasetStatus

# The states of a publication when its caller stops waiting for it.
PUBLISHED = "published"
PUBLISHING = "publishing"
FAILED = "failed"
# Sent to review (or under review already): it waits for a reviewer.
SUBMITTED = "submitted"
# A reviewer approved it, and its publication has not started yet.
APPROVED = "approved"

#: A dataset publishing for longer than this has lost its run (the process
#: stopped): the reconciliation settles it.
STUCK_AFTER = timedelta(minutes=30)

#: The first and the longest pause between two looks at a run.
FIRST_PAUSE = 0.25
LONGEST_PAUSE = 2.0

#: DATASET_DEPOSIT_CONTENT: the deposit carries the dataset's files, or the
#: files and what is derived from them (uvl's Glencoe, DIMACS and SPLOT).
SOURCES = "sources"
SOURCES_AND_DERIVED = "sources_and_derived"


def _now():
    return datetime.now(pytz.utc)


class PublicationThrottled(DatasetMetadataValidationError):
    """An account has DATASET_PUBLISH_MAX_IN_FLIGHT publications under way
    already. API v1 answers it 429, with Retry-After."""

    retry_after = 30


@dataclass
class Outcome:
    """How a publication stands when its caller stops waiting for it."""

    dataset: DataSet | None
    state: str
    #: DataSet.publication_error, when it failed.
    error: dict | None = None

    @property
    def published(self) -> bool:
        return self.state == PUBLISHED


def failure_of(exc, minted=False) -> dict:
    """What a publication that stopped keeps of why (DataSet
    publication_error): the code, the message for a person, the status a
    route answers, the seconds to wait. ``minted`` is False when nothing
    was minted, None when the provider may have minted and could not say.

    An answer that might hide a minted record is never a 4xx: a client
    reads a 4xx as "nothing happened, send it again" (the SPL registry's
    client does), and the record would be minted twice.
    """
    if isinstance(exc, ProviderError):
        error = {
            "code": exc.code,
            "message": exc.user_message,
            "status": exc.http_status,
            "retry_after": exc.retry_after,
        }
    elif isinstance(exc, DatasetMetadataValidationError):
        error = {"code": "invalid", "message": str(exc), "status": 400}
        error["retry_after"] = None
    else:
        error = {
            "code": "error",
            "message": "The publication could not be completed.",
            "status": 500,
            "retry_after": None,
        }
    if minted is None and error["status"] < 500:
        error["status"] = 503
    return {**error, "minted": minted}


def interrupted() -> dict:
    """What a publication whose run stopped (the process did) keeps."""
    return failure_of(
        ProviderUnavailable(
            "interrupted",
            user_message=("The publication stopped before it ended. Please try again."),
        )
    )


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(64 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _files():
    return required("StorageService")


class PublishDataset:
    """The one way a dataset is published (see the module doc)."""

    @property
    def session(self):
        return db.session

    # ── Asking for a publication ─────────────────────────────────────────

    def request(
        self,
        dataset: DataSet,
        provider=None,
        wait=None,
        asynchronous=False,
        submit_when_paused=True,
    ) -> Outcome:
        """Publish ``dataset`` through ``provider`` (a name, or None for the
        one it is bound to or the default), and answer how it stands after
        at most ``wait`` seconds (DATASET_PUBLISH_WAIT when None), or at
        once when ``asynchronous``.

        Refused before anything changes: a publication the hub's policy
        holds (policy.PublicationHeld), a dataset that cannot be published
        (DatasetStateError), a provider that is not installed
        (PublicationUnavailable) or not set up (ProviderAuthError), and an
        account with too many publications under way
        (PublicationThrottled). A dataset under way already is not claimed
        again: its provider is asked whether it was minted after all. One
        the policy sends to review is submitted instead, and answers
        SUBMITTED, as one under review already does;
        ``submit_when_paused`` says whether a pause sends it there too
        (policy.decide).
        """
        status = dataset.get_status()
        if status is S.PUBLISHING:
            return self.settle(dataset)
        if status is S.SUBMITTED:
            return Outcome(dataset, SUBMITTED)
        self.check_ready(dataset)
        decision = decide(dataset, submit_when_paused=submit_when_paused)
        chosen = self.provider_for(dataset, provider)
        if decision == REVIEW:
            return self.submit(dataset, chosen)
        self._check_capacity(dataset)
        DatasetLifecycle().claim_publication(dataset, self.session, chosen.name)
        try:
            run = enqueue(publish_task(), {"dataset_id": dataset.id}, key=dataset.id)
        except Exception as exc:
            # Nothing runs it (rq without Redis, say): it is not left
            # publishing for good.
            self.stopped(dataset.id, chosen, None, exc, minted=False)
            raise ProviderUnavailable(
                f"The publication of dataset {dataset.id} could not be queued: {exc}",
                user_message=(
                    "The publication could not be started. Please try again later."
                ),
            ) from exc
        if asynchronous:
            return self.outcome(dataset.id)
        return self.wait(dataset.id, run, self._wait(wait))

    def publish(self, dataset: DataSet, provider=None) -> Outcome:
        """Publish ``dataset`` here and now, without a background run: for a
        caller that has nothing else to do (a command, a test). Refused as
        request refuses, and sent to review as it is, a pause refusing it;
        how it ended is the answer, as for a background run, read off the
        dataset (the run logged what stopped it)."""
        status = dataset.get_status()
        if status is S.PUBLISHING:
            return self.settle(dataset)
        if status is S.SUBMITTED:
            return Outcome(dataset, SUBMITTED)
        self.check_ready(dataset)
        decision = decide(dataset, submit_when_paused=False)
        chosen = self.provider_for(dataset, provider)
        if decision == REVIEW:
            return self.submit(dataset, chosen)
        DatasetLifecycle().claim_publication(dataset, self.session, chosen.name)
        try:
            self.run(dataset.id)
        except Exception:  # noqa: BLE001 - kept on the dataset by stopped()
            pass
        return self.outcome(dataset.id)

    @staticmethod
    def check_ready(dataset: DataSet) -> None:
        """Refuse, before the hub's policy or a provider is asked, a dataset
        a record cannot be made of: one with no file (a record is permanent,
        and an empty one cannot be filled in, DL-4), or one that names no
        author and is not anonymous, which went out as "Anonymous" when
        nobody chose that (A11-08)."""
        if not dataset.files():
            raise DatasetMetadataValidationError(
                "This dataset has no files: there is nothing to publish."
            )
        if not dataset.is_anonymous() and not dataset.ds_meta_data.authors:
            raise DatasetMetadataValidationError(
                "Add an author before publishing: a dataset that is not "
                "anonymous names one at least."
            )

    def submit(self, dataset: DataSet, provider) -> Outcome:
        """Send ``dataset`` to review, to be published through ``provider``
        once a reviewer approves it, and tell the reviewer
        (dataset-submitted). Nothing reaches the provider until then."""
        DatasetLifecycle().submit(dataset)
        # The provider the request chose, which the approval publishes
        # through: it holds no record yet, so it binds nothing.
        dataset.provider = provider.name
        self.session.commit()
        logger.info(
            "[PUBLISH] Dataset %s sent for review (%s)", dataset.id, provider.name
        )
        try:
            dataset_submitted.send(current_app._get_current_object(), dataset=dataset)
        except Exception as exc:  # noqa: BLE001 - the submission is committed
            logger.warning("A listener failed after submitting %s: %s", dataset.id, exc)
        return Outcome(dataset, SUBMITTED)

    def provider_for(self, dataset: DataSet, requested=None):
        """The provider a publication of ``dataset`` goes through.

        One the dataset is bound to: the one that holds its record, or, for
        a new version, the one that holds the version it comes from (a
        lineage stays with one provider). Otherwise the one ``requested``,
        else the default (publication.choose_provider). Refused when it is
        not installed, or not set up.
        """
        bound = self._bound_provider(dataset)
        requested = (requested or "").strip() or None
        if bound:
            if requested and requested != bound:
                raise DatasetMetadataValidationError(
                    f"This dataset is published through {provider_label(bound)}: "
                    f"it cannot be published through {requested}."
                )
            provider = get_provider(bound)
        else:
            provider = choose_provider(requested)
        if not provider.is_configured():
            label = provider.label or provider.name
            raise ProviderAuthError(
                f"{provider.name} is not configured on this hub.",
                user_message=(
                    f"Publishing to {label} is not set up on this hub. Please "
                    "tell its administrators."
                ),
            )
        return provider

    @staticmethod
    def _bound_provider(dataset: DataSet) -> str | None:
        if dataset.publisher_record_id and dataset.provider:
            return dataset.provider
        origin = dataset.dataset_origin
        if origin is not None and origin.is_synchronized():
            return origin.provider or LEGACY_PROVIDER
        return None

    def _check_capacity(self, dataset: DataSet) -> None:
        limit = int(current_app.config.get("DATASET_PUBLISH_MAX_IN_FLIGHT") or 0)
        if limit <= 0:
            return
        under_way = DataSet.query.filter(
            DataSet.user_id == dataset.user_id,
            DataSet.status == S.PUBLISHING.value,
        ).count()
        if under_way >= limit:
            raise PublicationThrottled(
                f"{under_way} publications of this account are under way already: "
                "wait for one of them to end."
            )

    @staticmethod
    def _wait(wait) -> float:
        if wait is None:
            wait = current_app.config.get("DATASET_PUBLISH_WAIT")
        try:
            return max(float(wait or 0), 0.0)
        except (TypeError, ValueError):
            return 0.0

    # ── Waiting for it ───────────────────────────────────────────────────

    def outcome(self, dataset_id: int) -> Outcome:
        """How the publication of ``dataset_id`` stands, read afresh: the
        run that makes it has a session of its own, and commits there. The
        caller has nothing pending, so the transaction it is in ends here,
        and the next read sees those commits (MariaDB keeps a transaction's
        first view until it ends)."""
        self.session.rollback()
        dataset = self.session.get(DataSet, dataset_id)
        if dataset is None:
            return Outcome(None, FAILED)
        status = dataset.get_status()
        if status in PUBLIC:
            return Outcome(dataset, PUBLISHED)
        if status is S.PUBLISHING:
            return Outcome(dataset, PUBLISHING)
        if status is S.SUBMITTED:
            return Outcome(dataset, SUBMITTED)
        return Outcome(dataset, FAILED, dataset.publication_error)

    def wait(self, dataset_id: int, run, seconds: float) -> Outcome:
        """Look at the publication until it ends or ``seconds`` go by. A
        run that ended and left it publishing stopped half way (a process
        that died): the reconciliation settles it."""
        deadline = time.monotonic() + seconds
        pause = FIRST_PAUSE
        while True:
            outcome = self.outcome(dataset_id)
            left = deadline - time.monotonic()
            if outcome.state != PUBLISHING or left <= 0:
                return outcome
            current = get_run(run.id) if run is not None else None
            if current is not None and current.ended:
                return self.outcome(dataset_id)
            time.sleep(min(pause, left))
            pause = min(pause * 2, LONGEST_PAUSE)

    def settle(self, dataset: DataSet) -> Outcome:
        """A dataset left publishing: published after all when its provider
        says so, else still under way."""
        provider = provider_of(dataset)
        record_id = dataset.publisher_record_id
        if provider is not None and record_id:
            try:
                record = provider.fetch_record(record_id)
            except ProviderError as exc:
                logger.warning(
                    "[PUBLISH] Could not ask %s about record %s of dataset %s: %s",
                    provider.name,
                    record_id,
                    dataset.id,
                    exc,
                )
            else:
                if record.published and record.pid:
                    self.ended(dataset, provider, record)
        return self.outcome(dataset.id)

    # ── The run ──────────────────────────────────────────────────────────

    def run(self, dataset_id: int) -> None:
        """Publish the dataset ``dataset_id``, which a request claimed. The
        background run of publish_dataset (tasks.py), and the body of
        publish. Raises what stopped it, once the dataset says so."""
        dataset = self.session.get(DataSet, dataset_id)
        if dataset is None or dataset.get_status() is not S.PUBLISHING:
            # Settled already, or never claimed: a run that came twice.
            return
        provider = provider_of(dataset)
        lifecycle = DatasetLifecycle()
        record_id = dataset.publisher_record_id
        sent = False
        package = None
        try:
            if provider is None:
                raise PublicationUnavailable(
                    "This product cannot publish through "
                    f"{dataset.provider or 'a provider'}: it is not installed."
                )
            if record_id:
                # The record of an attempt before this one: published after
                # all, or a draft to let go of before opening another.
                record = provider.fetch_record(record_id)
                if record.published and record.pid:
                    self.ended(dataset, provider, record)
                    return
                provider.delete_unpublished(record_id)
                lifecycle.forget_record(dataset)
                self.session.commit()
                record_id = None
            package = self.package(dataset)
            deposit = deposit_for(dataset)
            previous = self._previous_record(dataset)
            record_id = (
                provider.new_version(previous, deposit)
                if previous
                else provider.create(deposit)
            )
            if not record_id:
                raise ProviderError(f"{provider.name} opened no record.")
            lifecycle.record_deposition(dataset, record_id, provider)
            self.session.commit()
            logger.info(
                "[PUBLISH] Dataset %s has record %s at %s",
                dataset_id,
                record_id,
                provider.name,
            )
            provider.upload(record_id, package)
            # Past here the record may be minted, whatever happens next.
            sent = True
            record = provider.publish(record_id)
            if not record.pid:
                record = provider.fetch_record(record_id)
            if not (record.published and record.pid):
                raise ProviderUnavailable(
                    f"{provider.name} did not say which identifier record "
                    f"{record_id} was published under."
                )
            self.ended(dataset, provider, record)
        except Exception as exc:
            refused = isinstance(exc, (ProviderValidationError, ProviderAuthError))
            minted = None if sent and not refused else False
            self.stopped(dataset_id, provider, record_id, exc, minted)
            raise
        finally:
            if package is not None:
                shutil.rmtree(os.path.dirname(package.path), ignore_errors=True)

    @staticmethod
    def _previous_record(dataset: DataSet) -> str | None:
        """The record of the version ``dataset`` comes from, at the same
        provider: what a new version is opened from."""
        origin = dataset.dataset_origin
        if origin is None or not origin.is_synchronized():
            return None
        if (origin.provider or LEGACY_PROVIDER) != dataset.provider:
            return None
        return origin.publisher_record_id or (
            str(origin.ds_meta_data.deposition_id)
            if origin.ds_meta_data.deposition_id
            else None
        )

    def ended(self, dataset: DataSet, provider, record) -> None:
        """Keep what the provider minted, and say the dataset is published.

        Twice is once: a request that asked the provider and the run can
        both learn it, so the row is read locked, as it stands, and left
        alone when it is published already. A failed publication whose
        record was minted after all (a retry, the reconciliation) is
        published from here too.
        """
        lifecycle = DatasetLifecycle()
        # A fresh transaction, so the locked read below sees the row as it
        # is now and not as this session first read it.
        self.session.commit()
        dataset = (
            DataSet.query.filter_by(id=dataset.id)
            .with_for_update()
            .populate_existing()
            .one()
        )
        status = dataset.get_status()
        if status in PUBLIC:
            self.session.commit()
            return
        if status is not S.PUBLISHING:
            lifecycle.transition(dataset, S.PUBLISHING)
        lifecycle.publication_succeeded(dataset, record)
        self.session.commit()
        logger.info(
            "[PUBLISH] Dataset %s published through %s as %s",
            dataset.id,
            provider.name,
            record.pid,
        )
        self._keep_concept(dataset, provider, record)
        try:
            dataset_published.send(current_app._get_current_object(), dataset=dataset)
        except Exception as exc:  # noqa: BLE001 - the publication is committed
            logger.warning("A listener failed after publishing %s: %s", dataset.id, exc)

    def _keep_concept(self, dataset: DataSet, provider, record) -> None:
        """The identifier of every version (Zenodo's concept DOI), best
        effort: the record is published whether or not it is known. A new
        version shares the lineage's, and fills it in for the versions that
        lack it; a first publication speaks only for itself."""
        if record.pid_scheme != DOI:
            return
        from splent_io.splent_feature_dataset.lineage import LineageService

        concept = record.concept_pid
        if not concept:
            try:
                concept = provider.fetch_record(record.record_id).concept_pid
            except ProviderError as exc:
                logger.warning(
                    "[PUBLISH] Could not read the concept DOI of record %s: %s",
                    record.record_id,
                    exc,
                )
        origin = dataset.dataset_origin
        concept = concept or (origin.get_concept_doi() if origin else None)
        if not concept:
            return
        try:
            LineageService().store_concept_doi(
                dataset, concept, propagate=origin is not None
            )
        except Exception as exc:  # noqa: BLE001 - the DOI is committed
            logger.error(
                "[PUBLISH] Could not keep the concept DOI of dataset %s: %s",
                dataset.id,
                exc,
            )
            self.session.rollback()

    def stopped(self, dataset_id: int, provider, record_id, exc, minted) -> None:
        """Leave a publication that stopped half way failed, with why. A
        draft the provider opened is deleted first when nothing was minted
        (PB-3); one that cannot be deleted stays named, and the
        reconciliation lists it. Never raises: the caller is propagating
        the failure."""
        try:
            self.session.rollback()
            dataset = self.session.get(DataSet, dataset_id)
            if dataset is None:
                return
            if minted is False and record_id and provider is not None:
                try:
                    provider.delete_unpublished(str(record_id))
                except ProviderError as cleanup:
                    logger.error(
                        "[PUBLISH] Could not delete the draft %s of dataset %s at "
                        "%s: %s. It stays named, for the reconciliation.",
                        record_id,
                        dataset_id,
                        provider.name,
                        cleanup,
                    )
                    if dataset.publisher_record_id is None:
                        DatasetLifecycle.record_deposition(dataset, record_id, provider)
                else:
                    DatasetLifecycle.forget_record(dataset)
            DatasetLifecycle().publication_failed(dataset, failure_of(exc, minted))
            self.session.commit()
        except Exception as error:  # noqa: BLE001 - the original failure matters more
            self.session.rollback()
            logger.error(
                "[PUBLISH] Could not mark dataset %s as failed: %s", dataset_id, error
            )
        if minted is None:
            logger.error(
                "[PUBLISH] The publication of dataset %s stopped after record %s "
                "was sent to be published: %s. It may have been minted; the next "
                "attempt and the reconciliation ask the provider first.",
                dataset_id,
                record_id,
                exc,
            )
        else:
            logger.warning(
                "[PUBLISH] The publication of dataset %s stopped: %s", dataset_id, exc
            )

    # ── The files (PB-7) ─────────────────────────────────────────────────

    def package(self, dataset: DataSet) -> DepositPackage:
        """The ZIP a provider deposits, written from hubfile's manifest of
        the dataset's files (PB-7), not by walking a folder: the files the
        rows name, in a fixed order, so the same files make the same
        archive. DATASET_DEPOSIT_CONTENT says whether what is derived from
        them goes too; when it does, what is still being made is waited for,
        at most DATASET_PUBLISH_WAIT seconds, and deposited without past
        that (the log says what was left out).

        A file the store does not have refuses the publication, and so does
        a dataset with no files: a record is permanent, and an incomplete
        one cannot be completed.
        """
        files = _files()
        name = f"dataset_{dataset.id}.zip"
        path = files.temporary_file(name)
        try:
            manifest_of = getattr(files, "manifest", None)
            if manifest_of is None:
                # hubfile older than 0.7.0, which has no manifest: the
                # archive the downloads build, from the rows all the same.
                with ZipFile(path, "w") as archive:
                    written = files.write_archive(archive, dataset)
                if not written:
                    raise DatasetMetadataValidationError(
                        "This dataset has no files: there is nothing to publish."
                    )
                entries = ()
            else:
                derived = (
                    current_app.config.get("DATASET_DEPOSIT_CONTENT")
                    == SOURCES_AND_DERIVED
                )
                manifest = self._complete_manifest(files, dataset, derived)
                if manifest.absent:
                    raise DatasetMetadataValidationError(
                        "These files of the dataset are not in the store, so it "
                        f"cannot be published whole: {', '.join(manifest.absent)}."
                    )
                if not manifest.entries:
                    raise DatasetMetadataValidationError(
                        "This dataset has no files: there is nothing to publish."
                    )
                files.write_manifest(manifest, path)
                entries = tuple(
                    PackageEntry(entry.path, entry.size, entry.sha256)
                    for entry in manifest.entries
                )
            return DepositPackage(
                path=path,
                name=name,
                entries=entries,
                size=os.path.getsize(path),
                sha256=_sha256(path),
            )
        except Exception:
            shutil.rmtree(os.path.dirname(path), ignore_errors=True)
            raise

    def _complete_manifest(self, files, dataset, derived):
        manifest = files.manifest(dataset, derived=derived)
        if not (derived and manifest.missing):
            return manifest
        deadline = time.monotonic() + self._wait(None)
        while manifest.missing and time.monotonic() < deadline:
            time.sleep(min(LONGEST_PAUSE, max(deadline - time.monotonic(), 0)))
            manifest = files.manifest(dataset, derived=True)
        if manifest.missing:
            logger.warning(
                "[PUBLISH] Dataset %s is deposited without what was not derived "
                "in time: %s",
                dataset.id,
                ", ".join(manifest.missing),
            )
        return manifest

    # ── Reconciliation (PB-3) ────────────────────────────────────────────

    def reconcile(self, dry_run: bool = False) -> dict:
        """Settle what the publications left behind, and say what is left.

        - completed: a publication that stopped without knowing whether it
          minted, or a dataset left publishing, whose record the provider
          says is published: its identifier is kept now.
        - released: one whose record is still a draft at the provider: the
          draft is deleted and the dataset stays failed, to be tried again.
        - concept: a published DOI whose concept DOI was not known, now kept.
        - synced: metadata changes that waited (sync_pending), sent now.
        - started: a dataset a reviewer approved whose publication did not
          start (publication was paused, or the provider could not be
          reached), started now in the background.
        - stuck: what could not be settled, and why.

        With ``dry_run`` the providers are only asked, and nothing changes.
        """
        report = {
            key: [] for key in ("completed", "released", "concept", "synced", "started")
        }
        report["stuck"] = []
        for dataset in self._unsettled():
            self._reconcile_publication(dataset, report, dry_run)
        for dataset in DataSet.query.filter(
            DataSet.status == S.APPROVED.value
        ).order_by(DataSet.id):
            self._reconcile_approved(dataset, report, dry_run)
        for dataset in self._without_concept():
            self._reconcile_concept(dataset, report, dry_run)
        for dataset in DataSet.query.filter(
            DataSet.status == S.SYNC_PENDING.value
        ).order_by(DataSet.id):
            self._reconcile_metadata(dataset, report, dry_run)
        return report

    @staticmethod
    def _unsettled() -> list[DataSet]:
        cutoff = (_now() - STUCK_AFTER).replace(tzinfo=None)
        return (
            DataSet.query.filter(
                or_(
                    and_(
                        DataSet.status == S.PUBLISHING.value,
                        DataSet.updated_at < cutoff,
                    ),
                    and_(
                        DataSet.status == S.FAILED.value,
                        DataSet.publisher_record_id.isnot(None),
                    ),
                )
            )
            .order_by(DataSet.id)
            .all()
        )

    @staticmethod
    def _without_concept() -> list[DataSet]:
        from splent_io.splent_feature_dataset.models import DSMetaData

        return (
            DataSet.query.join(DSMetaData)
            .filter(
                DataSet.status.in_([state.value for state in PUBLIC]),
                DataSet.pid_scheme == DOI,
                DataSet.publisher_record_id.isnot(None),
                DSMetaData.dataset_concept_doi.is_(None),
            )
            .order_by(DataSet.id)
            .all()
        )

    @staticmethod
    def _entry(dataset: DataSet, reason: str | None = None) -> dict:
        entry = {
            "dataset_id": dataset.id,
            "status": dataset.status,
            "provider": dataset.provider,
            "record_id": dataset.publisher_record_id,
            "pid": dataset.get_pid(),
        }
        if reason:
            entry["reason"] = reason
        return entry

    def _reconcile_publication(self, dataset, report, dry_run) -> None:
        provider = provider_of(dataset)
        if provider is None:
            report["stuck"].append(
                self._entry(dataset, f"{dataset.provider} is not installed")
            )
            return
        record_id = dataset.publisher_record_id
        stalled = dataset.get_status() is S.PUBLISHING
        if not record_id:
            # Left publishing before the provider opened anything.
            if not dry_run:
                DatasetLifecycle().publication_failed(dataset, interrupted())
                self.session.commit()
            report["released"].append(self._entry(dataset, "no record was opened"))
            return
        try:
            record = provider.fetch_record(record_id)
            if record.published and record.pid:
                if not dry_run:
                    self.ended(dataset, provider, record)
                report["completed"].append(self._entry(dataset))
                return
            if not dry_run:
                provider.delete_unpublished(record_id)
                DatasetLifecycle.forget_record(dataset)
                if stalled:
                    DatasetLifecycle().publication_failed(dataset, interrupted())
                elif dataset.publication_error:
                    dataset.publication_error = {
                        **dataset.publication_error,
                        "minted": False,
                    }
                self.session.commit()
            report["released"].append(self._entry(dataset, "the record was a draft"))
        except ProviderError as exc:
            self.session.rollback()
            report["stuck"].append(self._entry(dataset, str(exc)))

    def _reconcile_concept(self, dataset, report, dry_run) -> None:
        from splent_io.splent_feature_dataset.lineage import LineageService

        provider = provider_of(dataset)
        if provider is None:
            return
        try:
            concept = provider.fetch_record(dataset.publisher_record_id).concept_pid
        except ProviderError as exc:
            report["stuck"].append(self._entry(dataset, str(exc)))
            return
        if not concept:
            return
        if not dry_run:
            LineageService().store_concept_doi(
                dataset, concept, propagate=dataset.has_versions()
            )
        report["concept"].append({**self._entry(dataset), "concept_pid": concept})

    def _reconcile_approved(self, dataset, report, dry_run) -> None:
        if dry_run:
            report["started"].append(self._entry(dataset))
            return
        try:
            self.request(dataset, dataset.provider, asynchronous=True)
        except (PublicationHeld, ProviderError, DatasetMetadataValidationError) as exc:
            self.session.rollback()
            report["stuck"].append(self._entry(dataset, str(exc)))
            return
        report["started"].append(self._entry(dataset))

    def _reconcile_metadata(self, dataset, report, dry_run) -> None:
        provider = provider_of(dataset)
        if provider is None or not dataset.publisher_record_id:
            report["stuck"].append(self._entry(dataset, "no provider holds its record"))
            return
        if dry_run:
            report["synced"].append(self._entry(dataset))
            return
        try:
            provider.update_metadata(dataset.publisher_record_id, deposit_for(dataset))
        except ProviderError as exc:
            report["stuck"].append(self._entry(dataset, str(exc)))
            return
        DatasetLifecycle().metadata_in_sync(dataset)
        self.session.commit()
        report["synced"].append(self._entry(dataset))

    def forget(self, dataset: DataSet) -> str:
        """Let a failed ``dataset`` go of a record its provider no longer
        answers for: a draft of an account whose token the site does not
        hold any more, or one deleted at the provider. reconcile cannot
        settle it, and lists it as stuck on every run. The dataset stays
        failed, without a record, and its owner publishes it again.

        A record the provider answers for is reconcile's to settle, and a
        provider that cannot be reached now may answer later: both are
        refused. Answers what the provider said instead.
        """
        record_id = dataset.publisher_record_id
        if dataset.get_status() is not S.FAILED or not record_id:
            raise DatasetStateError(
                "Only a failed dataset that holds a record at a provider is "
                f"let go of it; dataset {dataset.id} is {dataset.status}"
                + ("" if record_id else ", without a record")
                + "."
            )
        provider = provider_of(dataset)
        reason = f"{dataset.provider} is not installed"
        if provider is not None:
            try:
                provider.fetch_record(record_id)
            except ProviderUnavailable as exc:
                raise DatasetStateError(
                    f"{dataset.provider} could not be reached now ({exc}): "
                    "try again later."
                ) from exc
            except ProviderError as exc:
                reason = str(exc)
            else:
                raise DatasetStateError(
                    f"{dataset.provider} answers for record {record_id}: "
                    "publication-reconcile settles it."
                )
        DatasetLifecycle.forget_record(dataset)
        if dataset.publication_error:
            dataset.publication_error = {**dataset.publication_error, "minted": False}
        self.session.commit()
        logger.warning(
            "[PUBLISH] Dataset %s let go of record %s at %s: %s",
            dataset.id,
            record_id,
            dataset.provider,
            reason,
        )
        return reason


def publish_task():
    """The task that runs a publication, imported when it is needed: tasks.py
    imports this module."""
    from splent_io.splent_feature_dataset.tasks import publish_dataset

    return publish_dataset
