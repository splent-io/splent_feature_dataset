"""Who may read a dataset, and who may change it (DS-2).

One rule for every door: the dataset's pages and its download, the REST
API, the files of hubfile, the formats of uvl, the label of factlabel,
the search index of explore and the figures of statistics. Each kept its
own copy of it, reading "published" off the DOI, and hubfile's answered a
stranger with a 403 that told them the draft existed.

- A published dataset that is public or anonymous is everyone's to read.
- Anything else (a draft, a publication under way or failed, a dataset held
  for review) is its owner's and an administrator's. One that waits for
  review (submitted, approved) is also its reviewers' (policy.py: the
  accounts the hub's reviewer says review).
- A withdrawn dataset is an administrator's alone: its DOI answers with a
  tombstone (DL-2), for its owner too.
- Only the owner changes a dataset, and not while it is being published or
  once it is withdrawn, nor while it waits for review: what a reviewer
  approves is what is published. Its owner takes it back to a draft first.

- A hidden dataset (DatasetCommands.set_hidden) is read like any other, by
  whoever has its address, so that its DOI keeps leading to it. It is listed
  nowhere: public_clause says who may read, listed_clause what the listings,
  the rankings, the search and the exports show.

A caller that may not read a dataset is told it does not exist (404), so
its id gives nothing away.

The policy is registered on the framework's file access for the files this
feature owns (``splent_feature_dataset``), and as the DatasetAccessPolicy
service, which the features stacked on top ask through the service locator.
"""

from flask import abort
from flask_login import current_user
from sqlalchemy import and_, or_, true

from splent_io.splent_feature_dataset.models import (
    DataSet,
    DatasetStatus,
    DatasetVisibility,
)
from splent_io.splent_feature_dataset.policy import may_review

#: The owner_feature the framework's file access knows this feature by.
FILE_ACCESS_OWNER = "splent_feature_dataset"

PUBLIC_STATUSES = (DatasetStatus.PUBLISHED.value, DatasetStatus.SYNC_PENDING.value)
PUBLIC_VISIBILITIES = (
    DatasetVisibility.PUBLIC.value,
    DatasetVisibility.ANONYMOUS.value,
)
# States in which nobody, its owner included, changes a dataset.
FROZEN_STATUSES = (
    DatasetStatus.SUBMITTED.value,
    DatasetStatus.APPROVED.value,
    DatasetStatus.PUBLISHING.value,
    DatasetStatus.WITHDRAWN.value,
)
# States in which the hub's reviewers read a dataset too (PB-8).
REVIEW_STATUSES = (DatasetStatus.SUBMITTED.value, DatasetStatus.APPROVED.value)

# The signed-in account, when the caller names none.
_CURRENT = object()


def _signed_in(user) -> bool:
    return user is not None and bool(getattr(user, "is_authenticated", False))


def _is_admin(user) -> bool:
    return _signed_in(user) and getattr(user, "role", None) == "admin"


class DatasetAccessPolicy:
    """Stateless: any instance answers for any dataset and any account.

    ``user`` is the signed-in account by default; the API passes the owner
    of its token, and None stands for a visitor.
    """

    @staticmethod
    def _user(user):
        return current_user if user is _CURRENT else user

    @staticmethod
    def is_public(dataset) -> bool:
        """Whether anyone at all may read ``dataset``."""
        return (
            dataset is not None
            and dataset.status in PUBLIC_STATUSES
            and dataset.visibility in PUBLIC_VISIBILITIES
        )

    @classmethod
    def is_listed(cls, dataset) -> bool:
        """Whether ``dataset`` is public and its owner has not hidden it."""
        return cls.is_public(dataset) and not dataset.is_hidden()

    def can_read(self, dataset, user=_CURRENT) -> bool:
        if dataset is None:
            return False
        if self.is_public(dataset):
            return True
        user = self._user(user)
        if not _signed_in(user):
            return False
        if _is_admin(user):
            return True
        if dataset.status == DatasetStatus.WITHDRAWN.value:
            return False
        if dataset.user_id == user.id:
            return True
        return dataset.status in REVIEW_STATUSES and may_review(user)

    def can_write(self, dataset, user=_CURRENT) -> bool:
        user = self._user(user)
        return (
            dataset is not None
            and _signed_in(user)
            and dataset.user_id == user.id
            and dataset.status not in FROZEN_STATUSES
        )

    def readable_or_404(self, dataset, user=_CURRENT):
        """``dataset``, or a 404 for a caller that may not read it."""
        if not self.can_read(dataset, user):
            abort(404)
        return dataset

    def writable_or_abort(self, dataset, user=_CURRENT):
        """``dataset``, a 404 for a caller that may not even read it, or a
        403 for one that may read it but not change it."""
        self.readable_or_404(dataset, user)
        if not self.can_write(dataset, user):
            abort(403)
        return dataset

    def readable_versions(self, dataset, user=_CURRENT) -> list:
        """The versions of ``dataset``'s lineage ``user`` may read, oldest
        first: a version draft is its owner's (DL-4)."""
        return [
            version
            for version in dataset.all_versions()
            if self.can_read(version, user)
        ]

    def by_doi_or_abort(self, doi: str, user=_CURRENT):
        """The dataset ``doi`` names, for the routes that take a DOI (the
        file pages and raw files of hubfile, the QR and the BibTeX here).

        Metadata a deletion left behind answers for no dataset, and read
        through, it was a 500 (DL-2): every lookup by DOI checks that the
        dataset is there. A withdrawn one answers 410, or 451 when the law
        took it down; its landing page draws the tombstone instead.
        """
        from splent_io.splent_feature_dataset.services import DataSetService

        dataset = DataSetService().find_by_doi(doi)
        if dataset is None:
            abort(404, description="Dataset not found for the given DOI.")
        if dataset.status == DatasetStatus.WITHDRAWN.value:
            abort(451 if dataset.is_legally_withdrawn() else 410)
        return self.readable_or_404(dataset, user)

    # ── The same rule, as SQL ────────────────────────────────────────────

    @staticmethod
    def public_clause():
        """A filter on ``datasets`` keeping what anyone may read."""
        return and_(
            DataSet.status.in_(PUBLIC_STATUSES),
            DataSet.visibility.in_(PUBLIC_VISIBILITIES),
        )

    @classmethod
    def listed_clause(cls):
        """A filter on ``datasets`` keeping what the listings, the rankings,
        the search and the exports show: public and not hidden."""
        return and_(cls.public_clause(), DataSet.hidden_at.is_(None))

    def not_hidden_clause(self, user=_CURRENT):
        """A filter on ``datasets`` leaving out what is hidden from ``user``:
        a list of what they may read still shows them their own."""
        user = self._user(user)
        if _signed_in(user):
            return or_(DataSet.hidden_at.is_(None), DataSet.user_id == user.id)
        return DataSet.hidden_at.is_(None)

    def readable_clause(self, user=_CURRENT):
        """A filter on ``datasets`` keeping what ``user`` may read."""
        user = self._user(user)
        if _is_admin(user):
            return true()
        if not _signed_in(user):
            return self.public_clause()
        clause = or_(
            self.public_clause(),
            and_(
                DataSet.user_id == user.id,
                DataSet.status != DatasetStatus.WITHDRAWN.value,
            ),
        )
        if may_review(user):
            clause = or_(clause, DataSet.status.in_(REVIEW_STATUSES))
        return clause

    # ── The framework's file access ──────────────────────────────────────

    def resolve(self, item, user) -> bool:
        """The resolver registered on splent_framework's file access.

        ``item`` is a dataset, anything that knows its dataset (a hubfile),
        or a stored file whose ``owner_ref`` is "dataset:<id>".
        """
        return self.can_read(self._dataset_of(item), user)

    @staticmethod
    def _dataset_of(item):
        if isinstance(item, DataSet):
            return item
        dataset = getattr(item, "dataset", None)
        if isinstance(dataset, DataSet):
            return dataset
        kind, _, ref = str(getattr(item, "owner_ref", "") or "").partition(":")
        if kind == "dataset" and ref.isdigit():
            # Imported when it is needed: repositories.py imports this module.
            from splent_io.splent_feature_dataset.repositories import (
                DataSetRepository,
            )

            return DataSetRepository().get_by_id(int(ref))
        return None
