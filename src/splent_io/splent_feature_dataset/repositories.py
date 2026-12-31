import logging
from datetime import datetime
from typing import List, Optional

import pytz
from splent_framework.repositories.BaseRepository import BaseRepository
from sqlalchemy import and_, desc, or_, select, update

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_dataset.access import (
    PUBLIC_STATUSES,
    DatasetAccessPolicy,
)
from splent_io.splent_feature_dataset.models import (
    Author,
    DataSet,
    DatasetStatus,
    DOIMapping,
    DSDownloadRecord,
    DSMetaData,
    DSViewRecord,
    IdempotencyKey,
    OrcidCheck,
)

logger = logging.getLogger(__name__)


class AccountRepository(BaseRepository):
    def __init__(self):
        super().__init__(User)

    def administrators(self) -> List[User]:
        return self.model.query.filter_by(role="admin").order_by(self.model.id).all()


class AuthorRepository(BaseRepository):
    def __init__(self):
        super().__init__(Author)


class OrcidCheckRepository(BaseRepository):
    def __init__(self):
        super().__init__(OrcidCheck)

    def of(self, orcids: List[str]) -> List[OrcidCheck]:
        return self.model.query.filter(self.model.orcid.in_(orcids)).all()

    def not_found(self, orcids: List[str]) -> List[OrcidCheck]:
        """Those of ``orcids`` that orcid.org said it does not have."""
        return self.model.query.filter(
            self.model.orcid.in_(orcids), self.model.found.is_(False)
        ).all()


class DSDownloadRecordRepository(BaseRepository):
    def __init__(self):
        super().__init__(DSDownloadRecord)

    def the_record_exists(
        self, dataset: DataSet, user_cookie: str, user_id: Optional[int]
    ):
        return self.model.query.filter_by(
            user_id=user_id,
            dataset_id=dataset.id,
            download_cookie=user_cookie,
        ).first()

    def create_new_record(
        self, dataset: DataSet, user_cookie: str, user_id: Optional[int]
    ) -> DSDownloadRecord:
        return self.create(
            user_id=user_id,
            dataset_id=dataset.id,
            download_date=datetime.now(pytz.utc),
            download_cookie=user_cookie,
        )

    def delete_of_dataset(self, dataset_id: int) -> None:
        self.model.query.filter(self.model.dataset_id == dataset_id).delete(
            synchronize_session=False
        )


class DSMetaDataRepository(BaseRepository):
    def __init__(self):
        super().__init__(DSMetaData)

    def filter_by_doi(self, doi: str) -> Optional[DSMetaData]:
        return self.model.query.filter_by(dataset_doi=doi).first()


class DSViewRecordRepository(BaseRepository):
    def __init__(self):
        super().__init__(DSViewRecord)

    def the_record_exists(
        self, dataset: DataSet, user_cookie: str, user_id: Optional[int]
    ):
        return self.model.query.filter_by(
            user_id=user_id,
            dataset_id=dataset.id,
            view_cookie=user_cookie,
        ).first()

    def create_new_record(
        self, dataset: DataSet, user_cookie: str, user_id: Optional[int]
    ) -> DSViewRecord:
        return self.create(
            user_id=user_id,
            dataset_id=dataset.id,
            view_date=datetime.now(pytz.utc),
            view_cookie=user_cookie,
        )

    def delete_of_dataset(self, dataset_id: int) -> None:
        self.model.query.filter(self.model.dataset_id == dataset_id).delete(
            synchronize_session=False
        )


def _has_identifier():
    """Whether a dataset has its identifier (DataSet.is_synchronized): a DOI,
    or one of the hub's own (local_publication's), as SQL. "Synchronized"
    in the names below, from when the only identifier was Zenodo's DOI."""
    return or_(DSMetaData.dataset_doi.isnot(None), DataSet.pid.isnot(None))


class DataSetRepository(BaseRepository):
    def __init__(self):
        super().__init__(DataSet)

    def paginate(self, page: int, per_page: int):
        return self.model.query.paginate(page=page, per_page=per_page, error_out=False)

    def paginate_matching(self, clause, page: int, per_page: int):
        """Those ``clause`` keeps (DatasetAccessPolicy's), a page at a time."""
        return (
            self.model.query.filter(clause)
            .order_by(self.model.id)
            .paginate(page=page, per_page=per_page, error_out=False)
        )

    def paginate_unpublished_of(self, user_id: int, page: int, per_page: int):
        """An account's datasets that are neither public nor withdrawn, the
        newest first."""
        return (
            self.model.query.filter(
                self.model.user_id == user_id,
                self.model.status.notin_(
                    [*PUBLIC_STATUSES, DatasetStatus.WITHDRAWN.value]
                ),
            )
            .order_by(self.model.created_at.desc(), self.model.id.desc())
            .paginate(page=page, per_page=per_page, error_out=False)
        )

    def get_by_pid(self, pid: str, scheme: str) -> Optional[DataSet]:
        return self.model.query.filter_by(pid=pid, pid_scheme=scheme).first()

    def get_by_public_id(self, public_id: str) -> Optional[DataSet]:
        return self.model.query.filter_by(public_id=public_id).first()

    def is_synchronized(self, dataset_id: int) -> bool:
        dataset = (
            self.model.query.join(DSMetaData)
            .filter(self.model.id == dataset_id)
            .first()
        )
        return bool(dataset and dataset.is_synchronized())

    def get_by_concept_doi(self, concept_doi: str) -> Optional[DataSet]:
        """Any dataset carrying this concept DOI, oldest version first.

        One member is enough to walk the lineage, and taking the oldest keeps
        the answer stable when only some versions store the value.
        """
        if not concept_doi:
            return None
        return (
            self.model.query.join(DSMetaData)
            .filter(DSMetaData.dataset_concept_doi == concept_doi)
            .order_by(self.model.dataset_version.asc(), self.model.id.asc())
            .first()
        )

    def _exclude_superseded(self, query):
        """Keep only the latest version of each lineage.

        A dataset is superseded when a newer version with an identifier
        points at it via dataset_origin_id. A version draft (DL-4) does not
        supersede the published version it comes from until it is
        published itself: until then both are listed, the published one
        with the published, the draft with the drafts.
        """
        newer = DataSet.__table__.alias("newer")
        newer_meta = DSMetaData.__table__.alias("newer_meta")
        superseded = (
            select(newer.c.dataset_origin_id)
            .select_from(
                newer.join(newer_meta, newer_meta.c.id == newer.c.ds_meta_data_id)
            )
            .where(
                newer.c.dataset_origin_id.isnot(None),
                or_(newer_meta.c.dataset_doi.isnot(None), newer.c.pid.isnot(None)),
            )
        )
        return query.filter(DataSet.id.notin_(superseded))

    def get_synchronized_datasets_by_user(self, current_user_id: int) -> List[DataSet]:
        query = self.model.query.join(DSMetaData).filter(
            DataSet.user_id == current_user_id, _has_identifier()
        )
        return (
            self._exclude_superseded(query).order_by(self.model.created_at.desc()).all()
        )

    def count_synchronized_datasets(self) -> int:
        """How many datasets are public."""
        return self.model.query.filter(DatasetAccessPolicy.listed_clause()).count()

    def get_unsynchronized_datasets_by_user(
        self, current_user_id: int
    ) -> List[DataSet]:
        query = self.model.query.join(DSMetaData).filter(
            DataSet.user_id == current_user_id, ~_has_identifier()
        )
        return (
            self._exclude_superseded(query).order_by(self.model.created_at.desc()).all()
        )

    def listed(self) -> List[DataSet]:
        """Every public dataset its owner has not hidden."""
        return (
            self.model.query.filter(DatasetAccessPolicy.listed_clause())
            .order_by(self.model.id)
            .all()
        )

    def first_versions(self) -> List[DataSet]:
        """The dataset each lineage starts from."""
        return self.model.query.filter(self.model.dataset_origin_id.is_(None)).all()

    def newest(self, limit: int = 5) -> List[DataSet]:
        """The public datasets, the newest first (DATASET_HOME_ORDER newest)."""
        return (
            self.model.query.filter(DatasetAccessPolicy.listed_clause())
            .order_by(desc(self.model.created_at), desc(self.model.id))
            .limit(limit)
            .all()
        )

    def most_items(self, limit: int = 5) -> List[DataSet]:
        """The public datasets that hold the most items, then the newest
        (DATASET_HOME_ORDER items)."""
        return (
            self.model.query.filter(DatasetAccessPolicy.listed_clause())
            .order_by(self.model.feature_model_count.desc())
            .order_by(desc(self.model.created_at))
            .limit(limit)
            .all()
        )

    # ── Read again and locked, until the transaction ends ────────────────

    def get_locked(self, dataset_id: int) -> DataSet:
        return (
            self.model.query.filter_by(id=dataset_id)
            .with_for_update()
            .populate_existing()
            .one()
        )

    def get_all_locked(self, ids: List[int]) -> List[DataSet]:
        """The versions ``ids`` of a lineage, the oldest first."""
        return (
            self.model.query.filter(self.model.id.in_(ids))
            .order_by(self.model.dataset_version, self.model.id)
            .populate_existing()
            .with_for_update()
            .all()
        )

    # ── Publications ─────────────────────────────────────────────────────

    def claim_publication(
        self, dataset_id: int, provider: str, statuses: List[str], now: datetime
    ) -> bool:
        """Move a dataset to publishing if it is still in one of ``statuses``,
        in one UPDATE: of two at once, only one is told it did."""
        claimed = self.session.execute(
            update(DataSet)
            .where(DataSet.id == dataset_id, DataSet.status.in_(statuses))
            .values(
                status=DatasetStatus.PUBLISHING.value,
                provider=provider,
                publication_error=None,
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        ).rowcount
        return claimed == 1

    def count_publishing_of(self, user_id: int) -> int:
        return self.model.query.filter(
            self.model.user_id == user_id,
            self.model.status == DatasetStatus.PUBLISHING.value,
        ).count()

    def in_status(self, status: DatasetStatus) -> List[DataSet]:
        return (
            self.model.query.filter(self.model.status == status.value)
            .order_by(self.model.id)
            .all()
        )

    def unsettled(self, stuck_since: datetime) -> List[DataSet]:
        """Those publishing without a change since ``stuck_since``, and those
        that failed and still hold a record at their provider."""
        return (
            self.model.query.filter(
                or_(
                    and_(
                        self.model.status == DatasetStatus.PUBLISHING.value,
                        self.model.updated_at < stuck_since,
                    ),
                    and_(
                        self.model.status == DatasetStatus.FAILED.value,
                        self.model.publisher_record_id.isnot(None),
                    ),
                )
            )
            .order_by(self.model.id)
            .all()
        )

    def published_without_concept(self, pid_scheme: str) -> List[DataSet]:
        """Those published with a record whose concept DOI is not known."""
        return (
            self.model.query.join(DSMetaData)
            .filter(
                self.model.status.in_(PUBLIC_STATUSES),
                self.model.pid_scheme == pid_scheme,
                self.model.publisher_record_id.isnot(None),
                DSMetaData.dataset_concept_doi.is_(None),
            )
            .order_by(self.model.id)
            .all()
        )


class DOIMappingRepository(BaseRepository):
    def __init__(self):
        super().__init__(DOIMapping)

    def get_new_doi(self, old_doi: str) -> str:
        return self.model.query.filter_by(dataset_doi_old=old_doi).first()


class IdempotencyKeyRepository(BaseRepository):
    def __init__(self):
        super().__init__(IdempotencyKey)

    def delete_older_than(self, moment: datetime, user_id: int) -> None:
        self.model.query.filter(
            self.model.user_id == user_id, self.model.created_at < moment
        ).delete(synchronize_session=False)

    def get_fresh(self, user_id: int, key: str) -> IdempotencyKey:
        """The row of a key that is there, as the database has it now."""
        return (
            self.model.query.filter_by(user_id=user_id, key=key)
            .populate_existing()
            .one()
        )
