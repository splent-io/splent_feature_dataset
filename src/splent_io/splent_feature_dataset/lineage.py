"""The versions of a dataset (DL-4, DL-8): LineageService.

A new version is a version draft. Opening one makes a dataset of its own,
a draft that points at the published version it comes from
(dataset_origin_id), with that version's metadata, authors and every one
of its files, copied under keys of their own (hubfile's copy_into). Its
owner then changes it as any draft: its metadata, and its files, added,
replaced and removed, each one checked as its type asks (hubfile's
registry, whatever the case of the extension, with its name as it was
written, Unicode and all). It is published from My datasets, after a
summary of what changed since the version it comes from (changes) and a
confirmation, through the provider of the lineage, as a version of its
record (Zenodo's newversion: a DOI of its own in the same concept). A
version with no file is never published: the provider is not called.

The old new version published the uploaded file alone, so every file but
that one was missing from it, and a name in upper case or in another
script published a record with no file at all (A01-07).

API v1's new-version, one call, is the same draft made, given its file and
published at once (new_version): the uploaded file replaces the one at its
path, or the only file of a dataset that has one, and joins the others
otherwise. A version that fails before anything was minted is discarded.

A lineage is a chain, never a tree: a version is made from the newest
one, one at a time.

A lineage also changes owner as a unit (change_owner): the move a transfer
ends in. Offering it and the answer to the offer are dataset_transfer's
(DL-17), which asks this service for the move once the receiving account
accepts.
"""

import copy
import logging
from typing import List, Optional

from splent_framework.db import db

from splent_io.splent_feature_dataset.errors import (
    DatasetMetadataUpdateError,
    DatasetMetadataValidationError,
    DatasetOwnershipError,
    DatasetStateError,
)
from splent_io.splent_feature_dataset.models import (
    Author,
    DataSet,
    DatasetStatus,
    DSMetaData,
)
from splent_io.splent_feature_dataset.repositories import DataSetRepository
from splent_io.splent_feature_dataset.stacked import required, storage

logger = logging.getLogger(__name__)

#: The states of a version draft its owner still changes.
OPEN_STATES = (DatasetStatus.DRAFT.value, DatasetStatus.FAILED.value)


def _checksum(hubfile) -> str | None:
    return hubfile.content_sha256 or hubfile.checksum


class LineageService:
    """The versions of a dataset (see the module doc)."""

    def __init__(self):
        self.repository = DataSetRepository()
        self.session = db.session

    # ── Reading a lineage ────────────────────────────────────────────────

    def get_lineage(self, dataset: DataSet) -> List[DataSet]:
        return dataset.all_versions()

    def get_lineage_by_concept_doi(self, concept_doi: str) -> List[DataSet]:
        """Resolve a version chain from the stable concept DOI.

        The lineage is walked from any member that carries the concept DOI, so
        it stays complete even when older versions predate the column and have
        it empty.

        A version that carries a *different* concept DOI is left out. Zenodo
        decides which concept a deposition belongs to, and resolving this
        concept DOI at Zenodo will never return that version, so answering with
        it (or worse, naming it the latest) would contradict the record this
        endpoint exists to point at.
        """
        wanted = (concept_doi or "").strip()
        entry_point = self.repository.get_by_concept_doi(wanted)
        if entry_point is None:
            return []
        return [
            version
            for version in entry_point.all_versions()
            if (version.ds_meta_data.dataset_concept_doi or wanted) == wanted
        ]

    def store_concept_doi(
        self, dataset: DataSet, concept_doi: str, propagate: bool = True
    ) -> str:
        """Persist the concept DOI on a dataset, optionally across its lineage.

        The value always lands on ``dataset`` itself, overwriting whatever was
        there. It comes from the deposition that dataset actually points at, so
        it is the authoritative answer for that row: a stale value inherited
        from somewhere else would advertise a Zenodo concept the record is not
        in, and nothing would ever correct it.

        Other published versions of the lineage are only backfilled when they
        have none.
        A version that already carries a different value belongs to a different
        Zenodo concept, which is a real (if unusual) state, so it is logged
        rather than silently rewritten.
        """
        concept_doi = (concept_doi or "").strip()
        if not concept_doi:
            return concept_doi

        previous = dataset.ds_meta_data.dataset_concept_doi
        if previous and previous != concept_doi:
            logger.warning(
                "[ZENODO] Dataset %s changed concept DOI from %s to %s",
                dataset.id,
                previous,
                concept_doi,
            )
        dataset.ds_meta_data.dataset_concept_doi = concept_doi
        # The neutral column says it too (CT-4), for the identifiers of every
        # scheme.
        dataset.concept_pid = concept_doi

        if propagate:
            for version in dataset.all_versions():
                # A version draft gets the concept its record is put in,
                # once it is published (see _clone).
                if version.id == dataset.id or not version.is_synchronized():
                    continue
                current = version.ds_meta_data.dataset_concept_doi
                if not current:
                    version.ds_meta_data.dataset_concept_doi = concept_doi
                    version.concept_pid = concept_doi
                elif current != concept_doi:
                    logger.warning(
                        "[ZENODO] Version %s of the lineage carries concept DOI %s, not %s; left untouched",
                        version.id,
                        current,
                        concept_doi,
                    )

        self.session.commit()
        return concept_doi

    @staticmethod
    def open_draft_of(dataset: DataSet) -> Optional[DataSet]:
        """The version draft made from ``dataset`` that its owner still
        changes, or None."""
        drafts = [
            version
            for version in dataset.dataset_versions
            if not version.is_synchronized() and version.status in OPEN_STATES
        ]
        return max(drafts, key=lambda v: v.id) if drafts else None

    @staticmethod
    def changes(version: DataSet) -> dict:
        """What a version draft changes in the files of the version it comes
        from, by their path in the dataset: ``kept``, ``replaced`` (another
        content), ``added`` and ``removed``, each sorted. Its summary before
        it is published."""
        origin = version.dataset_origin
        before = {f.relative_path: f for f in (origin.files() if origin else [])}
        after = {f.relative_path: f for f in version.files()}
        summary = {"kept": [], "replaced": [], "added": [], "removed": []}
        for path in sorted(after):
            if path not in before:
                summary["added"].append(path)
            elif _checksum(after[path]) == _checksum(before[path]):
                summary["kept"].append(path)
            else:
                summary["replaced"].append(path)
        summary["removed"] = sorted(path for path in before if path not in after)
        return summary

    # ── Opening a version draft ──────────────────────────────────────────

    @staticmethod
    def _check_versionable(dataset: DataSet) -> None:
        if not (dataset.is_synchronized() and dataset.publisher_record_id):
            raise DatasetMetadataUpdateError(
                "Only published datasets are versioned. A draft changes its "
                "files itself."
            )
        if dataset.status == DatasetStatus.WITHDRAWN.value:
            raise DatasetStateError(
                "A withdrawn dataset gets no new version: its DOI answers with "
                "a tombstone."
            )

    def open_version(self, dataset: DataSet, user, reuse: bool = True) -> DataSet:
        """The version draft of ``dataset``, a published one, for ``user``:
        the one its owner already opened when ``reuse``, or a new one, with
        the metadata, the authors and a copy of every file of ``dataset``,
        committed. Refused for a dataset that is not published, or that a
        newer version supersedes already."""
        self._check_versionable(dataset)
        if reuse:
            draft = self.open_draft_of(dataset)
            if draft is not None and draft.user_id == user.id:
                return draft
        self.reject_if_superseded(dataset)
        try:
            version = self._clone(dataset, user)
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise
        try:
            self.claim_sole_successor(dataset, version)
        except DatasetMetadataUpdateError:
            self.discard_unpublished_version(version)
            raise
        logger.info(
            "[VERSION] Dataset %s opened version %s of dataset %s",
            version.id,
            version.dataset_version,
            dataset.id,
        )
        return version

    def _clone(self, source: DataSet, user) -> DataSet:
        src = source.ds_meta_data
        # dataset_concept_doi is deliberately not copied. Zenodo decides which
        # concept a deposition belongs to, and it has not been asked yet; the
        # value is written after publication from the deposition the clone
        # actually got. Copying it up front would leave a wrong, permanent
        # concept DOI behind on any clone that ends up in its own deposition.
        meta = DSMetaData(
            title=src.title,
            # In its format: an inherited HTML description stays one
            # until the version's owner edits it (D21).
            description=src.description,
            description_format=src.description_format,
            publication_type=src.publication_type,
            publication_doi=src.publication_doi,
            api_publisher_user_id=src.api_publisher_user_id,
            tags=src.tags,
            dataset_anonymous=src.dataset_anonymous,
            private_authors=copy.deepcopy(src.private_authors),
            metadata_synced=True,
            # The same credit, with the declaration it was published with.
            authors_declared_at=src.authors_declared_at,
            authors_declared_by_id=src.authors_declared_by_id,
        )
        meta.authors.extend(Author(**author.entry()) for author in src.authors)
        self.session.add(meta)
        self.session.flush()
        # A draft until it is published, with the visibility of the version
        # it comes from: a version cannot change who the record names.
        version = DataSet(
            user_id=user.id,
            ds_meta_data_id=meta.id,
            dataset_version=(source.dataset_version or 1) + 1,
            dataset_origin_id=source.id,
            status=DatasetStatus.DRAFT.value,
            visibility=source.get_visibility().value,
            feature_model_count=0,
        )
        self.session.add(version)
        self.session.flush()
        self._copy_files(source, version)
        return version

    def _copy_files(self, source: DataSet, version: DataSet) -> None:
        """Every file of ``source``, copied into ``version`` (hubfile's
        copy_into, which copies what is derived as well), or, with hubfile
        older than 0.8.0, stored again from its content."""
        hubfiles = required("HubfileService")
        files = required("StorageService")
        copy_into = getattr(hubfiles, "copy_into", None)
        for hubfile in source.files():
            if not files.exists(hubfile):
                raise DatasetMetadataValidationError(
                    f"{hubfile.relative_path}, a file of version "
                    f"{source.dataset_version}, is not in the store, so the new "
                    "version cannot carry it over."
                )
            if copy_into is not None:
                copy_into(version.id, hubfile)
                continue
            with files.local_file(hubfile) as path:
                hubfiles.store_file(
                    version.id,
                    path,
                    name=hubfile.name,
                    directory_path=hubfile.directory_path,
                    artifact_type=hubfile.artifact_type,
                )

    # ── API v1's new version, in one call ────────────────────────────────

    def new_version(
        self,
        dataset: DataSet,
        file_storage,
        user,
        wait=None,
        asynchronous=False,
        submit_when_paused=True,
        replaces=None,
    ):
        """Publish a new version of the published ``dataset``, with the
        uploaded ``file_storage`` in it, at once (API v1's new-version).

        The version draft takes every file of ``dataset``, and the upload
        replaces the file at ``replaces`` (a path in the dataset), else the
        one at its own path, else the only file of a dataset that has one,
        and joins the others otherwise. It is then published as every
        publication is (PublishDataset.request), waited for as ``wait`` and
        ``asynchronous`` say, and answered: published, still publishing when
        the wait ran out, or submitted when the hub's policy sends it to
        review. A publication the policy holds (policy.PublicationHeld) is
        refused before the version exists; ``submit_when_paused`` as for
        PublishDataset.request. A version that fails before anything was
        minted goes again.
        """
        from splent_io.splent_feature_dataset.policy import decide
        from splent_io.splent_feature_dataset.publication import PublicationFailed
        from splent_io.splent_feature_dataset.publishing import (
            FAILED,
            PublishDataset,
        )

        self._check_versionable(dataset)
        self.reject_if_superseded(dataset)
        if not (file_storage and file_storage.filename):
            raise DatasetMetadataValidationError("A file is required.")
        publishing = PublishDataset()
        # Refused before the version exists: a publication the policy holds
        # (its owner is the new version's), and a provider that is not
        # installed or not set up.
        decide(dataset, submit_when_paused=submit_when_paused)
        publishing.provider_for(dataset)

        # The version is committed before the provider is touched (its files
        # need a real dataset id), so a failure before anything was minted
        # removes it again. An abandoned version would sit in the lineage
        # forever, with no identifier, and the lineage endpoints would
        # advertise it. One the provider may have minted stays: it is the
        # only local trace of that record.
        version = self.open_version(dataset, user, reuse=False)
        try:
            self._put_upload(version, file_storage, user, replaces)
            # Never a version with nothing in it: the provider is not
            # called, and the version goes (DL-4).
            if not version.files():
                raise DatasetMetadataValidationError(
                    "The new version has no file: nothing was published."
                )
            outcome = publishing.request(
                version,
                wait=wait,
                asynchronous=asynchronous,
                submit_when_paused=submit_when_paused,
            )
        except Exception:
            self.discard_unpublished_version(version)
            raise
        if outcome.state == FAILED:
            error = outcome.error or {}
            if error.get("minted") is False:
                self.discard_unpublished_version(version)
            raise PublicationFailed(error)
        return outcome.dataset

    def _put_upload(self, version: DataSet, file_storage, user, replaces) -> None:
        """The uploaded file in ``version``: staged and checked as every file
        that comes in is (hubfile's uploads), in place of the one it
        replaces, and committed."""
        from splent_io.splent_feature_dataset.editing import take_out

        uploads = required("UploadSessionService")
        try:
            upload = uploads.open(user)
            staged = uploads.stage_stream(upload, "version", file_storage)
            held = {hubfile.relative_path: hubfile for hubfile in version.files()}
            if replaces:
                target = held.get(str(replaces).strip("/"))
                if target is None:
                    raise DatasetMetadataValidationError(
                        f"The dataset has no file at {replaces} to replace."
                    )
            elif len(staged) == 1 and staged[0].relative_path in held:
                target = held[staged[0].relative_path]
            elif len(staged) == 1 and len(held) == 1:
                target = next(iter(held.values()))
            else:
                target = None
            if target is not None:
                take_out(version, target)
            uploads.ingest(version, upload, staged)
            self.session.commit()
        except uploads.UploadError as exc:
            self.session.rollback()
            raise DatasetMetadataValidationError(str(exc))
        except Exception:
            self.session.rollback()
            raise

    # ── One version at a time ────────────────────────────────────────────

    @staticmethod
    def reject_if_superseded(
        dataset: DataSet, exclude_id: Optional[int] = None
    ) -> None:
        """Refuse to branch a lineage.

        Zenodo versions are a chain, not a tree, and so is the local mirror.
        Versioning a node that already has a successor (a client retrying after
        a timeout, a duplicated job, a stale dataset id) would create two
        siblings claiming the same predecessor. Nothing downstream can then
        answer "which one is the newest version" honestly, and a transfer would
        move one branch and leave the other behind.
        """
        successors = sorted(
            (
                version
                for version in dataset.dataset_versions
                if version.id != exclude_id
            ),
            key=lambda version: ((version.dataset_version or 1), version.id),
        )
        if not successors:
            return
        newest = successors[-1]
        if not newest.is_synchronized():
            raise DatasetMetadataUpdateError(
                f"A new version of dataset {dataset.id} is under way already: "
                f"version {newest.dataset_version} (dataset {newest.id}). "
                "Publish it, or delete it, first."
            )
        raise DatasetMetadataUpdateError(
            f"Dataset {dataset.id} has already been superseded by version {newest.dataset_version} "
            f"(dataset {newest.id}). Create the new version from the newest one."
        )

    def claim_sole_successor(self, origin: DataSet, candidate: DataSet) -> None:
        """Re-run the branch check once the version row is visible to everyone.

        The pre-check runs before the version is committed, so two concurrent
        requests can both pass it. After the commit each of them can see the
        other, and the lowest id wins: a rival version created before ours makes
        us back off, while one created after ours will back off itself. Exactly
        one request goes on.
        """
        self.session.expire(origin, ["dataset_versions"])
        rivals = [
            version
            for version in origin.dataset_versions
            if version.id != candidate.id and version.id < candidate.id
        ]
        if not rivals:
            return
        newest = max(
            rivals, key=lambda version: ((version.dataset_version or 1), version.id)
        )
        raise DatasetMetadataUpdateError(
            f"Dataset {origin.id} has already been superseded by version {newest.dataset_version} "
            f"(dataset {newest.id}). Create the new version from the newest one."
        )

    def discard_unpublished_version(self, dataset: DataSet) -> None:
        """Remove a version that never made it to its provider.

        Best effort and never raises: the caller is already propagating the
        real failure, and leaving the half-created row behind is worse than a
        failed cleanup because it becomes a permanent phantom in the lineage.

        Refuses to delete anything that carries a record id or a DOI. Both
        mean the provider already knows about this row, and a record whose
        local trace has been erased can never be reconciled. The check is
        deliberately made against freshly read, committed state: the rollback
        below throws away every uncommitted attribute, so reading the in-memory
        object here would answer about values that no longer exist.
        """
        dataset_id = getattr(dataset, "id", None)
        try:
            self.session.rollback()
            fresh = self.repository.get_by_id(dataset_id) if dataset_id else None
            if fresh is None:
                return
            if fresh.publisher_record_id or fresh.is_synchronized():
                # The provider has seen this one. Keeping a phantom in the
                # lineage is recoverable; erasing the only pointer to a
                # public record is not.
                logger.error(
                    "[VERSION] Refusing to discard version %s: it already points at record %s (%s).",
                    dataset_id,
                    fresh.publisher_record_id,
                    fresh.get_pid(),
                )
                return
            meta = fresh.ds_meta_data
            files = storage()
            if files is not None:
                files.discard_dataset(fresh)
            self.session.delete(fresh)
            if meta is not None:
                self.session.delete(meta)
            self.session.commit()
            logger.info(
                "[VERSION] Discarded unpublished version %s after a failed publication",
                dataset_id,
            )
        except Exception as exc:  # noqa: BLE001 - cleanup must not mask the original failure
            self.session.rollback()
            logger.error(
                "[VERSION] Could not discard unpublished version %s: %s",
                dataset_id,
                exc,
            )

    # ── Its owner ────────────────────────────────────────────────────────

    def lock(self, dataset: DataSet) -> List[DataSet]:
        """Every version of ``dataset``'s lineage, oldest first, read again
        and locked (SELECT ... FOR UPDATE) until the transaction ends, so
        nothing changes their owner meanwhile."""
        ids = [version.id for version in dataset.all_versions()]
        return (
            self.session.query(DataSet)
            .filter(DataSet.id.in_(ids))
            .order_by(DataSet.dataset_version, DataSet.id)
            .populate_existing()
            .with_for_update()
            .all()
        )

    @staticmethod
    def check_owner_change(
        dataset: DataSet, new_owner=None, current_owner=None
    ) -> List[DataSet]:
        """The lineage of ``dataset``, oldest first, when it can leave
        ``current_owner`` (its owner by default), for ``new_owner`` when it
        is given; raises DatasetOwnershipError otherwise. An offer asks it
        before it knows whether its address has an account."""
        current_owner = current_owner or dataset.user
        lineage = dataset.all_versions()
        if new_owner is not None and new_owner.id == current_owner.id:
            raise DatasetOwnershipError("The dataset already belongs to that account.")
        if not any(version.id == dataset.id for version in lineage):
            # all_versions walks the whole tree from the root, so this cannot
            # happen; if it ever did, moving a lineage the dataset is not part
            # of would move the wrong rows and report success.
            raise DatasetOwnershipError(
                "The dataset is not part of the lineage it resolves to."
            )
        foreign = [
            version.id for version in lineage if version.user_id != current_owner.id
        ]
        if foreign:
            raise DatasetOwnershipError(
                f"This version lineage is split across several accounts (datasets {foreign}) "
                "and cannot be transferred automatically."
            )
        return lineage

    def change_owner(
        self, dataset: DataSet, new_owner, current_owner=None, commit: bool = True
    ) -> List[DataSet]:
        """Move a dataset and its whole version lineage to another account.

        The lineage moves as a unit on purpose. Versioning requires owning the
        node being versioned, so moving a single node would scatter one
        logical record across two accounts and leave the rest of the chain
        unversionable by either of them.

        The versions are locked first (lock), and the move refused unless
        they all still belong to ``current_owner`` (the dataset's owner by
        default). A file is kept by a key that does not name its owner
        (hubfile's storage), so the move is the UPDATE of the owner. A file
        still in the folder of its old owner (the layout of hubfile 0.4)
        goes to its key first, in the same transaction.

        With ``commit`` False the caller commits, so what it records of the
        move (dataset_transfer's answer to the offer) is committed with it
        or not at all. Whatever fails is rolled back either way.

        Returns the moved lineage, oldest first.
        """
        try:
            self.lock(dataset)
            current_owner = current_owner or dataset.user
            previous_owner_id = current_owner.id
            lineage = self.check_owner_change(dataset, new_owner, current_owner)
            files = storage()
            for version in lineage:
                if files is not None:
                    files.settle_dataset(version)
                version.user_id = new_owner.id
            if commit:
                self.session.commit()
            else:
                self.session.flush()
        except Exception:
            self.session.rollback()
            raise

        logger.info(
            "[LINEAGE] Lineage %s moved from user %s to user %s",
            [version.id for version in lineage],
            previous_owner_id,
            new_owner.id,
        )
        return lineage
