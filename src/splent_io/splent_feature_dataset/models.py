from datetime import datetime
from enum import Enum
from typing import List
from urllib.parse import urlsplit

import pytz
from flask import request
from flask_login import current_user
from sqlalchemy import Boolean
from sqlalchemy import Enum as SQLAlchemyEnum
from sqlalchemy import UniqueConstraint, event, select
from sqlalchemy import inspect as sa_inspect

from splent_framework.db import db


class PublicationType(Enum):
    ANNOTATION_COLLECTION = "annotationcollection"
    BOOK = "book"
    BOOK_SECTION = "section"
    CONFERENCE_PAPER = "conferencepaper"
    DATA_MANAGEMENT_PLAN = "datamanagementplan"
    JOURNAL_ARTICLE = "article"
    PATENT = "patent"
    PREPRINT = "preprint"
    PROJECT_DELIVERABLE = "deliverable"
    PROJECT_MILESTONE = "milestone"
    PROPOSAL = "proposal"
    REPORT = "report"
    SOFTWARE_DOCUMENTATION = "softwaredocumentation"
    TAXONOMIC_TREATMENT = "taxonomictreatment"
    TECHNICAL_NOTE = "technicalnote"
    THESIS = "thesis"
    WORKING_PAPER = "workingpaper"
    OTHER = "other"


PUBLICATION_TYPE_LABELS = {
    PublicationType.ANNOTATION_COLLECTION: "Annotation Collection",
    PublicationType.BOOK: "Book",
    PublicationType.BOOK_SECTION: "Book Section",
    PublicationType.CONFERENCE_PAPER: "Conference Paper",
    PublicationType.DATA_MANAGEMENT_PLAN: "Data Management Plan",
    PublicationType.JOURNAL_ARTICLE: "Journal Article",
    PublicationType.PATENT: "Patent",
    PublicationType.PREPRINT: "Preprint",
    PublicationType.PROJECT_DELIVERABLE: "Project Deliverable",
    PublicationType.PROJECT_MILESTONE: "Project Milestone",
    PublicationType.PROPOSAL: "Proposal",
    PublicationType.REPORT: "Report",
    PublicationType.SOFTWARE_DOCUMENTATION: "Software Documentation",
    PublicationType.TAXONOMIC_TREATMENT: "Taxonomic Treatment",
    PublicationType.TECHNICAL_NOTE: "Technical Note",
    PublicationType.THESIS: "Thesis",
    PublicationType.WORKING_PAPER: "Working Paper",
    PublicationType.OTHER: "Other",
}


class DatasetStatus(str, Enum):
    """Where a dataset is in its life (DL-1). lifecycle.py says which moves
    are allowed, and makes them."""

    DRAFT = "draft"
    # Sent to curation, and accepted there: the states of a hub that reviews
    # what it publishes (D4). Nothing enters them until curation exists.
    SUBMITTED = "submitted"
    APPROVED = "approved"
    # Its publisher is minting the record: neither a draft any more, nor
    # public yet.
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    # Published, with metadata changes the publisher has not taken yet.
    SYNC_PENDING = "sync_pending"
    # A publication that did not finish. It can be tried again.
    FAILED = "failed"
    # Published once, and taken down: its DOI answers with a tombstone.
    WITHDRAWN = "withdrawn"


class DatasetVisibility(str, Enum):
    """Who a dataset names (DL-1, DS-3)."""

    PUBLIC = "public"
    # Nobody: the authors are kept apart, and no output names them.
    ANONYMOUS = "anonymous"
    # Held back until a curator has looked at it (D4).
    RESTRICTED_PENDING_REVIEW = "restricted_pending_review"


class WithdrawalReason(str, Enum):
    """Why a published dataset was withdrawn, as the tombstone says it."""

    AUTHOR_REQUEST = "author_request"
    DUPLICATE = "duplicate"
    WRONG_ATTRIBUTION = "wrong_attribution"
    SPAM = "spam"
    MALWARE = "malware"
    # The two the law decides: the tombstone answers 451 for them.
    COPYRIGHT = "copyright"
    PERSONAL_DATA = "personal_data"
    OTHER = "other"


LEGAL_WITHDRAWAL_REASONS = frozenset(
    {WithdrawalReason.COPYRIGHT, WithdrawalReason.PERSONAL_DATA}
)

WITHDRAWAL_REASON_LABELS = {
    WithdrawalReason.AUTHOR_REQUEST: "Withdrawn at the request of its authors",
    WithdrawalReason.DUPLICATE: "Withdrawn as a duplicate of another record",
    WithdrawalReason.WRONG_ATTRIBUTION: "Withdrawn because it credited the wrong authors",
    WithdrawalReason.SPAM: "Withdrawn as spam",
    WithdrawalReason.MALWARE: "Withdrawn because it carried harmful content",
    WithdrawalReason.COPYRIGHT: "Withdrawn on a copyright claim",
    WithdrawalReason.PERSONAL_DATA: "Withdrawn because it held personal data",
    WithdrawalReason.OTHER: "Withdrawn",
}


def public_authors(dataset) -> list:
    """The authors of ``dataset`` that may be shown: none when it is anonymous.

    Every output that names authors reads them here, so an anonymous dataset
    is anonymous everywhere at once (DS-3), and not only on the pages that
    remembered to check.
    """
    meta = getattr(dataset, "ds_meta_data", None)
    if meta is None or getattr(meta, "dataset_anonymous", False):
        return []
    if getattr(dataset, "visibility", None) == DatasetVisibility.ANONYMOUS.value:
        return []
    return list(meta.authors or [])


class Author(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    affiliation = db.Column(db.String(120))
    orcid = db.Column(db.String(19))
    ds_meta_data_id = db.Column(db.Integer, db.ForeignKey("ds_meta_data.id"))

    def to_dict(self):
        return {"name": self.name, "affiliation": self.affiliation, "orcid": self.orcid}


class DSMetrics(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    number_of_models = db.Column(db.Integer)
    number_of_features = db.Column(db.Integer)

    def __repr__(self):
        return f"DSMetrics<models={self.number_of_models}, features={self.number_of_features}>"


class DSMetaData(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    deposition_id = db.Column(db.Integer)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False)
    publication_type = db.Column(SQLAlchemyEnum(PublicationType))
    publication_doi = db.Column(db.String(120))
    dataset_doi = db.Column(db.String(120))
    # Zenodo's "conceptdoi": the permanent identifier of the whole version
    # lineage, which always resolves to its newest version. Every version of a
    # dataset shares it. Nullable: records published before this column existed,
    # and depositions for which Zenodo returns no conceptdoi, keep it empty.
    dataset_concept_doi = db.Column(db.String(120), index=True)
    # Provenance for records created through the API. The author credit an API
    # client sends is a claim about someone else, so the account whose key made
    # the claim is recorded here and surfaced in the Zenodo metadata. Ownership
    # can be transferred later, which is why user_id on the dataset is not a
    # substitute. NULL for everything created through the web interface.
    api_publisher_user_id = db.Column(
        db.Integer, db.ForeignKey("user.id"), nullable=True
    )
    api_publisher = db.relationship("User", foreign_keys=[api_publisher_user_id])
    tags = db.Column(db.String(120))
    ds_metrics_id = db.Column(db.Integer, db.ForeignKey("ds_metrics.id"))
    ds_metrics = db.relationship(
        "DSMetrics", uselist=False, backref="ds_meta_data", cascade="all, delete"
    )
    authors = db.relationship(
        "Author", backref="ds_meta_data", lazy=True, cascade="all, delete"
    )
    dataset_anonymous = db.Column(Boolean, default=False)
    # Who really wrote an anonymous dataset (DS-3): name, affiliation and
    # ORCID of each author, as Author.to_dict() gives them. Its authors are
    # kept here and not as Author rows, so no output can name them, whether
    # or not it remembers to check the anonymity; naming them (with the
    # confirmation the lifecycle asks for) moves them back.
    private_authors = db.Column(db.JSON)
    metadata_synced = db.Column(Boolean, nullable=False, default=True)

    def conceal_authors(self) -> None:
        """Move the authors to the private authorship."""
        concealed = list(self.private_authors or [])
        for author in list(self.authors):
            concealed.append(author.to_dict())
            self.authors.remove(author)
            if sa_inspect(author).persistent:
                db.session.delete(author)
        self.private_authors = concealed or None

    def reveal_authors(self) -> None:
        """Move the private authorship back to the authors."""
        for entry in self.private_authors or []:
            self.authors.append(
                Author(
                    name=entry.get("name"),
                    affiliation=entry.get("affiliation") or None,
                    orcid=entry.get("orcid") or None,
                )
            )
        self.private_authors = None


class DataSet(db.Model):
    __tablename__ = "datasets"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    ds_meta_data_id = db.Column(
        db.Integer, db.ForeignKey("ds_meta_data.id"), nullable=False
    )
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(pytz.utc)
    )
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(pytz.utc),
        onupdate=lambda: datetime.now(pytz.utc),
    )

    # The lifecycle (DL-1). lifecycle.py is the one place that moves a
    # dataset from one state to another; a row inserted without them (a
    # seeder, another feature's test) takes the ones its metadata implies,
    # the rule the migration applied to the rows already there (see
    # _state_from_metadata below).
    status = db.Column(
        db.String(20),
        nullable=False,
        default=DatasetStatus.DRAFT.value,
        server_default=DatasetStatus.DRAFT.value,
        index=True,
    )
    visibility = db.Column(
        db.String(32),
        nullable=False,
        default=DatasetVisibility.PUBLIC.value,
        server_default=DatasetVisibility.PUBLIC.value,
    )
    # The record at the provider that publishes it (publication.py): which
    # provider, and its record there, written as soon as the provider opens
    # it. ds_meta_data.deposition_id keeps the record id too when it is a
    # number (zenodo's), for what reads it there (API v1, the rows of
    # uvlhub 2.12).
    provider = db.Column(db.String(32))
    publisher_record_id = db.Column(db.String(255))
    # The identifier it was published under, neutral (F5-3): a DOI
    # (pid_scheme "doi", also in ds_meta_data.dataset_doi, which the /doi
    # landings and API v1 read), or the hub's own (local_publication's).
    pid = db.Column(db.String(255), index=True)
    pid_scheme = db.Column(db.String(16))
    published_at = db.Column(db.DateTime)
    # Why the last publication did not end, for its owner and the
    # reconciliation: {"code", "message", "status", "retry_after", "at",
    # "minted"}, minted being None when the provider may have minted the
    # record and could not say. Empty once it is published.
    publication_error = db.Column(db.JSON)
    # Set when it is withdrawn (DL-2): when, why, by whom, and the note the
    # tombstone shows.
    withdrawn_at = db.Column(db.DateTime)
    withdrawal_reason = db.Column(db.String(32))
    withdrawal_note = db.Column(db.String(500))
    withdrawn_by_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "user.id", ondelete="SET NULL", name="fk_datasets_withdrawn_by_id_user"
        ),
        nullable=True,
    )

    ds_meta_data = db.relationship(
        "DSMetaData", backref=db.backref("dataset", uselist=False)
    )
    # auth's User does not know datasets, so the relationship (data_sets on
    # User, user on DataSet) is declared from this side. Deleting an account
    # never empties user_id: the drafts go first (signals.py), and the
    # database refuses to delete an account that still has published
    # datasets, naming the table, so the accounts screen can say why.
    user = db.relationship(
        "User",
        foreign_keys=[user_id],
        backref=db.backref("data_sets", lazy=True, passive_deletes="all"),
    )

    # Filled in by the features stacked on top: hubfile adds ``hubfiles`` (the
    # files of the dataset) and uvl ``feature_models`` (one per UVL model),
    # both as backrefs, so this model never imports them.

    # How many items the dataset holds, kept here, on the datasets table, by
    # the file type that counts them (uvl counts its UVL models, the name
    # uvlhub gave the column), and the home ranks by it (home.py).
    feature_model_count = db.Column(db.Integer, nullable=False, default=0)

    # Versioning / lineage: replacing a UVL on a published dataset creates a new
    # dataset (a new version) that points at the one it was derived from via
    # dataset_origin_id, so the history stays navigable (mirrors Zenodo's
    # concept-DOI version chain). Version 1 with origin=None is an original.
    dataset_version = db.Column(db.Integer, nullable=False, default=1)
    dataset_origin_id = db.Column(
        db.Integer, db.ForeignKey("datasets.id"), nullable=True
    )
    # A version with successors cannot be deleted (DL-2): the database
    # refuses it (InnoDB's foreign keys restrict by default), and
    # passive_deletes keeps the ORM from emptying the successors' origin
    # first, which turned version 2 into an original and broke the lineage.
    dataset_origin = db.relationship(
        "DataSet",
        remote_side=[id],
        backref=db.backref("dataset_versions", lazy=True, passive_deletes="all"),
    )

    def version_root(self) -> "DataSet":
        """Walk back up the lineage to the first version (origin=None)."""
        node = self
        seen = {node.id}
        while node.dataset_origin is not None and node.dataset_origin.id not in seen:
            node = node.dataset_origin
            seen.add(node.id)
        return node

    def all_versions(self) -> List["DataSet"]:
        """Return every version of this lineage, oldest first.

        The walk covers the whole tree hanging off the root, not just the first
        child of each node. Versioning a node that is already superseded is
        refused by the service layer, so new lineages stay linear, but rows
        created before that guard existed (or by direct DB writes) can have a
        node with several children. Following a single branch would silently
        drop versions, and every caller here answers a question that has to be
        exhaustive: which datasets move on a transfer, which rows get the
        concept DOI, and what the API reports as the full history.

        Ordering is deterministic: version number first, then id, which for a
        linear chain is exactly oldest to newest.
        """
        root = self.version_root()
        collected = {root.id: root}
        pending = [root]
        while pending:
            node = pending.pop()
            for child in node.dataset_versions:
                if child.id in collected:
                    continue
                collected[child.id] = child
                pending.append(child)
        return sorted(
            collected.values(),
            key=lambda version: (version.dataset_version or 1, version.id),
        )

    def has_versions(self) -> bool:
        return self.dataset_origin_id is not None or bool(self.dataset_versions)

    def is_superseded(self) -> bool:
        """True when another dataset already claims this one as its origin."""
        return bool(self.dataset_versions)

    def latest_version(self) -> "DataSet":
        """Return the newest version of this dataset's lineage.

        Published versions win over unpublished ones. A version with no DOI is
        useless as an answer to "where do I find the newest record", and an
        unpublished row inside a published lineage only ever happens when
        something went wrong, so it must never shadow a real Zenodo record.
        Nor does a withdrawn one, whose DOI answers with a tombstone.
        """
        versions = self.all_versions()
        published = [
            version
            for version in versions
            if version.ds_meta_data.dataset_doi
            and version.status != DatasetStatus.WITHDRAWN.value
        ]
        return (published or versions)[-1]

    def is_latest_version(self) -> bool:
        return self.latest_version().id == self.id

    def get_concept_doi(self) -> str | None:
        """Concept DOI of the lineage, falling back to any sibling version.

        Records published before the concept DOI was stored keep a NULL column,
        so a version that does know it answers for the whole chain.
        """
        own = self.ds_meta_data.dataset_concept_doi
        if own:
            return own
        for version in self.all_versions():
            if version.ds_meta_data.dataset_concept_doi:
                return version.ds_meta_data.dataset_concept_doi
        return None

    def name(self) -> str:
        return self.ds_meta_data.title

    def description(self) -> str:
        return self.ds_meta_data.description

    def files(self) -> List[any]:
        """The dataset's files (hubfile's backref), [] without the hubfile feature."""
        return list(getattr(self, "hubfiles", None) or [])

    def is_synchronized(self) -> bool:
        """Whether it has its identifier, a DOI or the hub's own: published,
        out of sync with its publisher, or withdrawn. Whether it may be
        shown is the access policy's question (access.py), not this one."""
        return bool(self.pid or (self.ds_meta_data and self.ds_meta_data.dataset_doi))

    def get_pid(self) -> str | None:
        """The identifier it was published under: its DOI, or the one its
        provider minted. None for a draft."""
        return (self.ds_meta_data and self.ds_meta_data.dataset_doi) or self.pid

    def has_doi(self) -> bool:
        return bool(self.ds_meta_data and self.ds_meta_data.dataset_doi)

    def identifier_label(self) -> str:
        """What the pages call its identifier: DOI, or ID for one that is
        the hub's own, which is no DOI (DL-15)."""
        return "DOI" if self.has_doi() else "ID"

    def get_status(self) -> DatasetStatus:
        return DatasetStatus(self.status or DatasetStatus.DRAFT.value)

    def get_visibility(self) -> DatasetVisibility:
        return DatasetVisibility(self.visibility or DatasetVisibility.PUBLIC.value)

    def is_published(self) -> bool:
        """Published, its metadata in step with its publisher or not."""
        return self.get_status() in (
            DatasetStatus.PUBLISHED,
            DatasetStatus.SYNC_PENDING,
        )

    def is_withdrawn(self) -> bool:
        return self.get_status() is DatasetStatus.WITHDRAWN

    def is_legally_withdrawn(self) -> bool:
        """Withdrawn for a reason the law decides: its tombstone is a 451."""
        return self.is_withdrawn() and (
            self.withdrawal_reason in {r.value for r in LEGAL_WITHDRAWAL_REASONS}
        )

    def withdrawal_label(self) -> str:
        try:
            return WITHDRAWAL_REASON_LABELS[WithdrawalReason(self.withdrawal_reason)]
        except ValueError:
            return "Withdrawn"

    def can_be_read_by(self, user) -> bool:
        """Whether ``user`` may read this dataset. The access policy's answer
        (DatasetAccessPolicy.can_read), kept here for the callers that ask
        the dataset."""
        from splent_io.splent_feature_dataset.access import DatasetAccessPolicy

        return DatasetAccessPolicy().can_read(self, user)

    def public_authors(self) -> list:
        """The authors every public output names: the page, the FAIR
        metadata, the citation, the API. None for an anonymous dataset."""
        return public_authors(self)

    def get_cleaned_publication_type(self) -> str | None:
        if not self.ds_meta_data.publication_type:
            return None
        return PUBLICATION_TYPE_LABELS.get(self.ds_meta_data.publication_type, None)

    def record_url(self) -> str | None:
        """The page of its record at the provider that published it
        (Zenodo's record), or None: a draft, or a provider without pages."""
        if not self.is_synchronized():
            return None
        from splent_io.splent_feature_dataset.fair_metadata import record_url

        return record_url(self)

    def get_zenodo_url(self) -> str | None:
        """The page of its record at its provider (record_url): the name
        the pages and the API have always called."""
        return self.record_url()

    def provider_label(self) -> str:
        """What the pages call the provider that publishes it."""
        from splent_io.splent_feature_dataset.publication import provider_label

        return provider_label(self.provider) or "Zenodo"

    def count_feature_models(self) -> int:
        return self.feature_model_count or 0

    def get_files_count(self) -> int:
        return len(self.files())

    def get_file_total_size(self) -> int:
        return sum(file.size for file in self.files())

    def get_file_total_size_for_human(self) -> str:
        from splent_io.splent_feature_dataset.services import SizeService

        return SizeService().get_human_readable_size(self.get_file_total_size())

    def get_uvlhub_doi(self) -> str:
        from splent_io.splent_feature_dataset.services import DataSetService

        return DataSetService().get_uvlhub_doi(self)

    def get_uvlhub_doi_path(self) -> str:
        doi = self.get_uvlhub_doi()
        # If "/doi" is present, return the substring starting there.
        idx = doi.find("/doi")
        if idx != -1:
            return doi[idx:]
        # The landing a provider of the hub's own identifiers names
        # (/records/<pid>/): its path.
        return urlsplit(doi).path or doi

    def is_anonymous(self) -> bool:
        return self.get_visibility() is DatasetVisibility.ANONYMOUS

    def is_metadata_synchronized(self) -> bool:
        return bool(self.ds_meta_data.metadata_synced)

    def get_publication(self) -> str | None:
        if not self.ds_meta_data.publication_type:
            return None
        return self.ds_meta_data.publication_type.name.replace("_", " ").title()

    def to_dict(self):
        return {
            "title": self.ds_meta_data.title,
            "id": self.id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "created_at_timestamp": int(self.created_at.timestamp()),
            "description": self.ds_meta_data.description,
            "authors": [author.to_dict() for author in self.public_authors()],
            "publication_type": self.get_cleaned_publication_type(),
            "publication_doi": self.ds_meta_data.publication_doi,
            "dataset_doi": self.ds_meta_data.dataset_doi,
            "dataset_concept_doi": self.ds_meta_data.dataset_concept_doi,
            "dataset_version": self.dataset_version,
            "dataset_origin_id": self.dataset_origin_id,
            "metadata_synced": self.ds_meta_data.metadata_synced,
            "tags": self.ds_meta_data.tags.split(",") if self.ds_meta_data.tags else [],
            "url": self.get_uvlhub_doi(),
            "download": f"{request.host_url.rstrip('/')}/dataset/download/{self.id}",
            "zenodo": self.get_zenodo_url(),
            "files": [file.to_dict() for file in self.files()],
            "files_count": self.get_files_count(),
            "total_size_in_bytes": self.get_file_total_size(),
            "total_size_in_human_format": self.get_file_total_size_for_human(),
            # Added in dataset 0.7.0, after the keys v1 always had: the
            # lifecycle, and the identifier whatever its scheme (F5-3).
            "status": self.get_status().value,
            "provider": self.provider,
            "pid": self.get_pid(),
            "pid_scheme": self.pid_scheme or ("doi" if self.has_doi() else None),
            "landing_url": self.get_uvlhub_doi() if self.is_synchronized() else None,
        }

    def get_zenodo_deposition(self) -> int:
        return self.ds_meta_data.deposition_id

    def get_zenodo_metadata(self):
        metadata = {
            "title": self.ds_meta_data.title,
            "description": self.ds_meta_data.description,
            "creators": [author.to_dict() for author in self.public_authors()],
            "upload_type": "publication",
            "tags": self.ds_meta_data.tags.split(",") if self.ds_meta_data.tags else [],
        }

        if self.ds_meta_data.publication_type:
            metadata["publication_type"] = self.ds_meta_data.publication_type.value

        return metadata

    def is_mine(self):
        if not current_user.is_authenticated:
            return False
        return self.user_id == current_user.id

    def is_deletable(self) -> bool:
        """Whether this dataset may be deleted: a draft always, whatever its
        age, and nothing that was ever published, whoever is asking
        (ownership is checked apart).

        Published datasets could be deleted within 30 days of their creation,
        and that left their DOI, permanent at the publisher, leading to a
        dataset that no longer existed (DL-2). They are withdrawn instead
        (DataSetService.withdraw), and their DOI answers with a tombstone.
        Nor does a dataset that is being published go, or a version others
        were made from: deleting it would break their lineage.
        """
        if self.is_synchronized() or self.dataset_versions:
            return False
        return self.get_status() in (
            DatasetStatus.DRAFT,
            DatasetStatus.SUBMITTED,
            DatasetStatus.APPROVED,
            DatasetStatus.FAILED,
        )

    def can_be_deleted_by(self, user) -> bool:
        """Whether `user` is allowed to delete this dataset right now."""
        if not user or not getattr(user, "is_authenticated", False):
            return False
        return self.user_id == user.id and self.is_deletable()

    def __repr__(self):
        return f"DataSet<{self.id}>"


class DatasetTransferStatus(Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    CANCELLED = "cancelled"


class DatasetTransferRequest(db.Model):
    """An offer to hand a dataset lineage over to another account.

    Ownership never moves without the receiving account saying yes. A dataset
    carries a permanent Zenodo DOI and shows up in its owner's public listings,
    so pushing one onto somebody unannounced would let any key holder plant a
    record under a name that cannot refuse it. The offer sits here until the
    recipient accepts or declines, or the sender cancels.
    """

    __tablename__ = "dataset_transfer_request"

    id = db.Column(db.Integer, primary_key=True)
    # ON DELETE CASCADE: an offer is meaningless without the dataset it offers.
    # Without it the constraint blocked every deletion of a dataset that had
    # ever been offered, including the admin cleanup command, with a bare
    # foreign key error and no way to proceed.
    dataset_id = db.Column(
        db.Integer,
        db.ForeignKey("datasets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_user_id = db.Column(
        db.Integer, db.ForeignKey("user.id"), nullable=False, index=True
    )
    to_user_id = db.Column(
        db.Integer, db.ForeignKey("user.id"), nullable=False, index=True
    )
    status = db.Column(
        SQLAlchemyEnum(DatasetTransferStatus),
        nullable=False,
        default=DatasetTransferStatus.PENDING,
    )
    message = db.Column(db.String(500))
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(pytz.utc)
    )
    resolved_at = db.Column(db.DateTime)

    dataset = db.relationship("DataSet", foreign_keys=[dataset_id])
    from_user = db.relationship("User", foreign_keys=[from_user_id])
    to_user = db.relationship("User", foreign_keys=[to_user_id])

    def is_pending(self) -> bool:
        return self.status == DatasetTransferStatus.PENDING

    def to_dict(self) -> dict:
        return {
            "transfer_id": self.id,
            "dataset_id": self.dataset_id,
            "from_user_id": self.from_user_id,
            "to_user_id": self.to_user_id,
            "status": self.status.value if self.status else None,
            "message": self.message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "resolved_at": self.resolved_at.isoformat() if self.resolved_at else None,
        }

    def __repr__(self):
        return f"DatasetTransferRequest<{self.id} dataset={self.dataset_id} status={self.status}>"


class DSDownloadRecord(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    dataset_id = db.Column(db.Integer, db.ForeignKey("datasets.id"))
    download_date = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(pytz.utc)
    )
    download_cookie = db.Column(db.String(36), nullable=False)

    def __repr__(self):
        return (
            f"<Download id={self.id} "
            f"dataset_id={self.dataset_id} "
            f"date={self.download_date} "
            f"cookie={self.download_cookie}>"
        )


class DSViewRecord(db.Model):
    __tablename__ = "ds_view_record"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    dataset_id = db.Column(db.Integer, db.ForeignKey("datasets.id"), nullable=False)

    view_date = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(pytz.utc)
    )

    view_cookie = db.Column(db.String(36), nullable=False)


class DOIMapping(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    dataset_doi_old = db.Column(db.String(120))
    dataset_doi_new = db.Column(db.String(120))


class IdempotencyKey(db.Model):
    """An Idempotency-Key an API client sent, and what the hub answered it
    (PB-2, idempotency.py).

    A client that does not know whether a call went through (a timeout, a
    dropped connection) sends it again with the same key, and gets the
    first answer back instead of a second draft or a second DOI. Keyed by
    the account and the key, so two clients never share one; the
    fingerprint is the call it was first sent with, and the same key with
    another call is refused.
    """

    __tablename__ = "dataset_idempotency_key"
    __table_args__ = (
        UniqueConstraint("user_id", "key", name="uq_dataset_idempotency_key_user_key"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "user.id",
            ondelete="CASCADE",
            name="fk_dataset_idempotency_key_user_id_user",
        ),
        nullable=False,
    )
    key = db.Column(db.String(255), nullable=False)
    fingerprint = db.Column(db.String(64), nullable=False)
    # in_progress while the first call runs, done once it has its answer.
    status = db.Column(db.String(16), nullable=False)
    response_status = db.Column(db.Integer)
    response_body = db.Column(db.Text)
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(pytz.utc)
    )


# Evento: Crear automáticamente ds_metrics cuando se crea un nuevo dataset
@event.listens_for(DSMetaData, "after_insert")
def create_ds_metrics_on_metadata_create(mapper, connection, target):
    """Crea automáticamente DSMetrics cuando se crea DSMetaData sin métricas"""
    if target.ds_metrics is None:
        metrics = DSMetrics(number_of_features=0, number_of_models=0)
        db.session.add(metrics)
        target.ds_metrics = metrics


#: The scheme of a DOI, in DataSet.pid_scheme.
DOI_SCHEME = "doi"

#: The provider of every deposition made before there were providers: uvlhub
#: 2.12 and dataset up to 0.6 published on Zenodo alone.
LEGACY_PROVIDER = "zenodo"


def state_from_metadata(doi, metadata_synced, deposition_id, anonymous):
    """The (status, visibility) a dataset's metadata implies, for a row that
    predates the lifecycle (DL-1).

    A DOI is a published dataset, out of sync when its metadata says so; a
    deposition without a DOI is a publication that did not finish; anything
    else is a draft. The migration that added the lifecycle (dataset0002)
    applied this same rule, in SQL, to the rows already there.
    """
    if doi:
        status = (
            DatasetStatus.SYNC_PENDING
            if metadata_synced is False
            else DatasetStatus.PUBLISHED
        )
    elif deposition_id:
        status = DatasetStatus.FAILED
    else:
        status = DatasetStatus.DRAFT
    visibility = DatasetVisibility.ANONYMOUS if anonymous else DatasetVisibility.PUBLIC
    return status, visibility


@event.listens_for(DataSet, "before_insert")
def _state_from_metadata(mapper, connection, target):
    """Give a dataset inserted without its state the one its metadata says.

    This feature always sets the state, through lifecycle.py. What does not
    (a seeder, the tests of a feature stacked on top that build a published
    dataset by giving it a DOI) gets the state the migration would have
    given the row, so a DOI still reads as published there.
    """
    if target.status is not None and target.visibility is not None:
        return
    meta = target.__dict__.get("ds_meta_data")
    if meta is not None:
        values = (
            meta.dataset_doi,
            meta.metadata_synced,
            meta.deposition_id,
            meta.dataset_anonymous,
        )
    else:
        table = DSMetaData.__table__
        values = connection.execute(
            select(
                table.c.dataset_doi,
                table.c.metadata_synced,
                table.c.deposition_id,
                table.c.dataset_anonymous,
            ).where(table.c.id == target.ds_meta_data_id)
        ).first() or (None, None, None, None)
    doi, synced, deposition_id, anonymous = values
    status, visibility = state_from_metadata(
        doi, None if synced is None else bool(synced), deposition_id, anonymous
    )
    if target.status is None:
        target.status = status.value
        if status in (DatasetStatus.PUBLISHED, DatasetStatus.SYNC_PENDING):
            target.published_at = (
                target.published_at or target.created_at or datetime.now(pytz.utc)
            )
    if target.visibility is None:
        target.visibility = visibility.value
    if target.publisher_record_id is None and deposition_id:
        target.publisher_record_id = str(deposition_id)
    # The rule of the migration that made the identifier neutral
    # (dataset0005): a DOI is the identifier, and a deposition is zenodo's,
    # the only provider uvlhub had.
    if doi and target.pid is None:
        target.pid, target.pid_scheme = doi, DOI_SCHEME
    if deposition_id and target.provider is None:
        target.provider = LEGACY_PROVIDER
