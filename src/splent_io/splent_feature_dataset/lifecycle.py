"""The life of a dataset (DL-1): its states, and the one place that moves a
dataset from one to another.

Whether a dataset was published used to be read off its DOI, so a DOI wiped
by an edit turned a public record back into a draft, and nothing could say
that a publication was under way, had failed or had been taken down. The
state is now a column of its own (models.DatasetStatus), and every change
of it goes through DatasetLifecycle, which refuses the moves the table
below does not list.

    draft ─────────────► publishing ──► published ◄──► sync_pending
      │  ▲                ▲   │             │               │
      ▼  │                │   ▼             └──► withdrawn ◄┘
    submitted ─► approved ┘  failed ──► publishing (a retry)
      ▲                        │
      └────────────────────────┘ (a retry sent to review)

submitted and approved are the states of a hub that reviews what it
publishes (PB-8, D4: policy.py). A publication its policy sends to review
is submitted; a reviewer approves it, or rejects it back to a draft, and
its owner may take it back to a draft too. An approved dataset is then
published like any other, and nothing else enters approved.

The lifecycle changes the dataset and leaves the commit to its caller, so a
publication commits each step where the provider's answer requires it. The
one move it commits itself is claim_publication's, which has to be atomic.
"""

from datetime import datetime

import pytz
from sqlalchemy import update

from splent_io.splent_feature_dataset.errors import DatasetStateError
from splent_io.splent_feature_dataset.models import (
    DOI_SCHEME as DOI,
)
from splent_io.splent_feature_dataset.models import (
    DataSet,
    DatasetStatus,
    DatasetVisibility,
    WithdrawalReason,
)

S = DatasetStatus

TRANSITIONS = {
    S.DRAFT: {S.SUBMITTED, S.PUBLISHING},
    S.SUBMITTED: {S.APPROVED, S.DRAFT},
    S.APPROVED: {S.PUBLISHING, S.DRAFT},
    S.PUBLISHING: {S.PUBLISHED, S.FAILED},
    S.FAILED: {S.PUBLISHING, S.SUBMITTED},
    S.PUBLISHED: {S.SYNC_PENDING, S.WITHDRAWN},
    S.SYNC_PENDING: {S.PUBLISHED, S.WITHDRAWN},
    S.WITHDRAWN: set(),
}

# The states in which the dataset is not public yet, and its type and
# anonymity may still change (DS-4).
UNPUBLISHED = frozenset({S.DRAFT, S.SUBMITTED, S.APPROVED, S.FAILED})

# The states from which a publication may start.
PUBLISHABLE = frozenset({S.DRAFT, S.APPROVED, S.FAILED})

# The states of a dataset that is public, its metadata at its provider or
# on the way there.
PUBLIC = frozenset({S.PUBLISHED, S.SYNC_PENDING})

# The states from which a publication is sent to review.
SUBMITTABLE = frozenset({S.DRAFT, S.FAILED})

# The states of a dataset a reviewer has before it (PB-8): what it reads.
UNDER_REVIEW = frozenset({S.SUBMITTED, S.APPROVED})


def _now():
    return datetime.now(pytz.utc)


class DatasetLifecycle:
    """Every move of a dataset's state and visibility.

    Stateless: the dataset carries its state, so any instance answers for
    any dataset.
    """

    @staticmethod
    def can_transition(current: DatasetStatus, target: DatasetStatus) -> bool:
        return target in TRANSITIONS.get(current, set())

    def transition(self, dataset: DataSet, target: DatasetStatus) -> None:
        """Move ``dataset`` to ``target``, or refuse with DatasetStateError."""
        current = dataset.get_status()
        if not self.can_transition(current, target):
            raise DatasetStateError(
                f"A dataset that is {current.value.replace('_', ' ')} cannot "
                f"become {target.value.replace('_', ' ')}."
            )
        dataset.status = target.value
        dataset.updated_at = _now()

    # ── Publication ──────────────────────────────────────────────────────

    def start_publication(self, dataset: DataSet) -> None:
        """A publisher is about to mint its record. Refused for a dataset that
        is published, being published or withdrawn, so a second request
        cannot mint a second DOI for it."""
        if dataset.get_status() not in PUBLISHABLE:
            raise DatasetStateError(
                "This dataset cannot be published: it is "
                f"{dataset.get_status().value.replace('_', ' ')}."
            )
        self.transition(dataset, S.PUBLISHING)

    def claim_publication(self, dataset: DataSet, session, provider: str) -> None:
        """Move ``dataset`` to publishing for ``provider``, in one UPDATE
        that only matches while it is still in a state a publication starts
        from, and commit it.

        Of two requests that publish the same draft at once, one claims it
        and the other is refused with DatasetStateError, so no dataset is
        ever minted twice (PB-1). The commit is what lets a background run,
        with a session of its own, see the claim.
        """
        current = dataset.get_status()
        if current not in PUBLISHABLE:
            raise DatasetStateError(
                f"This dataset cannot be published: it is {current.value.replace('_', ' ')}."
            )
        claimed = session.execute(
            update(DataSet)
            .where(
                DataSet.id == dataset.id,
                DataSet.status.in_([state.value for state in PUBLISHABLE]),
            )
            .values(
                status=S.PUBLISHING.value,
                provider=provider,
                publication_error=None,
                updated_at=_now(),
            )
            .execution_options(synchronize_session=False)
        ).rowcount
        session.commit()
        session.refresh(dataset)
        if claimed != 1:
            raise DatasetStateError(
                "This dataset is being published already: another request "
                "claimed it first."
            )

    @staticmethod
    def record_deposition(dataset: DataSet, record_id, provider=None) -> None:
        """Where the provider keeps the record, written as soon as it is
        known: the one handle that ties the dataset to it if what follows
        fails. ``provider`` is the DepositionProvider (publication.py); a
        caller from before the providers passes Zenodo's deposition id
        alone. ds_meta_data.deposition_id keeps the id when the provider
        says it is a number."""
        dataset.publisher_record_id = str(record_id) if record_id else None
        if provider is None:
            dataset.ds_meta_data.deposition_id = record_id
            return
        dataset.provider = provider.name
        dataset.ds_meta_data.deposition_id = (
            provider.deposition_id(str(record_id)) if record_id else None
        )

    @staticmethod
    def forget_record(dataset: DataSet) -> None:
        """The draft at the provider was deleted (PB-3): nothing ties the
        dataset to it any more, and a new publication opens another."""
        dataset.publisher_record_id = None
        dataset.ds_meta_data.deposition_id = None

    def publication_succeeded(self, dataset: DataSet, record) -> None:
        """``record`` is the published Record (publication.py), or the DOI
        a caller from before the providers passes."""
        pid = record if isinstance(record, str) else record.pid
        scheme = DOI if isinstance(record, str) else (record.pid_scheme or DOI)
        self.transition(dataset, S.PUBLISHED)
        dataset.pid, dataset.pid_scheme = pid, scheme
        # The DOI is also where the /doi landings and API v1 read it. An
        # identifier of the hub's own is no DOI, and stays out of there.
        if scheme == DOI:
            dataset.ds_meta_data.dataset_doi = pid
        dataset.ds_meta_data.metadata_synced = True
        dataset.published_at = dataset.published_at or _now()
        dataset.publication_error = None

    def publication_failed(self, dataset: DataSet, error: dict | None = None) -> None:
        """A publication that stopped half way, and why (``error``, as
        DataSet.publication_error keeps it). Only from publishing: a
        failure of anything else leaves the state as it was."""
        if dataset.get_status() is S.PUBLISHING:
            self.transition(dataset, S.FAILED)
            if error is not None:
                dataset.publication_error = {**error, "at": _now().isoformat()}

    # ── Review (PB-8) ────────────────────────────────────────────────────

    def submit(self, dataset: DataSet) -> None:
        """Send ``dataset`` to review instead of publishing it: the policy
        of the hub says a reviewer looks first (policy.py)."""
        if dataset.get_status() not in SUBMITTABLE:
            raise DatasetStateError(
                "This dataset cannot be sent for review: it is "
                f"{dataset.get_status().value.replace('_', ' ')}."
            )
        self.transition(dataset, S.SUBMITTED)
        dataset.publication_error = None

    def approve(self, dataset: DataSet) -> None:
        """A reviewer approved ``dataset``: it is published as it stands."""
        if dataset.get_status() is not S.SUBMITTED:
            raise DatasetStateError(
                "Only a dataset sent for review is approved; this one is "
                f"{dataset.get_status().value.replace('_', ' ')}."
            )
        self.transition(dataset, S.APPROVED)

    def back_to_draft(self, dataset: DataSet) -> None:
        """A reviewer rejected ``dataset``, or its owner took it back: a
        draft again, which its owner changes and sends again."""
        if dataset.get_status() not in UNDER_REVIEW:
            raise DatasetStateError(
                "Only a dataset under review goes back to a draft; this one is "
                f"{dataset.get_status().value.replace('_', ' ')}."
            )
        self.transition(dataset, S.DRAFT)

    # ── The metadata of a published dataset ──────────────────────────────

    def metadata_out_of_sync(self, dataset: DataSet) -> None:
        """Changed here, not yet at the publisher."""
        if dataset.get_status() is S.PUBLISHED:
            self.transition(dataset, S.SYNC_PENDING)
        dataset.ds_meta_data.metadata_synced = False

    def metadata_in_sync(self, dataset: DataSet) -> None:
        if dataset.get_status() is S.SYNC_PENDING:
            self.transition(dataset, S.PUBLISHED)
        dataset.ds_meta_data.metadata_synced = True

    # ── Withdrawal (DL-2) ────────────────────────────────────────────────

    def withdraw(
        self,
        dataset: DataSet,
        reason: WithdrawalReason,
        note: str | None = None,
        actor=None,
    ) -> None:
        if not dataset.is_published():
            raise DatasetStateError(
                "Only a published dataset is withdrawn; a draft is deleted."
            )
        self.transition(dataset, S.WITHDRAWN)
        dataset.withdrawn_at = _now()
        dataset.withdrawal_reason = WithdrawalReason(reason).value
        dataset.withdrawal_note = (note or "").strip()[:500] or None
        dataset.withdrawn_by_id = getattr(actor, "id", None)

    # ── Visibility (DS-3, DS-4) ──────────────────────────────────────────

    def set_visibility(
        self,
        dataset: DataSet,
        visibility: DatasetVisibility,
        confirmed: bool = False,
    ) -> bool:
        """Change who the dataset names, and say whether it changed.

        Only before publication: a published record credits its authors, or
        nobody, for good (DS-4). An anonymous dataset becomes a named one
        only when the request says it knows it does (``confirmed``): its
        authors are then shown everywhere (DS-3).
        """
        visibility = DatasetVisibility(visibility)
        current = dataset.get_visibility()
        if visibility is current:
            return False
        if dataset.get_status() not in UNPUBLISHED:
            raise DatasetStateError(
                "A published dataset keeps the authorship it was published "
                "with: its anonymity cannot change."
            )
        if current is DatasetVisibility.ANONYMOUS and not confirmed:
            raise DatasetStateError(
                "This dataset is anonymous. Naming its authors shows them on "
                "its page and in every record of it: confirm that you want "
                "to name them."
            )
        meta = dataset.ds_meta_data
        # The authors of an anonymous dataset are kept apart, where no
        # output reads them, and come back when it names them (DS-3).
        if visibility is DatasetVisibility.ANONYMOUS:
            meta.conceal_authors()
        elif current is DatasetVisibility.ANONYMOUS:
            meta.reveal_authors()
        dataset.visibility = visibility.value
        meta.dataset_anonymous = visibility is DatasetVisibility.ANONYMOUS
        dataset.updated_at = _now()
        return True
