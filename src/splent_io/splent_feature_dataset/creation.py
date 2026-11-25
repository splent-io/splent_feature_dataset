"""Creating a dataset, in one go (DL-3).

The upload form and the REST API create a draft the same way (and so does
the upload form an import by URL, uvl's, opens), and either the whole of it
is there or nothing is:

1. DatasetDraft reads and checks what the dataset says of itself, with the
   same rules wherever it comes from: the title as plain text, the
   description in its format (descriptions.py, D21: Markdown, or the HTML a
   client of version 2.12 sends, cleaned), the publication DOI a DOI or an
   http(s) address, the tags, and the authors (AuthorValidator, authors.py, with
   the depositor's declaration when they name co-authors, credits.py),
   each one no longer than its column. A field that does not fit is
   refused before anything is written, with a message that names it.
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

import json
import logging
import os
import re
from dataclasses import dataclass, field

from werkzeug.datastructures import MultiDict

from splent_framework.db import db

from splent_io.splent_feature_dataset import authors as author_rules
from splent_io.splent_feature_dataset import credits, descriptions
from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError
from splent_io.splent_feature_dataset.models import (
    DataSet,
    DatasetStatus,
    DatasetVisibility,
    DSMetaData,
    PublicationType,
)
from splent_io.splent_feature_dataset.stacked import required

logger = logging.getLogger(__name__)


class FileRefused(DatasetMetadataValidationError):
    """A file the hub does not take (hubfile's ingest refused it: its type,
    its size, its check), with the status the refusal carries: 413 for one
    too big, 400 otherwise."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


#: What a dataset_type may be (DS-4). Before publication it only says
#: whether the draft names its authors, "draft", or nobody, "anonymous",
#: which a published dataset keeps; "published" is one that names them.
DATASET_TYPES = ("draft", "anonymous", "published")
#: Version 2.12's names for two of them, which its forms and the scripts
#: written for it send: taken as theirs.
LEGACY_DATASET_TYPES = {"zenodo": "published", "zenodo_anonymous": "anonymous"}


def read_dataset_type(value, default: str = "draft") -> str:
    """The dataset_type ``value`` names, ``default`` for none, with version
    2.12's names read as theirs. DatasetMetadataValidationError for another."""
    dataset_type = str(value or default).strip()
    dataset_type = LEGACY_DATASET_TYPES.get(dataset_type, dataset_type)
    if dataset_type not in DATASET_TYPES:
        raise DatasetMetadataValidationError(
            f"Invalid dataset type '{value}'. Allowed values: "
            f"{', '.join(DATASET_TYPES)}."
        )
    return dataset_type


def _column_length(column) -> int:
    return column.type.length


TITLE_MAX_LENGTH = _column_length(DSMetaData.title)
PUBLICATION_DOI_MAX_LENGTH = _column_length(DSMetaData.publication_doi)
TAGS_MAX_LENGTH = _column_length(DSMetaData.tags)


def clean_title(value) -> str:
    """The title as plain text on one line, required and no longer than its
    column."""
    title = author_rules.clean_text(value)
    if not title:
        raise DatasetMetadataValidationError("Title is required.")
    if len(title) > TITLE_MAX_LENGTH:
        raise DatasetMetadataValidationError(
            f"The title is longer than the {TITLE_MAX_LENGTH} characters it may have."
        )
    return title


def clean_description(value, fmt: str = descriptions.MARKDOWN) -> str:
    """The text of a description in the format ``fmt``, no longer than a
    description may be (descriptions.py).

    Markdown is kept as its author wrote it, its line ends made "\\n": it is
    rendered and cleaned whenever it is shown, and nothing reads it as
    markup before. Inherited HTML, what a client of version 2.12 sends, is
    cleaned on the way in as well, with the allowlist it is shown with, so
    the stored copy is free of scripts and handlers; cleaning it again
    changes nothing.
    """
    if fmt == descriptions.MARKDOWN:
        text = descriptions.normalized(value)
    else:
        text = str(descriptions.clean_html(value)).strip()
    return descriptions.check_length(text)


#: A DOI the field holds as it is: bare, doi:, or a doi.org address.
_DOI_FIELD = re.compile(
    r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/\S+)$", re.IGNORECASE
)


def publication_doi_of(raw: str) -> str | None:
    """What a publication DOI field says: its DOI bare, an http(s) address,
    "" for nothing, or None for what is neither."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    match = _DOI_FIELD.match(raw)
    if match:
        return match.group(1)
    if raw.lower().startswith(("http://", "https://")) and " " not in raw:
        return raw
    return None


def clean_publication_doi(value) -> str:
    """The publication DOI a form or a request sent: the DOI read in it,
    bare (10.1234/abcd, whether it came as https://doi.org/10.1234/abcd or
    doi:10.1234/abcd), else an http or https address, trimmed and no longer
    than its column.

    The dataset page links it, as https://doi.org/<doi> for a DOI, so
    anything else (javascript:, data:, a word) is refused. Empty is none.
    """
    raw = (value or "").strip()
    doi = publication_doi_of(raw)
    if raw and doi is None:
        raise DatasetMetadataValidationError(
            "The publication DOI must be a DOI, such as 10.1234/abcd, or an "
            "http or https address."
        )
    doi = doi or ""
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


def tags_from_form(form) -> list[str]:
    """The tags a form sends: ``tags[]`` (Tagify's), or a comma separated
    ``tags``."""
    tags = form.getlist("tags[]")
    if tags:
        return tags
    return [tag for tag in (form.get("tags") or "").split(",")]


#: How the form sends the parts its dataset takes: one JSON file of them.
#: As fields, one per part, a dataset of thousands of files went past
#: Flask's MAX_FORM_PARTS (1000) and MAX_FORM_MEMORY_SIZE (500 KB) and was
#: refused before the route ran (RU-02). A file part counts against neither.
UPLOAD_PARTS_FILE = "upload_parts_file"


def upload_parts_of(form, files=None) -> list[str]:
    """The parts of the upload a form names, from its JSON file in ``files``
    (UPLOAD_PARTS_FILE, a list of part ids), else from its upload_parts[]
    fields, which a client written before the file still sends."""
    sent = files.get(UPLOAD_PARTS_FILE) if files is not None else None
    if sent is not None:
        try:
            parts = json.loads(sent.read().decode("utf-8") or "[]")
        except (UnicodeDecodeError, ValueError):
            raise DatasetMetadataValidationError(
                "The list of uploaded files could not be read: upload them again."
            )
        if not isinstance(parts, list) or not all(isinstance(p, str) for p in parts):
            raise DatasetMetadataValidationError(
                "The list of uploaded files could not be read: upload them again."
            )
        return [part for part in parts if part]
    return [part for part in form.getlist("upload_parts[]") if part]


def _upload_service():
    return required("UploadSessionService")


@dataclass
class DatasetDraft:
    """What a new dataset says of itself, checked (see the module doc)."""

    title: str
    description: str = ""
    description_format: str = descriptions.MARKDOWN
    publication_type: PublicationType | None = None
    publication_doi: str = ""
    tags: list[str] = field(default_factory=list)
    authors: list[dict] = field(default_factory=list)
    anonymous: bool = False
    # The depositor declared that the co-authors know (credits.py).
    declared: bool = False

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
        max_authors=author_rules.MAX_AUTHORS,
        depositor=None,
        declared=False,
        authors_required=False,
        description_format=descriptions.MARKDOWN,
    ) -> "DatasetDraft":
        """The draft these values describe, or DatasetMetadataValidationError
        naming the first one that does not fit. ``depositor`` is the account
        that creates it, whose own credit is its account's; ``max_authors``
        caps how many authors there are (API v1's is lower), and
        ``authors_required`` asks for one at least (the form's, for a draft
        that names them). A credit that names co-authors takes the
        depositor's declaration (``declared``). ``description`` is in
        ``description_format``, Markdown unless a client of version 2.12
        sent HTML; an empty one is ``default_description``, Markdown."""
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

        anonymous = read_dataset_type(dataset_type) == "anonymous"
        text = clean_description(description, description_format)
        draft = cls(
            title=clean_title(title),
            description=text or default_description,
            description_format=(description_format if text else descriptions.MARKDOWN),
            publication_type=kind,
            publication_doi=clean_publication_doi(publication_doi),
            tags=clean_tags(tags),
            authors=author_rules.AuthorValidator(max_authors).clean(
                authors or [],
                depositor=depositor,
                required=authors_required and not anonymous,
            ),
            anonymous=anonymous,
            declared=credits.declared(declared),
        )
        owner_id = getattr(depositor, "id", None)
        if (
            not anonymous
            and credits.co_authors(draft.authors, owner_id)
            and not draft.declared
        ):
            raise DatasetMetadataValidationError(
                f"Confirm that you may credit your co-authors: {credits.DECLARATION_TEXT}"
            )
        return draft

    @classmethod
    def from_form(cls, form, depositor=None) -> "DatasetDraft":
        """The draft the upload form sends (assets/js/submit.js), by
        ``depositor``: a draft that names its authors names one at least."""
        form = form if isinstance(form, MultiDict) else MultiDict(form)
        return cls.build(
            title=form.get("title"),
            description=form.get("description"),
            publication_type=form.get("publication_type"),
            publication_doi=form.get("publication_doi"),
            tags=tags_from_form(form),
            authors=author_rules.authors_from_form(form),
            dataset_type=form.get("dataset_type") or "draft",
            depositor=depositor,
            declared=form.get(credits.DECLARATION_FIELD),
            authors_required=True,
        )


class CreateDataset:
    """Create a draft dataset from a DatasetDraft and its files, in one
    transaction (see the module doc)."""

    def __init__(self):
        self.session = db.session

    def from_upload(
        self, user, draft: DatasetDraft, upload_id, parts, progress=None
    ) -> DataSet:
        """With the parts of the upload ``upload_id`` the form names, and
        nothing else the upload holds. ``progress(done, total)`` hears how
        many files are in (background.py)."""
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
        return self._create(user, draft, uploads, upload, staged, progress=progress)

    def staged_count(self, user, upload_id, parts) -> int:
        """How many files of the upload the form names, or the reason it
        cannot be the dataset's, as from_upload would say it."""
        uploads = _upload_service()
        parts = [part for part in parts or [] if part]
        if not upload_id or not parts:
            raise DatasetMetadataValidationError(
                "Upload at least one file before creating the dataset."
            )
        try:
            _upload, staged = uploads.manifest(user, upload_id, parts)
        except uploads.UploadError as error:
            raise DatasetMetadataValidationError(str(error))
        return len(staged)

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
            raise FileRefused(str(error), status=getattr(error, "status", 400))
        return self._create(user, draft, uploads, upload, staged, api_publisher)

    def _create(
        self, user, draft, uploads, upload, staged, api_publisher=None, progress=None
    ):
        session = self.session
        try:
            if not staged:
                raise DatasetMetadataValidationError(
                    "A dataset needs at least one file this hub takes."
                )
            meta = DSMetaData(
                title=draft.title,
                description=draft.description,
                description_format=draft.description_format,
                publication_type=draft.publication_type,
                publication_doi=draft.publication_doi,
                tags=",".join(draft.tags),
                metadata_synced=True,
                # Anonymous from the start: the page, the FAIR metadata and
                # the API read it from here (DS-3).
                dataset_anonymous=draft.anonymous,
                api_publisher_user_id=getattr(api_publisher, "id", None),
            )
            # The authors of an anonymous dataset are its private authorship,
            # which no output reads (DS-3).
            if draft.anonymous:
                meta.private_authors = draft.authors or None
            else:
                meta.authors.extend(author_rules.author_rows(draft.authors))
            if draft.declared:
                credits.declare(meta, user)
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

            try:
                hubfiles = uploads.ingest(dataset, upload, staged, progress=progress)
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
        credits.announce(dataset, before=[])
        author_rules.check_later(draft.authors)
        return dataset


def api_description(description, description_markdown=None) -> tuple[str, str]:
    """(text, format) of the description an upload by API v1 sends (D21):
    ``description_markdown``, Markdown, when it sends one; else
    ``description``, HTML, as a client of version 2.12 sends it, cleaned and
    kept as inherited HTML. A client that sends both is read by a hub of
    2.12 and by this one alike."""
    if (description_markdown or "").strip():
        return description_markdown, descriptions.MARKDOWN
    return description or "", descriptions.HTML_LEGACY


def _api_draft(
    user, title, description, authors, default_description, description_markdown=None
):
    """The DatasetDraft of an upload by API v1: ``authors`` as the request
    sent them, which is the depositor's declaration that the co-authors
    know (credits.py), or the uploading account's profile when it sent
    none; the description as api_description reads it."""
    declared = authors is not None
    if authors is None:
        author = author_rules.profile_author(getattr(user, "profile", None))
        authors = [author] if author else []
    text, fmt = api_description(description, description_markdown)
    return DatasetDraft.build(
        title=title,
        description=text,
        description_format=fmt,
        authors=authors,
        default_description=default_description,
        max_authors=author_rules.MAX_API_AUTHORS,
        depositor=user,
        declared=declared,
    )


def file_draft(
    user,
    title,
    filename: str,
    content: bytes,
    description="",
    authors=None,
    api_publisher=None,
    description_markdown=None,
) -> DataSet:
    """A draft made of one file of any kind, ``content`` named ``filename``:
    API v1's upload on a hub without the UVL layer, in one transaction.

    The file goes through hubfile's ingest as every file that comes in does:
    its type is the one its name says (artifacts.type_for, so
    HUBFILE_FILE_EXTENSIONS on a hub of any file), and it is refused when
    the hub takes no such file, when it is bigger than its type allows
    (FileRefused with 413) or when the type's check finds it wrong. Its
    bytes are kept as they came, and its name too. ``authors``,
    ``api_publisher`` and the description as import_draft's.
    """
    draft = _api_draft(user, title, description, authors, "", description_markdown)
    name = os.path.basename((filename or "").replace("\\", "/")).strip()
    if not name:
        raise DatasetMetadataValidationError("The file has no name.")
    return CreateDataset().from_content(
        user, draft, name, content, api_publisher=api_publisher
    )


def import_draft(
    user,
    title,
    content: str,
    filename=None,
    description="",
    authors=None,
    api_publisher=None,
    description_markdown=None,
) -> DataSet:
    """A draft made of one UVL model, ``content``: API v1's upload, and
    flamapyIDE's way of saving a model, in one transaction.

    ``authors`` is optional. When given (as the request sent them) they
    become the credit, which lets a service account publish on behalf of
    the real developer, and the request that sends them is the
    depositor's declaration that the co-authors know (credits.py). When
    omitted the draft credits the uploading account's profile.
    ``api_publisher`` is the account whose API key made the request,
    recorded on the metadata so a credit given to somebody else stays
    traceable back to whoever made the claim. ``description`` is HTML, as a
    client of version 2.12 sends it, and ``description_markdown`` Markdown,
    which wins when both come (api_description).

    The model is checked as every file that comes in is (hubfile's file
    types): one that does not parse is refused, and leaves no draft.
    """
    from splent_io.splent_feature_dataset.uvl import is_uvl

    if not (content or "").strip():
        raise DatasetMetadataValidationError("UVL content is required.")
    draft = _api_draft(
        user,
        title,
        description,
        authors,
        "Imported from flamapyIDE.",
        description_markdown,
    )
    # The name as it was written, Unicode and all (hubfile's uploads clean
    # it), or the title's: secure_filename turned 模型.uvl into "uvl" (DL-4).
    name = os.path.basename((filename or "").replace("\\", "/")).strip()
    name = name or f"{draft.title.replace('/', '_')}.uvl"
    if not is_uvl(name):
        name = f"{name}.uvl"
    return CreateDataset().from_content(
        user, draft, name, content.encode("utf-8"), api_publisher=api_publisher
    )
