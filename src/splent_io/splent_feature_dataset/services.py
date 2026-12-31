"""The services of the dataset feature, registered in the service locator.

DataSetService was the whole domain, some two thousand lines (A01-25). It is
split by what each part does (DL-8), and each part lives in its module:

- creating a dataset, creation.py (CreateDataset, DatasetDraft);
- changing one that exists, editing.py (DatasetCommands): its metadata and
  authors, the files of a draft, its deletion, withdrawal and purge, the
  decisions of a review;
- its authors and their credits, authors.py (AuthorValidator) and
  credits.py;
- its versions, and its owner, lineage.py (LineageService): the move a
  transfer ends in, which dataset_transfer offers and asks for (DL-17);
- publishing it, publishing.py (PublishDataset), through a provider,
  publication.py;
- its downloads, downloads.py, on hubfile's StorageService;
- its citation, citation.py, and what API v1 answers, api_export.py.

DataSetService keeps the reads the pages and the features stacked on top
ask for (the listings, the lookups, the counts), and, by the names they have
always called, the few changes those features ask of it (curation's review
and withdrawal, local_publication's publication and versions), each handed
to the service that makes it.
"""

import logging
import uuid
from typing import List, Optional

from flask import current_app
from splent_framework.services.BaseService import BaseService

from splent_io.splent_feature_dataset.access import DatasetAccessPolicy
from splent_io.splent_feature_dataset.editing import DatasetCommands
from splent_io.splent_feature_dataset.errors import (  # noqa: F401 - named here too
    DatasetMetadataUpdateError,
    DatasetMetadataValidationError,
    DatasetOwnershipError,
    DatasetStateError,
)
from splent_io.splent_feature_dataset.lineage import LineageService
from splent_io.splent_feature_dataset.models import (
    DataSet,
    DSDownloadRecord,
    DSMetaData,
    DSViewRecord,
    WithdrawalReason,
)
from splent_io.splent_feature_dataset.publication import PublicationFailed
from splent_io.splent_feature_dataset.repositories import (
    AuthorRepository,
    DataSetRepository,
    DOIMappingRepository,
    DSDownloadRecordRepository,
    DSMetaDataRepository,
    DSViewRecordRepository,
)
from splent_io.splent_feature_dataset.signals import (
    dataset_downloaded,
    dataset_viewed,
)
from splent_io.splent_feature_dataset.sizes import human_size
from splent_io.splent_feature_dataset.web import Visitor, current_visitor

logger = logging.getLogger(__name__)


class DataSetService(BaseService):
    """The datasets, read (see the module doc)."""

    def __init__(self):
        super().__init__(DataSetRepository())
        self.dsmetadata_repository = DSMetaDataRepository()

    # ── Listings ─────────────────────────────────────────────────────────

    def paginate(self, page: int = 1, per_page: int = 5):
        return self.repository.paginate(page, per_page)

    def paginate_readable_by(self, user, page: int = 1, per_page: int = 5):
        """The datasets ``user`` may read, a page at a time: the public ones
        and the user's own (DatasetAccessPolicy).

        The API listed every dataset, other people's drafts with them (DS-2).
        """
        return self.repository.paginate_matching(
            DatasetAccessPolicy().readable_clause(user), page, per_page
        )

    def paginate_own_unpublished(self, user, page: int = 1, per_page: int = 5):
        """``user``'s datasets that are not public yet: drafts, publications
        under way or failed, a page at a time, newest first. What
        /api/v1/me/datasets lists."""
        return self.repository.paginate_unpublished_of(user.id, page, per_page)

    def get_synchronized_datasets_by_user(self, current_user_id: int) -> List[DataSet]:
        """``current_user_id``'s datasets with an identifier, the newest
        version of each lineage: My datasets' published table."""
        return self.repository.get_synchronized_datasets_by_user(current_user_id)

    def get_unsynchronized_datasets_by_user(
        self, current_user_id: int
    ) -> List[DataSet]:
        """``current_user_id``'s datasets without one, version drafts among
        them: My datasets' other table."""
        return self.repository.get_unsynchronized_datasets_by_user(current_user_id)

    def count_synchronized_datasets(self) -> int:
        """How many datasets are public (statistics' counter)."""
        return self.repository.count_synchronized_datasets()

    # ── Lookups ──────────────────────────────────────────────────────────

    def is_synchronized(self, dataset_id: int) -> bool:
        return self.repository.is_synchronized(dataset_id)

    def is_public(self, dataset_id: int) -> bool:
        """Whether anyone may read the dataset with this id (access.py)."""
        return DatasetAccessPolicy.is_public(self.repository.get_by_id(dataset_id))

    def find_by_doi(self, doi: str) -> Optional[DataSet]:
        """The dataset ``doi`` names, or None, also for metadata a deletion
        left without its dataset: every lookup by DOI goes through here, so
        none of them reads through to a dataset that is not there (DL-2)."""
        meta = self.dsmetadata_repository.filter_by_doi(doi)
        return meta.dataset if meta is not None else None

    def find_by_pid(self, pid: str, scheme: str) -> Optional[DataSet]:
        """The dataset published under ``pid`` of ``scheme`` (F5-3), or
        None: what a provider of identifiers of the hub's own looks its
        landing up by (local_publication's /records/<pid>/). A DOI is
        looked up by find_by_doi."""
        if not pid:
            return None
        return self.repository.get_by_pid(pid, scheme)

    def find_by_public_id(self, public_id: str) -> Optional[DataSet]:
        """The dataset whose public id (public_ids.py) is ``public_id``,
        in either case, or None."""
        from splent_io.splent_feature_dataset.public_ids import normalized

        wanted = normalized(public_id)
        if wanted is None:
            return None
        return self.repository.get_by_public_id(wanted)

    def get_lineage(self, dataset: DataSet) -> List[DataSet]:
        return dataset.all_versions()

    # ── What the features stacked on top ask, by its old names ──────────

    def publish(self, dataset: DataSet, provider=None) -> str:
        """Publish a draft through ``provider`` (a name, or None for the
        default), here and now, and answer the identifier it got: its DOI,
        or the hub's own (local_publication's). PublishDataset.publish,
        which refuses it, sends it to review (UnderReview) or fails
        (PublicationFailed) as every publication does."""
        from splent_io.splent_feature_dataset.policy import UnderReview
        from splent_io.splent_feature_dataset.publishing import (
            SUBMITTED,
            PublishDataset,
        )

        outcome = PublishDataset().publish(dataset, provider)
        if outcome.state == SUBMITTED:
            raise UnderReview()
        if not outcome.published:
            raise PublicationFailed(outcome.error)
        return outcome.dataset.get_pid()

    def create_new_version(self, dataset: DataSet, file_storage, current_user, **wait):
        """A new version of the published ``dataset`` with ``file_storage``
        in it, published at once (LineageService.new_version)."""
        return LineageService().new_version(dataset, file_storage, current_user, **wait)

    def update_metadata_from_request(self, dataset: DataSet, form_data) -> dict:
        """DatasetCommands.update_metadata."""
        return DatasetCommands().update_metadata(dataset, form_data)

    def delete_dataset(self, dataset: DataSet) -> None:
        DatasetCommands().delete(dataset)

    def withdraw(
        self,
        dataset: DataSet,
        reason: str,
        code: WithdrawalReason = WithdrawalReason.OTHER,
        actor=None,
    ) -> DataSet:
        return DatasetCommands().withdraw(dataset, reason, code=code, actor=actor)

    def approve_submission(self, dataset: DataSet, actor=None):
        return DatasetCommands().approve_submission(dataset, actor=actor)

    def reject_submission(self, dataset: DataSet, actor=None) -> DataSet:
        return DatasetCommands().reject_submission(dataset, actor=actor)

    def cancel_submission(self, dataset: DataSet) -> DataSet:
        return DatasetCommands().cancel_submission(dataset)


class AuthorService(BaseService):
    def __init__(self):
        super().__init__(AuthorRepository())


class DSDownloadRecordService(BaseService):
    def __init__(self):
        super().__init__(DSDownloadRecordRepository())

    def the_record_exists(
        self, dataset: DataSet, user_cookie: str, user_id: Optional[int]
    ):
        return self.repository.the_record_exists(dataset, user_cookie, user_id)

    def create_new_record(
        self, dataset: DataSet, user_cookie: str, user_id: Optional[int]
    ) -> DSDownloadRecord:
        return self.repository.create_new_record(dataset, user_cookie, user_id)

    def create_cookie(self, dataset: DataSet, visitor: Optional[Visitor] = None) -> str:
        """Count a download of ``dataset`` once per visitor (the one of the
        current request by default), and answer the cookie to know them by."""
        if visitor is None:
            visitor = current_visitor("download_cookie")
        user_cookie = visitor.cookie or str(uuid.uuid4())

        if not self.the_record_exists(dataset, user_cookie, visitor.user_id):
            self.create_new_record(dataset, user_cookie, visitor.user_id)
            # Whoever counts downloads listens; nothing is counted here.
            dataset_downloaded.send(current_app._get_current_object(), dataset=dataset)

        return user_cookie


class DSMetaDataService(BaseService):
    def __init__(self):
        super().__init__(DSMetaDataRepository())

    def update(self, id, **kwargs):
        return self.repository.update(id, **kwargs)

    def filter_by_doi(self, doi: str) -> Optional[DSMetaData]:
        return self.repository.filter_by_doi(doi)


class DSViewRecordService(BaseService):
    def __init__(self):
        super().__init__(DSViewRecordRepository())

    def the_record_exists(
        self, dataset: DataSet, user_cookie: str, user_id: Optional[int]
    ):
        return self.repository.the_record_exists(dataset, user_cookie, user_id)

    def create_new_record(
        self, dataset: DataSet, user_cookie: str, user_id: Optional[int]
    ) -> DSViewRecord:
        return self.repository.create_new_record(dataset, user_cookie, user_id)

    def create_cookie(self, dataset: DataSet, visitor: Optional[Visitor] = None) -> str:
        """Count a visit of ``dataset`` once per visitor (the one of the
        current request by default), and answer the cookie to know them by."""
        if visitor is None:
            visitor = current_visitor("view_cookie")
        user_cookie = visitor.cookie or str(uuid.uuid4())

        if not self.the_record_exists(dataset, user_cookie, visitor.user_id):
            self.create_new_record(dataset, user_cookie, visitor.user_id)
            # Whoever counts visits listens; nothing is counted here.
            dataset_viewed.send(current_app._get_current_object(), dataset=dataset)

        return user_cookie


class DOIMappingService(BaseService):
    def __init__(self):
        super().__init__(DOIMappingRepository())

    def get_new_doi(self, old_doi: str) -> str:
        doi_mapping = self.repository.get_new_doi(old_doi)
        if doi_mapping:
            return doi_mapping.dataset_doi_new
        else:
            return None


class SizeService:
    """sizes.human_size, by the name hubfile 0.7.0 imports."""

    def get_human_readable_size(self, size: int) -> str:
        return human_size(size)
