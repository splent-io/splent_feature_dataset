"""Creating a dataset, in one go (DL-3).

The upload form and the REST API create a draft the same way (and so does
the upload form an import by URL, uvl's, opens), and either the whole of it
is there or nothing is:

1. DatasetDraft reads and checks what the dataset says of itself, with the
   same rules wherever it comes from: the title as plain text, the
   description cleaned (DS-1), the publication DOI a DOI or an http(s)
   address, the tags and the authors (DatasetService.normalize_authors,
   offline), each one no longer than its column. A field that does not
   fit is refused before anything is written, with a message that names it.
2. The files come from an upload under way, hubfile's: the parts the form
   names, already checked as their types ask (HF-4, HF-5), or the content
   the API or the import hands over, staged in an upload of its own in the
   same transaction. hubfile and its uploads stand on this feature, so they
   are reached through the service locator (UploadSessionService) and never
   imported.
3. One transaction makes the metadata, the dataset, its authors and its
   files, and commits once. The content of each file reaches its key as it
   is added (hubfile's storage), and leaves the upload once the commit is
   done; a rollback takes it away from the dataset and leaves the upload as
   it was. A dataset needs at least one file of a type the hub takes, so a
   refused ZIP or a model that does not parse leaves no draft behind: the
   files are checked before the dataset exists.
"""

import logging
from dataclasses import dataclass, field

from werkzeug.datastructures import MultiDict

from splent_framework.db import db

from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError
from splent_io.splent_feature_dataset.models import (
    Author,
    DataSet,
    DatasetStatus,
    DatasetVisibility,
    DSMetaData,
    PublicationType,
)

logger = logging.getLogger(__name__)

#: What a dataset_type may be: before publication it only says whether the
#: draft names its authors (DS-4).
DATASET_TYPES = ("draft", "zenodo", "zenodo_anonymous")


def _column_length(column) -> int:
    return column.type.length


TITLE_MAX_LENGTH = _column_length(DSMetaData.title)
PUBLICATION_DOI_MAX_LENGTH = _column_length(DSMetaData.publication_doi)
TAGS_MAX_LENGTH = _column_length(DSMetaData.tags)


def clean_title(value) -> str:
    """The title as plain text on one line, required and no longer than its
    column."""
    from splent_io.splent_feature_dataset.services import DataSetService

    title = DataSetService._sanitize_person_field(value)
    if not title:
        raise DatasetMetadataValidationError("Title is required.")
    if len(title) > TITLE_MAX_LENGTH:
        raise DatasetMetadataValidationError(
            f"The title is longer than the {TITLE_MAX_LENGTH} characters it may have."
        )
    return title


def clean_publication_doi(value) -> str:
    """A DOI or an http(s) address (DataSetService.clean_publication_doi),
    no longer than its column."""
    from splent_io.splent_feature_dataset.services import DataSetService

    doi = DataSetService.clean_publication_doi(value)
    if len(doi) > PUBLICATION_DOI_MAX_LENGTH:
        raise DatasetMetadataValidationError(
            f"The publication DOI is longer than the {PUBLICATION_DOI_MAX_LENGTH} "
            "characters it may have."
        )
    return doi


def clean_tags(values) -> list[str]:
    """The tags, each on one line and none empty, no longer together than
    their column, which keeps them comma separated."""
    tags = [text for text in (" ".join(str(tag).split()) for tag in values) if text]
    if len(",".join(tags)) > TAGS_MAX_LENGTH:
        raise DatasetMetadataValidationError(
            f"The tags are longer than the {TAGS_MAX_LENGTH} characters they may "
            "have together."
        )
    return tags


def _upload_service():
    from splent_io.splent_feature_dataset.services import _required

    return _required("UploadSessionService")


@dataclass
class DatasetDraft:
    """What a new dataset says of itself, checked (see the module doc)."""

    title: str
    description: str = ""
    publication_type: PublicationType | None = None
    publication_doi: str = ""
    tags: list[str] = field(default_factory=list)
    authors: list[dict] = field(default_factory=list)
    anonymous: bool = False

    @classmethod
    def build(
        cls,
        title,
        description="",
        publication_type=None,
        publication_doi="",
        tags=(),
        authors=None,
        dataset_type="draft",
        default_description="",
        verify_orcids=False,
        max_authors=None,
    ) -> "DatasetDraft":
        """The draft these values describe, or DatasetMetadataValidationError
        naming the first one that does not fit. ``verify_orcids`` asks that
        each ORCID has signed in to the hub, and ``max_authors`` caps how
        many there are (the API's rules)."""
        from splent_io.splent_feature_dataset.services import DataSetService

        service = DataSetService()
        clean_description = (
            service.sanitize_description(description) or default_description
        )

        if publication_type in (None, ""):
            kind = None
        elif isinstance(publication_type, PublicationType):
            kind = publication_type
        else:
            try:
                kind = PublicationType(publication_type)
            except ValueError:
                raise DatasetMetadataValidationError(
                    f"Unknown publication type: {publication_type}."
                )

        if (dataset_type or "draft") not in DATASET_TYPES:
            raise DatasetMetadataValidationError(
                f"Invalid dataset type '{dataset_type}'. Allowed values: "
                f"{', '.join(DATASET_TYPES)}."
            )

        return cls(
            title=clean_title(title),
            description=clean_description,
            publication_type=kind,
            publication_doi=clean_publication_doi(publication_doi),
            tags=clean_tags(tags),
            authors=service.normalize_authors(
                authors or [],
                verify_orcid_ownership=verify_orcids,
                max_authors=max_authors,
            ),
            anonymous=dataset_type == "zenodo_anonymous",
        )

    @classmethod
    def from_form(cls, form) -> "DatasetDraft":
        """The draft the upload form sends (assets/js/submit.js)."""
        from splent_io.splent_feature_dataset.services import DataSetService

        form = form if isinstance(form, MultiDict) else MultiDict(form)
        tags = form.getlist("tags[]")
        if not tags:
            tags = [tag for tag in (form.get("tags") or "").split(",")]
        return cls.build(
            title=form.get("title"),
            description=form.get("description"),
            publication_type=form.get("publication_type"),
            publication_doi=form.get("publication_doi"),
            tags=tags,
            authors=DataSetService()._parse_authors_from_form(form),
            dataset_type=form.get("dataset_type") or "draft",
        )


class CreateDataset:
    """Create a draft dataset from a DatasetDraft and its files, in one
    transaction (see the module doc)."""

    def __init__(self):
        self.session = db.session

    def from_upload(self, user, draft: DatasetDraft, upload_id, parts) -> DataSet:
        """With the parts of the upload ``upload_id`` the form names, and
        nothing else the upload holds."""
        uploads = _upload_service()
        parts = [part for part in parts or [] if part]
        if not upload_id or not parts:
            raise DatasetMetadataValidationError(
                "Upload at least one file before creating the dataset."
            )
        try:
            upload, staged = uploads.manifest(user, upload_id, parts)
        except uploads.UploadError as error:
            raise DatasetMetadataValidationError(str(error))
        return self._create(user, draft, uploads, upload, staged)

    def from_content(
        self,
        user,
        draft: DatasetDraft,
        filename: str,
        content: bytes,
        api_publisher=None,
    ) -> DataSet:
        """With one file, ``content`` named ``filename``, staged in an upload
        of its own in the same transaction: the API's and the import's."""
        uploads = _upload_service()
        try:
            upload = uploads.open(user)
            staged = uploads.stage_bytes(upload, "content", filename, content)
        except uploads.UploadError as error:
            self.session.rollback()
            raise DatasetMetadataValidationError(str(error))
        return self._create(user, draft, uploads, upload, staged, api_publisher)

    def _create(self, user, draft, uploads, upload, staged, api_publisher=None):
        session = self.session
        try:
            if not staged:
                raise DatasetMetadataValidationError(
                    "A dataset needs at least one file this hub takes."
                )
            meta = DSMetaData(
                title=draft.title,
                description=draft.description,
                publication_type=draft.publication_type,
                publication_doi=draft.publication_doi,
                tags=",".join(draft.tags),
                metadata_synced=True,
                # Anonymous from the start: the page, the FAIR metadata and
                # the API read it from here (DS-3).
                dataset_anonymous=draft.anonymous,
                api_publisher_user_id=getattr(api_publisher, "id", None),
            )
            session.add(meta)
            session.flush()
            dataset = DataSet(
                user_id=user.id,
                ds_meta_data_id=meta.id,
                status=DatasetStatus.DRAFT.value,
                visibility=(
                    DatasetVisibility.ANONYMOUS
                    if draft.anonymous
                    else DatasetVisibility.PUBLIC
                ).value,
            )
            session.add(dataset)
            session.flush()
            # The authors of an anonymous dataset are its private authorship,
            # which no output reads (DS-3).
            if draft.anonymous:
                meta.private_authors = draft.authors or None
            else:
                for author in draft.authors:
                    session.add(Author(ds_meta_data_id=meta.id, **author))

            try:
                hubfiles = uploads.ingest(dataset, upload, staged)
            except uploads.UploadError as error:
                raise DatasetMetadataValidationError(str(error))
            if not hubfiles:
                raise DatasetMetadataValidationError(
                    "A dataset needs at least one file this hub takes."
                )
            session.commit()
        except Exception:
            session.rollback()
            raise
        logger.info(
            "[CREATE] Dataset %s created with %s files", dataset.id, len(hubfiles)
        )
        return dataset
