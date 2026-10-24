import json
import logging
import os
import re
import shutil
import sys
import tempfile
import unicodedata
import uuid
import zipfile
from datetime import datetime
from typing import List, Optional
from urllib import error as urllib_error
from urllib import request as urllib_request
from zipfile import ZipFile

import pytz
from flask import current_app, has_request_context, request, url_for
from splent_framework.db import db
from splent_framework.rich_text import is_safe_url, sanitize_html
from splent_framework.services.BaseService import BaseService
from splent_framework.services.service_locator import service_proxy
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.datastructures import MultiDict
from werkzeug.utils import secure_filename

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_dataset import storage
from splent_io.splent_feature_dataset.access import DatasetAccessPolicy
from splent_io.splent_feature_dataset.errors import (  # noqa: F401 - named here too
    DatasetMetadataUpdateError,
    DatasetMetadataValidationError,
    DatasetOwnershipError,
    DatasetStateError,
)
from splent_io.splent_feature_dataset.fair_metadata import site_publisher
from splent_io.splent_feature_dataset.lifecycle import DatasetLifecycle
from splent_io.splent_feature_dataset.models import (
    DataSet,
    DatasetStatus,
    DatasetTransferRequest,
    DatasetTransferStatus,
    DatasetVisibility,
    DSDownloadRecord,
    DSMetaData,
    DSViewRecord,
    PublicationType,
    WithdrawalReason,
)
from splent_io.splent_feature_dataset.repositories import (
    AuthorRepository,
    DataSetRepository,
    DatasetTransferRequestRepository,
    DOIMappingRepository,
    DSDownloadRecordRepository,
    DSMetaDataRepository,
    DSViewRecordRepository,
)
from splent_io.splent_feature_dataset.uvl import is_uvl
from splent_io.splent_feature_dataset.signals import (
    dataset_withdrawn,
    dataset_deleted,
    dataset_downloaded,
    dataset_published,
    dataset_viewed,
)

logger = logging.getLogger(__name__)
ORCID_REGEX = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[0-9X]$")

# The field of the edit form (or of an API edit) that confirms an anonymous
# draft names its authors from now on (DS-3).
CONFIRM_NAMED_FIELD = "confirm_named"

# Upper bound for author lists accepted by the API. Author name/affiliation are
# 120-char columns, so oversized payloads are rejected before any DB write.
MAX_API_AUTHORS = 25
AUTHOR_FIELD_MAX_LENGTH = 120


def profile_author(profile) -> Optional[dict]:
    """The author a user's profile credits, or None when it has no name.

    The name is "Surname, Name" from the profile feature. The affiliation
    and the ORCID iD come from features that add them to the profile (an
    academic profile, orcid), so both are read only when the profile has
    them, and a product without those features credits the name alone. The
    affiliation is cut to what the author column holds.
    """
    if profile is None:
        return None
    parts = [
        part.strip()
        for part in (getattr(profile, "surname", None), getattr(profile, "name", None))
        if isinstance(part, str) and part.strip()
    ]
    if not parts:
        return None
    affiliation = getattr(profile, "affiliation", None)
    get_orcid = getattr(profile, "get_orcid", None)
    return {
        "name": ", ".join(parts),
        "affiliation": (
            affiliation.strip()[:AUTHOR_FIELD_MAX_LENGTH]
            if isinstance(affiliation, str)
            else ""
        ),
        "orcid": (get_orcid() or "") if callable(get_orcid) else "",
    }


# ── The features stacked on top ──────────────────────────────────────────────
#
# Uploading UVL models takes featuremodel and hubfile, publishing takes
# zenodo, crediting an ORCID takes orcid, and the transfer notices take mail.
# All of them sit above this feature, so it reaches them through the service
# locator and never imports them: the lookups are soft (inside try), the
# feature works with whatever is installed, and the dependency stays one-way.


def _optional(name: str):
    """The registered service ``name``, or None when its feature is absent."""
    try:
        return service_proxy(name)._get_current_object()
    except KeyError:
        return None


def _required(name: str):
    """Like _optional, but an absent feature is a validation error the user
    can read, not a crash."""
    service = _optional(name)
    if service is None:
        raise DatasetMetadataValidationError(
            f"This product cannot do that: {name} is not installed."
        )
    return service


def _zenodo_unavailable_errors() -> tuple:
    """zenodo's 'unavailable' exception, caught without importing it.

    The registered service names it. Without an app context (a caller that
    hands in its own zenodo_service) the service locator cannot answer, and
    the class is taken from the zenodo module if something already loaded it.
    """
    try:
        zenodo = _optional("ZenodoService")
    except RuntimeError:
        zenodo = None
    error = getattr(zenodo, "UnavailableError", None)
    if error is None:
        module = sys.modules.get("splent_io.splent_feature_zenodo.services")
        error = getattr(module, "ZenodoUnavailableError", None)
    return (error,) if error else ()


def dataset_storage_dir(user_id: int, dataset_id: int) -> str:
    """Where a dataset's files live, one folder per format (uvl, glencoe…).

    The layout is this feature's own (storage.py).
    """
    return storage.dataset_dir(user_id, dataset_id)


class DataSetService(BaseService):
    AVAILABLE_DOWNLOAD_FORMATS = ("uvl", "glencoe", "dimacs", "splot")

    def __init__(self):
        super().__init__(DataSetRepository())
        self.author_repository = AuthorRepository()
        self.dsmetadata_repository = DSMetaDataRepository()
        self.transfer_request_repository = DatasetTransferRequestRepository()

    def paginate(self, page: int = 1, per_page: int = 5):
        return self.repository.model.query.paginate(
            page=page, per_page=per_page, error_out=False
        )

    def paginate_readable_by(self, user, page: int = 1, per_page: int = 5):
        """The datasets ``user`` may read, a page at a time: the public ones
        and the user's own (DatasetAccessPolicy).

        The API listed every dataset, other people's drafts with them (DS-2).
        """
        return (
            DataSet.query.filter(DatasetAccessPolicy().readable_clause(user))
            .order_by(DataSet.id)
            .paginate(page=page, per_page=per_page, error_out=False)
        )

    def paginate_own_unpublished(self, user, page: int = 1, per_page: int = 5):
        """``user``'s datasets that are not public yet: drafts, publications
        under way or failed, a page at a time, newest first. What
        /api/v1/me/datasets lists."""
        public = [DatasetStatus.PUBLISHED.value, DatasetStatus.SYNC_PENDING.value]
        return (
            DataSet.query.filter(
                DataSet.user_id == user.id,
                DataSet.status.notin_([*public, DatasetStatus.WITHDRAWN.value]),
            )
            .order_by(DataSet.created_at.desc(), DataSet.id.desc())
            .paginate(page=page, per_page=per_page, error_out=False)
        )

    def paginate_user_datasets(self, user_id, page: int = 1, per_page: int = 5):
        return (
            DataSet.query.filter_by(user_id=user_id)
            .order_by(DataSet.created_at.desc())
            .paginate(page=page, per_page=per_page, error_out=False)
        )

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

    """
        Synchronised dataset
    """

    def get_synchronized_datasets(self) -> List[DataSet]:
        return self.repository.get_synchronized_datasets()

    def get_synchronized_datasets_by_user(self, current_user_id: int) -> List[DataSet]:
        return self.repository.get_synchronized_datasets_by_user(current_user_id)

    def get_synchronized_dataset_by_user(
        self, current_user_id: int, dataset_id: int
    ) -> DataSet:
        return self.repository.get_synchronized_dataset_by_user(
            current_user_id, dataset_id
        )

    def count_synchronized_datasets(self) -> int:
        return self.repository.count_synchronized_datasets()

    """
        Unsynchronised dataset
    """

    def get_unsynchronized_datasets(self) -> List[DataSet]:
        return self.repository.get_unsynchronized_datasets()

    def get_unsynchronized_datasets_by_user(
        self, current_user_id: int
    ) -> List[DataSet]:
        return self.repository.get_unsynchronized_datasets_by_user(current_user_id)

    def get_unsynchronized_dataset_by_user(
        self, current_user_id: int, dataset_id: int
    ) -> DataSet:
        return self.repository.get_unsynchronized_dataset_by_user(
            current_user_id, dataset_id
        )

    def count_unsynchronized_datasets(self) -> int:
        return self.repository.count_unsynchronized_datasets()

    """
        Top X datasets...
    """

    def latest_synchronized(self) -> List[DataSet]:
        return self.repository.latest_synchronized()

    def get_top_5_datasets_by_feature_model_count(self) -> List[DataSet]:
        return self.repository.get_top_5_datasets_by_feature_model_count()

    def count_feature_models(self, dataset_id: int) -> int:
        dataset = self.repository.get_by_id(dataset_id)
        return dataset.feature_model_count

    def count_authors(self) -> int:
        return self.author_repository.count()

    def count_dsmetadata(self) -> int:
        return self.dsmetadata_repository.count()

    def get_lineage(self, dataset: DataSet) -> List[DataSet]:
        return dataset.all_versions()

    def mark_metadata_synced(self, dataset: DataSet) -> None:
        DatasetLifecycle().metadata_in_sync(dataset)
        self.repository.session.commit()

    def name_authors(self, dataset: DataSet) -> None:
        """Make an anonymous draft name its authors, the ones its private
        authorship holds: the step the request has to confirm (DS-3)."""
        try:
            self.set_visibility(dataset, DatasetVisibility.PUBLIC, confirmed=True)
            self.repository.session.commit()
        except Exception:
            self.repository.session.rollback()
            raise

    def set_visibility(
        self, dataset: DataSet, visibility: DatasetVisibility, confirmed=False
    ) -> bool:
        """Change who ``dataset`` names, through the lifecycle, which refuses
        it once published and asks for ``confirmed`` to name the authors of
        an anonymous one."""
        return DatasetLifecycle().set_visibility(
            dataset, visibility, confirmed=confirmed
        )

    def create_basic_dataset(self, user: User) -> DataSet:
        dataset = self.create(commit=False, user_id=user.id, ds_meta_data_id=None)
        return dataset

    def create_draft_from_uvl_import(
        self,
        current_user: User,
        title: str,
        uvl_content: str,
        filename: str = None,
        description: str = "",
        authors: Optional[List[dict]] = None,
        api_publisher: Optional[User] = None,
    ) -> tuple[DataSet, list]:
        """Create a draft dataset from raw UVL content.

        ``authors`` is optional. When given (already normalized by
        ``normalize_authors``) it becomes the dataset credit, which lets a
        service account publish on behalf of the real developer. When omitted
        the draft is credited to the uploading account's profile, exactly as
        before.

        ``api_publisher`` is the account whose API key made the request. It is
        recorded on the metadata so a credit given to somebody else stays
        traceable back to whoever made the claim.
        """
        clean_title = self._sanitize_person_field(title)
        if not clean_title:
            raise DatasetMetadataValidationError("Title is required.")

        if not (uvl_content or "").strip():
            raise DatasetMetadataValidationError("UVL content is required.")

        # create_local_dataset cleans the description as well. It is cleaned
        # here first so that one with nothing left after cleaning gets the
        # default text instead of an empty body.
        clean_description = (
            self.sanitize_description(description) or "Imported from flamapyIDE."
        )

        base_filename = filename or f"{clean_title}.uvl"
        safe_filename = secure_filename(base_filename) or "model.uvl"
        if not is_uvl(safe_filename):
            safe_filename = f"{safe_filename}.uvl"

        temp_root = current_user.temp_folder()
        os.makedirs(temp_root, exist_ok=True)
        import_dir = tempfile.mkdtemp(prefix="flamapy_", dir=temp_root)
        import_path = os.path.join(import_dir, safe_filename)

        try:
            with open(
                import_path, "w", encoding="utf-8", newline="\n"
            ) as imported_file:
                imported_file.write(uvl_content)

            import_form = MultiDict(
                [
                    ("title", clean_title),
                    ("description", clean_description),
                    ("publication_type", ""),
                    ("publication_doi", ""),
                ]
            )
            if authors:
                for index, author in enumerate(authors):
                    import_form.add(f"authors[{index}][name]", author["name"])
                    import_form.add(
                        f"authors[{index}][affiliation]",
                        author.get("affiliation") or "",
                    )
                    import_form.add(
                        f"authors[{index}][orcid]", author.get("orcid") or ""
                    )
            else:
                author = profile_author(getattr(current_user, "profile", None))
                if author:
                    import_form.add("authors[0][name]", author["name"])
                    import_form.add("authors[0][affiliation]", author["affiliation"])
                    import_form.add("authors[0][orcid]", author["orcid"])

            local_service = LocalDatasetService(
                dsmetadata_service=DSMetaDataService(),
                dataset_service=self,
                author_service=AuthorService(),
                feature_model_service=_required("FeatureModelService"),
                logger=logger,
            )
            dataset, ds_meta, created_fms = local_service.create_local_dataset(
                import_form,
                current_user,
                temp_root=import_dir,
            )
            if api_publisher is not None:
                ds_meta.api_publisher_user_id = api_publisher.id
                self.repository.session.commit()
            return dataset, created_fms
        except Exception:
            self.repository.session.rollback()
            raise
        finally:
            shutil.rmtree(import_dir, ignore_errors=True)

    def _normalize_text(self, value: str) -> str:
        return " ".join((value or "").strip().lower().split())

    def _normalize_orcid(self, value) -> str:
        """Normalize an ORCID coming from JSON, where the type is not a given.

        The web form only ever sends strings, but an API client can put any
        JSON value in this field. ``(value or "").strip()`` raised
        AttributeError on an int, a float, a list or a dict, and the upload
        route only catches DatasetMetadataValidationError, so the request came
        back as a 500 instead of the documented 400. Rejected explicitly here
        rather than coerced with str(), so the message names the real problem
        instead of complaining about the shape of "12345".
        """
        if value is not None and not isinstance(value, str):
            raise DatasetMetadataValidationError("ORCID must be a text value.")
        raw = (value or "").strip()
        if not raw:
            return ""
        raw = re.sub(r"^https?://orcid\.org/", "", raw, flags=re.IGNORECASE)
        return raw.upper()

    def _is_valid_orcid_checksum(self, orcid: str) -> bool:
        digits = orcid.replace("-", "")
        if not re.match(r"^\d{15}[\dX]$", digits):
            return False
        total = 0
        for idx in range(15):
            total = (total + int(digits[idx])) * 2
        remainder = total % 11
        result = (12 - remainder) % 11
        check_digit = "X" if result == 10 else str(result)
        return digits[15] == check_digit

    def _validate_orcid_format(self, orcid: str) -> str:
        """Offline ORCID validation: shape plus check digit, no network call."""
        normalized = self._normalize_orcid(orcid)
        if not normalized:
            return ""

        if not ORCID_REGEX.match(normalized):
            raise DatasetMetadataValidationError(
                "Invalid ORCID format. Expected: 0000-0000-0000-0000."
            )

        if not self._is_valid_orcid_checksum(normalized):
            raise DatasetMetadataValidationError("Invalid ORCID checksum.")

        return normalized

    def _validate_orcid(self, orcid: str) -> str:
        normalized = self._validate_orcid_format(orcid)
        if not normalized:
            return ""

        try:
            req = urllib_request.Request(
                f"https://pub.orcid.org/v3.0/{normalized}",
                headers={"Accept": "application/json"},
                method="GET",
            )
            with urllib_request.urlopen(req, timeout=5) as response:
                if response.status != 200:
                    raise DatasetMetadataValidationError(
                        f"Could not validate ORCID (status {response.status})."
                    )
        except urllib_error.HTTPError as exc:
            if exc.code == 404:
                raise DatasetMetadataValidationError("ORCID not found.")
            raise DatasetMetadataValidationError(
                f"Could not validate ORCID (status {exc.code})."
            )
        except DatasetMetadataValidationError:
            raise
        except Exception:
            raise DatasetMetadataValidationError(
                "Could not validate ORCID due to network error."
            )

        return normalized

    def _parse_tags_from_form(self, form_data) -> str:
        tags = form_data.getlist("tags[]")
        if not tags:
            raw_tags = form_data.get("tags", "")
            tags = [tag.strip() for tag in raw_tags.split(",") if tag.strip()]
        return ",".join(tags)

    def _parse_authors_from_form(self, form_data) -> list[dict]:
        authors = []
        idx = 0
        while True:
            name = form_data.get(f"authors[{idx}][name]")
            if name is None:
                break
            authors.append(
                {
                    "name": name,
                    "affiliation": form_data.get(f"authors[{idx}][affiliation]", ""),
                    "orcid": form_data.get(f"authors[{idx}][orcid]", ""),
                }
            )
            idx += 1

        if authors:
            return authors

        author_names = form_data.getlist("author_names[]")
        author_affiliations = form_data.getlist("author_affiliations[]")
        author_orcids = form_data.getlist("author_orcids[]")
        return [
            {
                "name": name,
                "affiliation": aff,
                "orcid": orcid,
            }
            for name, aff, orcid in zip(
                author_names, author_affiliations, author_orcids
            )
        ]

    def extract_authors_from_request(
        self, payload: Optional[dict], form_data
    ) -> Optional[List[dict]]:
        """Collect optional author data from an API request.

        Three shapes are accepted, in this order of precedence:
        JSON ``{"authors": [{"name": ..., "affiliation": ..., "orcid": ...}]}``,
        a form field ``authors`` holding that same JSON array, and the
        ``authors[0][name]`` form fields the web upload already uses.

        Returns None when the request carries no author data at all, which
        callers read as "keep the default behaviour".
        """
        if payload and "authors" in payload:
            return self.normalize_authors(payload.get("authors"))

        raw_authors = form_data.get("authors") if form_data is not None else None
        if raw_authors:
            try:
                decoded = json.loads(raw_authors)
            except ValueError:
                raise DatasetMetadataValidationError(
                    "The authors field must be a JSON array of author objects."
                )
            return self.normalize_authors(decoded)

        if form_data is not None:
            form_authors = self._parse_authors_from_form(form_data)
            if form_authors:
                return self.normalize_authors(form_authors)

        return None

    @staticmethod
    def sanitize_description(raw_description: str) -> str:
        """A dataset description cut down to what a stored body may hold.

        It is the platform's one allowlist, splent_framework's sanitize_html,
        which the rich_text filter the pages draw the description with runs
        too. That list holds everything the description editor writes
        (paragraphs, bold, italic, underline, lists and links) and drops
        scripts with their text, event handlers, styles and javascript:
        links. Cleaning on the way in as well keeps the stored copy, the
        search index and the record Zenodo receives free of them, and
        cleaning a cleaned body again changes nothing.
        """
        return str(sanitize_html(raw_description or "")).strip()

    @staticmethod
    def clean_publication_doi(raw_value) -> str:
        """The publication DOI a form or a request sent, trimmed.

        The dataset page links it, so an address a browser would run is
        refused with DatasetMetadataValidationError: javascript:, data: and
        every scheme but http, https and mailto, read the way is_safe_url
        reads them. A bare DOI (10.1234/abcd) has no scheme and passes.
        """
        value = (raw_value or "").strip()
        if not is_safe_url(value):
            raise DatasetMetadataValidationError(
                "The publication DOI must be a DOI, such as 10.1234/abcd, or an "
                "http or https address."
            )
        return value

    @staticmethod
    def _sanitize_person_field(value) -> str:
        """Strip anything that could make a rendered name lie.

        Author names travel to a permanent, public Zenodo record and to the
        dataset page. Unicode control and format characters are removed, which
        covers the bidirectional overrides that let "Bad‮Name" render as
        something else entirely, plus newlines and tabs that break a one-line
        credit into several. Whitespace is collapsed and the result normalized
        to NFC so visually identical names compare equal.
        """
        text = unicodedata.normalize("NFC", str(value or ""))
        cleaned = "".join(
            # Whitespace is turned into a plain space before anything is
            # dropped: a newline or a tab is a control character, and removing
            # it outright would glue "Ada\nLovelace" into "AdaLovelace".
            " " if character.isspace() else character
            for character in text
            if character.isspace()
            or unicodedata.category(character) not in {"Cc", "Cf", "Co", "Cs", "Cn"}
        )
        return " ".join(cleaned.split())

    def _assert_orcid_is_claimable(self, orcid: str, name: str) -> None:
        """Only let an API client attach an ORCID that this hub can vouch for.

        An ORCID is machine resolvable: Zenodo turns it into a link to that
        researcher's profile, permanently. Accepting one on the word of
        whoever holds an API key is enough to attribute an arbitrary record to
        a real named person. The hub cannot ask ORCID for consent, but it does
        know which ORCIDs have signed in here through ORCID's own OAuth flow,
        which proves the holder controls that identifier and gives them an
        account where they can see and contest the record. Anything else is
        refused, and the author can still be credited by name.
        """
        orcid_service = _optional("OrcidService")
        if (
            orcid_service is not None
            and orcid_service.repository.get_by_orcid_id(orcid) is not None
        ):
            return
        raise DatasetMetadataValidationError(
            f"ORCID {orcid} cannot be credited for author '{name}': it is not "
            f"linked to any account on {site_publisher().name}. Ask the author to "
            "sign in with ORCID once, or send the author without an orcid field."
        )

    def normalize_authors(
        self, raw_authors, verify_orcid_ownership: bool = True
    ) -> List[dict]:
        """Validate and clean author data coming from an API client.

        Names and affiliations are sanitized before anything else, so nothing
        that reaches Zenodo can carry control or bidi characters. ORCIDs are
        checked offline (shape plus check digit) so a publication never depends
        on orcid.org being reachable, and then checked against the ORCIDs that
        have actually authenticated on this hub, so a key holder cannot pin a
        record on a researcher who has no relationship with it. Duplicates are
        rejected the same way the web form rejects them.
        """
        if raw_authors is None:
            return []
        if not isinstance(raw_authors, list):
            raise DatasetMetadataValidationError(
                "The authors field must be a list of author objects."
            )
        if len(raw_authors) > MAX_API_AUTHORS:
            raise DatasetMetadataValidationError(
                f"Too many authors (max {MAX_API_AUTHORS})."
            )

        authors = []
        seen_author_keys = set()
        seen_orcids = set()

        for entry in raw_authors:
            if isinstance(entry, str):
                entry = {"name": entry}
            if not isinstance(entry, dict):
                raise DatasetMetadataValidationError(
                    "Each author must be an object with a name."
                )

            name = self._sanitize_person_field(entry.get("name"))
            if not name:
                raise DatasetMetadataValidationError("Each author must have a name.")
            if len(name) > AUTHOR_FIELD_MAX_LENGTH:
                raise DatasetMetadataValidationError(
                    f"Author name is too long (max {AUTHOR_FIELD_MAX_LENGTH} characters)."
                )

            affiliation = self._sanitize_person_field(entry.get("affiliation"))
            if len(affiliation) > AUTHOR_FIELD_MAX_LENGTH:
                raise DatasetMetadataValidationError(
                    f"Author affiliation is too long (max {AUTHOR_FIELD_MAX_LENGTH} characters)."
                )

            try:
                orcid = self._validate_orcid_format(entry.get("orcid"))
            except DatasetMetadataValidationError as exc:
                raise DatasetMetadataValidationError(
                    f"Invalid ORCID for author '{name}': {exc}"
                )

            if orcid and verify_orcid_ownership:
                self._assert_orcid_is_claimable(orcid, name)

            if orcid:
                if orcid in seen_orcids:
                    raise DatasetMetadataValidationError(
                        f"Duplicate author detected: ORCID {orcid} is already in the list."
                    )
                seen_orcids.add(orcid)
            else:
                author_key = (
                    self._normalize_text(name),
                    self._normalize_text(affiliation),
                )
                if author_key in seen_author_keys:
                    raise DatasetMetadataValidationError(
                        "Duplicate author detected: same name and affiliation."
                    )
                seen_author_keys.add(author_key)

            authors.append({"name": name, "affiliation": affiliation, "orcid": orcid})

        return authors

    def _apply_metadata_from_form(self, dataset: DataSet, form_data) -> None:
        # Checked before anything changes, so a refused address leaves the
        # dataset as it was.
        publication_doi = self.clean_publication_doi(form_data.get("publication_doi"))
        dataset.ds_meta_data.title = form_data.get("title", "").strip()
        dataset.ds_meta_data.description = self.sanitize_description(
            form_data.get("description", "")
        )
        dataset.ds_meta_data.publication_doi = publication_doi
        dataset.ds_meta_data.tags = self._parse_tags_from_form(form_data)

        pub_type = form_data.get("publication_type")
        if not pub_type:
            dataset.ds_meta_data.publication_type = None
            return

        try:
            dataset.ds_meta_data.publication_type = PublicationType(pub_type)
        except ValueError:
            dataset.ds_meta_data.publication_type = PublicationType.OTHER

    def _get_requested_dataset_type(self, form_data, default: str = "draft") -> str:
        dataset_type = (form_data.get("dataset_type") or default).strip()
        allowed_types = {"draft", "zenodo", "zenodo_anonymous"}
        if dataset_type not in allowed_types:
            raise DatasetMetadataValidationError(
                f"Invalid dataset type '{dataset_type}'. Allowed values: draft, zenodo, zenodo_anonymous."
            )
        return dataset_type

    @staticmethod
    def _current_dataset_type(dataset: DataSet) -> str:
        """The dataset_type that reflects a dataset as it is.

        The default when editing, so a request that omits dataset_type
        changes neither the publication nor who the dataset names: a
        published one stays zenodo or zenodo_anonymous, an anonymous draft
        stays anonymous (zenodo_anonymous names that, before publication).
        """
        meta = dataset.ds_meta_data
        if meta.dataset_anonymous:
            return "zenodo_anonymous"
        if meta.dataset_doi:
            return "zenodo"
        return "draft"

    @staticmethod
    def _find_dataset_hubfile(dataset: DataSet, hubfile_id):
        """Return the hubfile with ``hubfile_id`` if it belongs to ``dataset``."""
        target = int(hubfile_id)
        return next(
            (hubfile for hubfile in dataset.files() if hubfile.id == target), None
        )

    def replace_hubfile(self, dataset: DataSet, hubfile_id, file_storage):
        """Swap the content of a draft dataset's UVL file with a new upload.

        Published datasets are versioned instead (a new linked dataset), so this
        refuses to edit them in place — that would desync the Zenodo deposition.
        The file keeps its stored name; only its content (and checksum/size) and
        the derived domain artefacts (fact label, flamapy transform) change.
        """
        if dataset.ds_meta_data.dataset_doi:
            raise DatasetMetadataUpdateError(
                "Published datasets are versioned, not edited in place. Create a new version instead."
            )

        hubfile = self._find_dataset_hubfile(dataset, hubfile_id)
        if hubfile is None:
            raise DatasetMetadataValidationError(
                "The file does not belong to this dataset."
            )

        if not (file_storage and is_uvl(file_storage.filename)):
            raise DatasetMetadataValidationError("A .uvl file is required.")

        hubfile_service = _required("HubfileService")
        dest_path = hubfile.get_full_path()
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        file_storage.save(dest_path)

        hubfile.checksum = hubfile_service.calculate_checksum(dest_path)
        hubfile.size = os.path.getsize(dest_path)
        self.repository.session.commit()

        # Re-run the domain processing the creation signal would have triggered,
        # now against the replaced content (fact label + flamapy transform).
        hubfile_service.notify_changed(hubfile)
        return hubfile

    def create_new_version(
        self, dataset: DataSet, file_storage, current_user, zenodo_service
    ):
        """Publish a new version of a published dataset with a replaced UVL.

        Uses Zenodo's newversion action so the new version gets its own DOI within
        the same concept lineage, and records a new local dataset linked to the
        previous one via dataset_origin_id. Drafts are replaced in place instead.
        """
        meta = dataset.ds_meta_data
        if not (meta.dataset_doi and meta.deposition_id):
            raise DatasetMetadataUpdateError(
                "Only published datasets are versioned. Replace the file directly for drafts."
            )
        if dataset.status == DatasetStatus.WITHDRAWN.value:
            raise DatasetStateError(
                "A withdrawn dataset gets no new version: its DOI answers with "
                "a tombstone."
            )
        self._reject_if_superseded(dataset)
        if not (file_storage and is_uvl(file_storage.filename)):
            raise DatasetMetadataValidationError("A .uvl file is required.")

        # The clone is committed before Zenodo is touched (the file ingest needs
        # a real dataset id on disk), so every failure past this point has to
        # remove it again. An abandoned clone would sit in the lineage forever,
        # with no DOI, and the lineage endpoints would advertise it.
        #
        # Only up to the point of no return, though. publish_deposition mints a
        # permanent public DOI that nobody can withdraw, so once it has been
        # called the clone is the only local trace of a real Zenodo record and
        # deleting it would strand that record forever.
        new_dataset = self._clone_as_new_version(dataset, current_user)
        lifecycle = DatasetLifecycle()
        published = False
        new_deposition_id = None
        try:
            self._claim_sole_successor(dataset, new_dataset)
            self._attach_uvl_file(new_dataset, file_storage)
            # Never a version with nothing in it: Zenodo is not called, and
            # the clone goes (DL-4).
            if not new_dataset.files():
                raise DatasetMetadataValidationError(
                    "The new version has no file: the UVL model could not be "
                    "stored, so nothing was published."
                )
            lifecycle.start_publication(new_dataset)
            self.repository.session.commit()

            new_deposition_id = zenodo_service.create_new_version_draft(
                meta.deposition_id
            )
            zenodo_service.delete_all_deposition_files(new_deposition_id)
            zip_path = self.zip_dataset(new_dataset)
            try:
                zenodo_service.upload_zip(new_dataset, new_deposition_id, zip_path)
            finally:
                if zip_path and os.path.exists(zip_path):
                    shutil.rmtree(os.path.dirname(zip_path), ignore_errors=True)

            new_metadata = zenodo_service.build_metadata(
                new_dataset,
                anonymous=new_dataset.is_anonymous(),
                version=new_dataset.dataset_version,
            )
            zenodo_service.update_draft_metadata(new_deposition_id, new_metadata)

            # Committed before the irreversible call, not after it. The
            # deposition id is the only handle that ties the local row to the
            # Zenodo record, and everything between here and the DOI commit can
            # fail. Writing it first means a crash at any point leaves a row
            # that names the deposition, which is what makes reconciliation
            # possible at all.
            lifecycle.record_deposition(new_dataset, new_deposition_id)
            self.repository.session.commit()

            zenodo_service.publish_deposition(new_deposition_id)
            published = True

            new_doi = zenodo_service.get_doi(new_deposition_id)
            if not new_doi:
                raise DatasetMetadataUpdateError(
                    "Zenodo did not return a DOI for the new version."
                )

            lifecycle.publication_succeeded(new_dataset, new_doi)
            self.repository.session.commit()
        except Exception:
            if published:
                self._preserve_published_version(new_dataset, new_deposition_id)
            else:
                self._discard_unpublished_version(new_dataset)
            raise

        # Same lineage, same concept DOI. Zenodo returns it on the new version
        # too; the previous version's value is the fallback when it does not.
        # Deliberately after the commit above and deliberately non-fatal: the
        # DOI is already minted and stored, so nothing here may turn a
        # successful publication into an error for the client.
        self.resolve_and_store_concept_doi(
            new_dataset,
            zenodo_service,
            new_deposition_id,
            fallback=dataset.get_concept_doi(),
            propagate=True,
        )
        return new_dataset

    @staticmethod
    def _reject_if_superseded(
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
        raise DatasetMetadataUpdateError(
            f"Dataset {dataset.id} has already been superseded by version {newest.dataset_version} "
            f"(dataset {newest.id}). Create the new version from the newest one."
        )

    def _claim_sole_successor(self, origin: DataSet, candidate: DataSet) -> None:
        """Re-run the branch check once the clone row is visible to everyone.

        The pre-check runs before the clone is committed, so two concurrent
        requests can both pass it. After the commit each of them can see the
        other, and the lowest id wins: a rival clone created before ours makes
        us back off, while one created after ours will back off itself. Exactly
        one request goes on to mint a Zenodo version.
        """
        self.repository.session.expire(origin, ["dataset_versions"])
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

    def _preserve_published_version(
        self, dataset: DataSet, deposition_id: Optional[int]
    ) -> None:
        """Keep a clone whose Zenodo deposition was already published.

        The counterpart of _discard_unpublished_version, for the window between
        publish_deposition and the DOI commit. A public DOI exists by now and
        holds the user's files, so the local row must survive even though the
        request is about to fail: it is the only thing that records which
        deposition the record lives in. The row is left with its deposition id
        and no DOI, which is exactly the shape an operator can reconcile.

        Never raises, for the same reason as the discard path.
        """
        dataset_id = getattr(dataset, "id", None)
        try:
            self.repository.session.rollback()
            fresh = self.repository.get_by_id(dataset_id) if dataset_id else None
            if fresh is not None and fresh.ds_meta_data:
                if not fresh.ds_meta_data.deposition_id and deposition_id:
                    # The pre-publication commit is expected to have stored
                    # this already. Restore it if anything rolled it back,
                    # because losing it is what makes the record
                    # unreconcilable.
                    DatasetLifecycle.record_deposition(fresh, deposition_id)
                # Failed, with the deposition named: the state an operator
                # reconciles from, and one nobody can publish twice.
                DatasetLifecycle().publication_failed(fresh)
                self.repository.session.commit()
        except Exception as exc:  # noqa: BLE001 - the original failure matters more
            self.repository.session.rollback()
            logger.error(
                "[VERSION] Could not record deposition %s on version %s: %s",
                deposition_id,
                dataset_id,
                exc,
            )

        logger.error(
            "[VERSION] Deposition %s was PUBLISHED at Zenodo but version %s could not be completed. "
            "The DOI is permanent and the local row was kept on purpose so the two can be reconciled. "
            "Do not delete dataset %s.",
            deposition_id,
            dataset_id,
            dataset_id,
        )

    def _discard_unpublished_version(self, dataset: DataSet) -> None:
        """Remove a version clone that never made it to Zenodo.

        Best effort and never raises: the caller is already propagating the
        real failure, and leaving the half-created row behind is worse than a
        failed cleanup because it becomes a permanent phantom in the lineage.

        Refuses to delete anything that carries a deposition id or a DOI. Both
        mean Zenodo already knows about this row, and a Zenodo record whose
        local trace has been erased can never be reconciled. The check is
        deliberately made against freshly read, committed state: the rollback
        below throws away every uncommitted attribute, so reading the in-memory
        object here would answer about values that no longer exist.
        """
        dataset_id = getattr(dataset, "id", None)
        owner_id = getattr(dataset, "user_id", None)
        try:
            self.repository.session.rollback()
            fresh = self.repository.get_by_id(dataset_id) if dataset_id else None
            if fresh is None:
                return
            if fresh.ds_meta_data and (
                fresh.ds_meta_data.dataset_doi or fresh.ds_meta_data.deposition_id
            ):
                # Zenodo has seen this one. Keeping a phantom in the lineage is
                # recoverable; erasing the only pointer to a public record is not.
                logger.error(
                    "[VERSION] Refusing to discard version %s: it already points at deposition %s (DOI %s).",
                    dataset_id,
                    fresh.ds_meta_data.deposition_id,
                    fresh.ds_meta_data.dataset_doi,
                )
                return
            meta = fresh.ds_meta_data
            self.repository.session.delete(fresh)
            if meta is not None:
                self.repository.session.delete(meta)
            self.repository.session.commit()
            logger.info(
                "[VERSION] Discarded unpublished version %s after a failed publication",
                dataset_id,
            )
        except Exception as exc:  # noqa: BLE001 - cleanup must not mask the original failure
            self.repository.session.rollback()
            logger.error(
                "[VERSION] Could not discard unpublished version %s: %s",
                dataset_id,
                exc,
            )
            return

        if dataset_id and owner_id:
            shutil.rmtree(
                self._dataset_storage_dir(owner_id, dataset_id), ignore_errors=True
            )

    """
        Concept DOI (Zenodo lineage identifier)
    """

    def resolve_and_store_concept_doi(
        self,
        dataset: DataSet,
        zenodo_service,
        deposition_id: int,
        fallback: Optional[str] = None,
        propagate: bool = False,
    ) -> Optional[str]:
        """Read the concept DOI from Zenodo and persist it.

        Never fatal, for real: by the time this runs the version DOI is already
        minted at Zenodo and already committed locally, so no failure here may
        reach the client. A Zenodo hiccup, a deposition without a conceptdoi, a
        lock timeout on the UPDATE, a dropped connection: all of them leave the
        column null and everything else keeps working. Every exit path that
        touched the session leaves it clean for the caller.

        ``propagate`` backfills the rest of the lineage. It is only true when
        the deposition really belongs to the lineage's Zenodo concept, which is
        the case for the newversion action. A first publication creates a brand
        new deposition in its own concept, so it speaks only for itself.
        """
        concept_doi = None
        try:
            concept_doi = zenodo_service.get_concept_doi(deposition_id)
        except Exception as exc:  # noqa: BLE001 - the DOI is already minted, do not fail the publish
            logger.warning(
                "[ZENODO] Could not read the concept DOI of deposition %s: %s",
                deposition_id,
                exc,
            )

        if not isinstance(concept_doi, str) or not concept_doi.strip():
            concept_doi = fallback

        if not isinstance(concept_doi, str) or not concept_doi.strip():
            logger.info(
                "[ZENODO] No concept DOI available for deposition %s", deposition_id
            )
            return None

        try:
            return self.store_concept_doi(
                dataset, concept_doi.strip(), propagate=propagate
            )
        except Exception as exc:  # noqa: BLE001 - the version DOI is already committed, never fail here
            logger.error(
                "[ZENODO] Could not persist the concept DOI of deposition %s: %s",
                deposition_id,
                exc,
            )
            try:
                self.repository.session.rollback()
            except Exception:  # noqa: BLE001 - a broken session must not surface either
                logger.exception(
                    "[ZENODO] Could not roll back after a failed concept DOI write"
                )
            return None

    def store_concept_doi(
        self, dataset: DataSet, concept_doi: str, propagate: bool = True
    ) -> str:
        """Persist the concept DOI on a dataset, optionally across its lineage.

        The value always lands on ``dataset`` itself, overwriting whatever was
        there. It comes from the deposition that dataset actually points at, so
        it is the authoritative answer for that row: a stale value inherited
        from somewhere else would advertise a Zenodo concept the record is not
        in, and nothing would ever correct it.

        Other versions of the lineage are only backfilled when they have none.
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

        if propagate:
            for version in dataset.all_versions():
                if version.id == dataset.id:
                    continue
                current = version.ds_meta_data.dataset_concept_doi
                if not current:
                    version.ds_meta_data.dataset_concept_doi = concept_doi
                elif current != concept_doi:
                    logger.warning(
                        "[ZENODO] Version %s of the lineage carries concept DOI %s, not %s; left untouched",
                        version.id,
                        current,
                        concept_doi,
                    )

        self.repository.session.commit()
        return concept_doi

    """
        Version lineage
    """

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

    """
        Ownership
    """

    @staticmethod
    def _dataset_storage_dir(user_id: int, dataset_id: int) -> str:
        return dataset_storage_dir(user_id, dataset_id)

    def request_ownership_transfer(
        self,
        dataset: DataSet,
        current_owner: User,
        new_owner: User,
        message: Optional[str] = None,
    ) -> DatasetTransferRequest:
        """Offer a dataset lineage to another account, pending their answer.

        Nothing moves here. A published dataset carries a permanent Zenodo DOI
        and appears in its owner's public listings, so an account that never
        asked for it must be able to say no; otherwise any key holder could
        publish a record crediting a real person and then drop it on them.
        The offer is created, the recipient is told, and ownership moves only
        when they accept.
        """
        lineage = self.get_lineage(dataset)
        self._assert_lineage_is_transferable(dataset, lineage, current_owner, new_owner)

        blocking = self.transfer_request_repository.get_pending_for_datasets(
            [version.id for version in lineage]
        )
        if blocking:
            raise DatasetOwnershipError(
                f"A transfer of this dataset is already pending (transfer {blocking[0].id}). "
                "Cancel it before opening another one."
            )

        clean_message = self._sanitize_person_field(message)[:500] if message else None
        transfer = self.transfer_request_repository.create(
            dataset_id=dataset.id,
            from_user_id=current_owner.id,
            to_user_id=new_owner.id,
            status=DatasetTransferStatus.PENDING,
            message=clean_message,
        )
        logger.info(
            "[TRANSFER] Offer %s created for lineage %s from user %s to user %s",
            transfer.id,
            [version.id for version in lineage],
            current_owner.id,
            new_owner.id,
        )
        self._notify_transfer_offer(transfer, dataset, current_owner, new_owner)
        return transfer

    def accept_ownership_transfer(
        self, transfer: DatasetTransferRequest, recipient: User
    ) -> List[DataSet]:
        """Accept a pending offer and move the whole lineage."""
        if not transfer.is_pending():
            raise DatasetOwnershipError(
                f"This transfer is already {transfer.status.value}."
            )
        if transfer.to_user_id != recipient.id:
            raise DatasetOwnershipError(
                "Only the account the dataset was offered to can accept it."
            )

        dataset = self.repository.get_by_id(transfer.dataset_id)
        if dataset is None:
            raise DatasetOwnershipError("The dataset offered no longer exists.")

        sender = dataset.user
        if dataset.user_id != transfer.from_user_id:
            raise DatasetOwnershipError(
                "The dataset changed owner after the offer was made."
            )

        lineage = self.transfer_ownership(dataset, recipient)
        transfer.status = DatasetTransferStatus.ACCEPTED
        transfer.resolved_at = datetime.now(pytz.utc)
        self.transfer_request_repository.session.commit()
        self._notify_transfer_resolution(
            transfer, dataset, sender, recipient, "accepted"
        )
        return lineage

    def decline_ownership_transfer(
        self, transfer: DatasetTransferRequest, recipient: User
    ) -> DatasetTransferRequest:
        """Refuse a pending offer. Nothing changes owner."""
        if not transfer.is_pending():
            raise DatasetOwnershipError(
                f"This transfer is already {transfer.status.value}."
            )
        if transfer.to_user_id != recipient.id:
            raise DatasetOwnershipError(
                "Only the account the dataset was offered to can decline it."
            )

        transfer.status = DatasetTransferStatus.DECLINED
        transfer.resolved_at = datetime.now(pytz.utc)
        self.transfer_request_repository.session.commit()
        dataset = self.repository.get_by_id(transfer.dataset_id)
        self._notify_transfer_resolution(
            transfer, dataset, transfer.from_user, recipient, "declined"
        )
        return transfer

    def cancel_ownership_transfer(
        self, transfer: DatasetTransferRequest, sender: User
    ) -> DatasetTransferRequest:
        """Withdraw an offer that has not been answered yet."""
        if not transfer.is_pending():
            raise DatasetOwnershipError(
                f"This transfer is already {transfer.status.value}."
            )
        if transfer.from_user_id != sender.id:
            raise DatasetOwnershipError(
                "Only the account that offered the dataset can cancel the transfer."
            )

        transfer.status = DatasetTransferStatus.CANCELLED
        transfer.resolved_at = datetime.now(pytz.utc)
        self.transfer_request_repository.session.commit()
        return transfer

    def get_transfer_request(
        self, transfer_id: int
    ) -> Optional[DatasetTransferRequest]:
        return self.transfer_request_repository.get_by_id(transfer_id)

    def get_transfer_requests_for_user(
        self, user_id: int, status: Optional[str] = None
    ):
        parsed_status = None
        if status:
            try:
                parsed_status = DatasetTransferStatus(status)
            except ValueError:
                raise DatasetOwnershipError(
                    "Unknown transfer status. Use one of: "
                    + ", ".join(member.value for member in DatasetTransferStatus)
                )
        return self.transfer_request_repository.get_involving_user(
            user_id, parsed_status
        )

    def _assert_lineage_is_transferable(
        self,
        dataset: DataSet,
        lineage: List[DataSet],
        current_owner: User,
        new_owner: User,
    ) -> None:
        if new_owner.id == current_owner.id:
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

    def _notify_transfer_offer(
        self,
        transfer: DatasetTransferRequest,
        dataset: DataSet,
        sender: User,
        recipient: User,
    ) -> None:
        """Tell the recipient a dataset is waiting for their answer.

        Best effort. A mail outage must not block the offer, which is visible
        through the transfers endpoint either way.
        """
        site = site_publisher().name
        body = (
            f"Account {sender.id} on {site} wants to transfer the dataset "
            f'"{dataset.ds_meta_data.title}" (dataset {dataset.id}) and all of its versions to you.\n\n'
            f"Nothing has changed yet. Accept or decline transfer {transfer.id} "
            f"through the API of {site} to answer."
        )
        self._send_transfer_email(
            recipient, f"A dataset on {site} has been offered to you", body
        )

    def _notify_transfer_resolution(
        self,
        transfer: DatasetTransferRequest,
        dataset: Optional[DataSet],
        sender: Optional[User],
        recipient: User,
        outcome: str,
    ) -> None:
        if sender is None:
            return
        title = (
            dataset.ds_meta_data.title
            if dataset is not None
            else f"dataset {transfer.dataset_id}"
        )
        body = f'Account {recipient.id} {outcome} the transfer of "{title}" (transfer {transfer.id}).'
        self._send_transfer_email(
            sender,
            f"Your dataset transfer on {site_publisher().name} was {outcome}",
            body,
        )

    @staticmethod
    def _send_transfer_email(user: Optional[User], subject: str, body: str) -> None:
        recipient_email = getattr(user, "email", None)
        if not recipient_email:
            return
        try:
            mail_service = _optional("MailService")
            if mail_service is None:
                return
            mail_service.send(recipient_email, subject, body)
        except Exception as exc:  # noqa: BLE001 - notification is not part of the transaction
            logger.warning("[TRANSFER] Could not notify %s: %s", recipient_email, exc)

    def transfer_ownership(self, dataset: DataSet, new_owner: User) -> List[DataSet]:
        """Move a dataset and its whole version lineage to another account.

        The lineage moves as a unit on purpose. Versioning requires owning the
        node being versioned, and every file lives under
        ``uploads/user_<owner>/dataset_<id>``, so moving a single node would
        scatter one logical record across two accounts and leave the rest of
        the chain unversionable by either of them.

        Returns the moved lineage, oldest first.
        """
        lineage = self.get_lineage(dataset)
        previous_owner = dataset.user
        previous_owner_id = dataset.user_id
        self._assert_lineage_is_transferable(
            dataset, lineage, previous_owner, new_owner
        )

        moved_directories = []
        try:
            for version in lineage:
                source_dir = self._dataset_storage_dir(previous_owner_id, version.id)
                target_dir = self._dataset_storage_dir(new_owner.id, version.id)
                if not os.path.isdir(source_dir):
                    continue
                if os.path.exists(target_dir):
                    raise DatasetOwnershipError(
                        f"The target account already has storage for dataset {version.id}."
                    )
                os.makedirs(os.path.dirname(target_dir), exist_ok=True)
                shutil.move(source_dir, target_dir)
                moved_directories.append((source_dir, target_dir))

            for version in lineage:
                version.user_id = new_owner.id
            self.repository.session.commit()
        except Exception:
            self.repository.session.rollback()
            self._undo_directory_moves(moved_directories)
            raise

        logger.info(
            "[TRANSFER] Lineage %s moved from user %s to user %s",
            [version.id for version in lineage],
            previous_owner_id,
            new_owner.id,
        )
        return lineage

    @staticmethod
    def _undo_directory_moves(moved_directories) -> None:
        for source_dir, target_dir in reversed(moved_directories):
            try:
                shutil.move(target_dir, source_dir)
            except OSError as exc:  # noqa: PERF203 - best effort, the original error matters more
                logger.error(
                    "[TRANSFER] Could not restore %s after a failed transfer: %s",
                    source_dir,
                    exc,
                )

    def _clone_as_new_version(self, source: DataSet, current_user) -> DataSet:
        src = source.ds_meta_data
        # dataset_concept_doi is deliberately not copied. Zenodo decides which
        # concept a deposition belongs to, and it has not been asked yet; the
        # value is written after publication from the deposition the clone
        # actually got. Copying it up front would leave a wrong, permanent
        # concept DOI behind on any clone that ends up in its own deposition.
        new_meta = DSMetaDataService().create(
            title=src.title,
            description=src.description,
            publication_type=src.publication_type,
            publication_doi=src.publication_doi,
            api_publisher_user_id=src.api_publisher_user_id,
            tags=src.tags,
            dataset_anonymous=src.dataset_anonymous,
            private_authors=src.private_authors,
            metadata_synced=True,
        )
        author_service = AuthorService()
        for author in src.authors:
            author_service.create(
                ds_meta_data_id=new_meta.id,
                name=author.name,
                affiliation=author.affiliation,
                orcid=author.orcid,
            )
        # A draft until it is published, with the visibility of the version
        # it comes from: a version cannot change who the record names.
        return self.repository.create(
            user_id=current_user.id,
            ds_meta_data_id=new_meta.id,
            dataset_version=(source.dataset_version or 1) + 1,
            dataset_origin_id=source.id,
            status=DatasetStatus.DRAFT.value,
            visibility=source.get_visibility().value,
        )

    def _attach_uvl_file(self, dataset: DataSet, file_storage) -> None:
        stage_dir = tempfile.mkdtemp()
        try:
            file_storage.save(
                os.path.join(stage_dir, secure_filename(file_storage.filename))
            )
            created = _required("FeatureModelService").create_from_uvl_files(
                dataset, base_dir=stage_dir
            )
            dataset.feature_model_count = len(created)
            self.repository.session.commit()
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)

    def _replace_authors_from_form(self, dataset: DataSet, form_data) -> None:
        """Replace the authors with the form's, checked. Those of an
        anonymous dataset go to its private authorship (DS-3)."""
        authors = self._parse_authors_from_form(form_data)
        seen_author_keys = set()
        seen_orcids = set()
        anonymous = bool(dataset.ds_meta_data.dataset_anonymous)
        concealed = []

        dataset.ds_meta_data.authors.clear()

        for author in authors:
            name = (author.get("name") or "").strip()
            if not name:
                continue

            affiliation = (author.get("affiliation") or "").strip()
            normalized_name = self._normalize_text(name)
            normalized_affiliation = self._normalize_text(affiliation)
            normalized_orcid = self._normalize_orcid(author.get("orcid"))

            if normalized_orcid:
                if normalized_orcid in seen_orcids:
                    raise DatasetMetadataValidationError(
                        f"Duplicate author detected: ORCID {normalized_orcid} is already in the list."
                    )
                seen_orcids.add(normalized_orcid)
            else:
                author_key = (normalized_name, normalized_affiliation)
                if author_key in seen_author_keys:
                    raise DatasetMetadataValidationError(
                        "Duplicate author detected: same name and affiliation."
                    )
                seen_author_keys.add(author_key)

            try:
                sanitized_orcid = self._validate_orcid(author.get("orcid"))
            except DatasetMetadataValidationError as exc:
                raise DatasetMetadataValidationError(
                    f"Invalid ORCID for author '{name}': {exc}"
                )

            if anonymous:
                concealed.append(
                    {"name": name, "affiliation": affiliation, "orcid": sanitized_orcid}
                )
                continue
            new_author = self.author_repository.create(
                commit=False,
                name=name,
                affiliation=affiliation,
                orcid=sanitized_orcid,
                ds_meta_data_id=dataset.ds_meta_data.id,
            )
            dataset.ds_meta_data.authors.append(new_author)

        if anonymous:
            dataset.ds_meta_data.private_authors = concealed or None

    def _sync_metadata_in_zenodo_if_needed(
        self, dataset: DataSet, zenodo_service
    ) -> None:
        if not dataset.ds_meta_data.dataset_doi:
            return

        deposition_id = dataset.ds_meta_data.deposition_id
        if not deposition_id:
            raise DatasetMetadataUpdateError(
                "Dataset is synchronized but missing Zenodo deposition_id."
            )

        metadata = zenodo_service.build_metadata(
            dataset, anonymous=dataset.ds_meta_data.dataset_anonymous
        )
        zenodo_service.update_deposition(deposition_id, metadata)

    def publish(self, dataset: DataSet, zenodo_service=None) -> str:
        """Publish a draft at its publisher, and answer the DOI it got.

        The one way a dataset is published (DS-4): the web's publish step,
        the API's and the retry of a failed publication all come here, never
        an upload or an edit. The DOI is permanent, so the lifecycle refuses
        a dataset that is already published or being published, and the
        deposition id is committed as soon as the publisher gives it, the
        handle that ties the two together if anything after it fails.

        Whether the record names its authors is read from the dataset, never
        from the request (DS-3).
        """
        zenodo_service = zenodo_service or _required("ZenodoService")
        lifecycle = DatasetLifecycle()
        lifecycle.start_publication(dataset)
        self.repository.session.commit()
        try:
            deposition = zenodo_service.create_new_deposition(
                dataset, anonymous=dataset.is_anonymous()
            )
            deposition_id = deposition.get("id")
            if not deposition_id:
                raise DatasetMetadataUpdateError(
                    "Zenodo did not return a deposition id."
                )
            lifecycle.record_deposition(dataset, deposition_id)
            self.repository.session.commit()
            logger.info(f"[ZENODO] Deposition created with ID: {deposition_id}")

            zip_path = self.zip_dataset(dataset)
            try:
                zenodo_service.upload_zip(dataset, deposition_id, zip_path)
            finally:
                if zip_path and os.path.exists(zip_path):
                    shutil.rmtree(os.path.dirname(zip_path), ignore_errors=True)

            zenodo_service.publish_deposition(deposition_id)
            doi = zenodo_service.get_doi(deposition_id)
            if not doi:
                raise DatasetMetadataUpdateError(
                    "Zenodo did not return a DOI after publishing."
                )
            lifecycle.publication_succeeded(dataset, doi)
            self.repository.session.commit()
        except Exception:
            self.repository.session.rollback()
            self._mark_publication_failed(dataset)
            raise

        logger.info(f"[ZENODO] Dataset {dataset.id} published with DOI: {doi}")
        # Concept DOI: the permanent handle of the lineage. Best effort, the
        # record is already published if Zenodo does not return it.
        self.resolve_and_store_concept_doi(dataset, zenodo_service, deposition_id)
        dataset_published.send(current_app._get_current_object(), dataset=dataset)
        return doi

    def _mark_publication_failed(self, dataset: DataSet) -> None:
        """Leave a publication that stopped half way as failed, so it can be
        tried again. Never raises: the caller is propagating the failure."""
        dataset_id = getattr(dataset, "id", None)
        try:
            fresh = self.repository.get_by_id(dataset_id) if dataset_id else None
            if fresh is not None:
                DatasetLifecycle().publication_failed(fresh)
                self.repository.session.commit()
        except Exception as exc:  # noqa: BLE001 - the original failure matters more
            self.repository.session.rollback()
            logger.error(
                "[ZENODO] Could not mark dataset %s as failed: %s", dataset_id, exc
            )

    @staticmethod
    def _requested_visibility(dataset_type: str) -> DatasetVisibility:
        """Who a dataset of this type names. Before publication the type is
        only that: an upload or an edit never publishes (DS-4)."""
        if dataset_type == "zenodo_anonymous":
            return DatasetVisibility.ANONYMOUS
        return DatasetVisibility.PUBLIC

    @staticmethod
    def _confirms_naming(form_data) -> bool:
        """Whether the request confirms that an anonymous draft names its
        authors from now on (DS-3)."""
        value = (form_data.get(CONFIRM_NAMED_FIELD) or "").strip().lower()
        return value in {"1", "true", "yes", "on"}

    def update_metadata_from_request(
        self, dataset: DataSet, form_data, zenodo_service=None
    ) -> dict:
        """Save the edit form (or an API edit) on ``dataset``.

        Before publication the type says who the dataset names, and nothing
        is published: that is a step of its own (publish). After it, the
        type and the anonymity stay as they were published (DS-4), and the
        new metadata goes to the publisher, or waits as sync_pending while
        the publisher cannot be reached.
        """
        lifecycle = DatasetLifecycle()
        was_published = bool(dataset.ds_meta_data.dataset_doi)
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
            current_type = self._current_dataset_type(dataset)
            dataset_type = self._get_requested_dataset_type(
                form_data, default=current_type
            )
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
                    self._requested_visibility(dataset_type),
                    confirmed=self._confirms_naming(form_data),
                )
            self._apply_metadata_from_form(dataset, form_data)
            self._replace_authors_from_form(dataset, form_data)
            dataset.updated_at = datetime.now(pytz.utc)
            if was_published:
                if zenodo_service is None:
                    raise DatasetMetadataUpdateError(
                        "Zenodo service is required to synchronize the dataset."
                    )
                try:
                    self._sync_metadata_in_zenodo_if_needed(dataset, zenodo_service)
                    lifecycle.metadata_in_sync(dataset)
                except _zenodo_unavailable_errors():
                    lifecycle.metadata_out_of_sync(dataset)
                    sync_deferred = True
                    logger.warning(
                        "Zenodo unavailable while updating metadata for dataset %s. Changes saved locally.",
                        getattr(dataset, "id", "unknown"),
                    )
            self.repository.session.commit()
            return {
                "metadata_synced": bool(dataset.ds_meta_data.metadata_synced),
                "sync_deferred": sync_deferred,
            }
        except DatasetMetadataValidationError:
            self.repository.session.rollback()
            raise
        except DatasetMetadataUpdateError:
            self.repository.session.rollback()
            raise
        except Exception as exc:
            self.repository.session.rollback()
            raise DatasetMetadataUpdateError(str(exc))

    def update_dsmetadata(self, id, **kwargs):
        return self.dsmetadata_repository.update(id, **kwargs)

    def zip_dataset(self, dataset: DataSet) -> str:
        dataset_dir = dataset_storage_dir(dataset.user_id, dataset.id)

        temp_dir = tempfile.mkdtemp()
        zip_path = os.path.join(temp_dir, f"dataset_{dataset.id}.zip")

        with ZipFile(zip_path, "w") as zipf:
            for subdir, _, files in os.walk(dataset_dir):
                for file in files:
                    full_path = os.path.join(subdir, file)
                    relative_path = os.path.relpath(full_path, dataset_dir)
                    zipf.write(full_path, arcname=relative_path)

        return zip_path

    def delete_dataset(self, dataset: DataSet) -> None:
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

        try:
            # The storage root is the same one the files were written to.
            storage.discard_after_commit(
                db.session(), dataset_storage_dir(user_id, dataset_id)
            )

            # Delete view and download records for all hubfiles in this dataset
            hubfile_service = _optional("HubfileService")
            if hubfile_service is not None:
                hubfile_service.delete_records_of([hf.id for hf in dataset.files()])

            # Delete dataset view and download records
            db.session.query(DSViewRecord).filter(
                DSViewRecord.dataset_id == dataset_id
            ).delete(synchronize_session=False)
            db.session.query(DSDownloadRecord).filter(
                DSDownloadRecord.dataset_id == dataset_id
            ).delete(synchronize_session=False)

            # Feature models and hubfiles go with it (their features declare
            # those backrefs with delete cascades), and so does its metadata,
            # authors and all: left behind, it answered DOI lookups for a
            # dataset that no longer existed (DL-2).
            meta = dataset.ds_meta_data
            db.session.delete(dataset)
            if meta is not None:
                db.session.delete(meta)
            db.session.commit()
            current_app.logger.info(f"Dataset {dataset_id} deleted successfully")

            # Best-effort side effects: the dataset row is already gone, so a
            # failure here must not roll back the deletion. The search index
            # and the statistics listen to dataset-deleted, so this feature
            # imports neither.
            try:
                dataset_deleted.send(
                    current_app._get_current_object(),
                    dataset_id=dataset_id,
                    user_id=user_id,
                )
            except Exception as exc:
                current_app.logger.warning(
                    f"A listener failed after deleting dataset {dataset_id}: {exc}"
                )

        except SQLAlchemyError as exc:
            db.session.rollback()
            current_app.logger.exception(
                f"Database error deleting dataset {dataset_id}: {exc}"
            )
            raise DatasetMetadataUpdateError(f"Could not delete dataset: {str(exc)}")
        except Exception as exc:
            db.session.rollback()
            current_app.logger.exception(f"Error deleting dataset {dataset_id}: {exc}")
            raise DatasetMetadataUpdateError(f"Could not delete dataset: {str(exc)}")

    def withdraw(
        self,
        dataset: DataSet,
        reason: str,
        code: WithdrawalReason = WithdrawalReason.OTHER,
        actor: Optional[User] = None,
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
            self.repository.session.commit()
        except Exception:
            self.repository.session.rollback()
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
        session = self.repository.session
        try:
            hubfile_service = _optional("HubfileService")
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
            dataset.updated_at = datetime.now(pytz.utc)
            storage.discard_after_commit(
                session(), dataset_storage_dir(dataset.user_id, dataset.id)
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        logger.info("[PURGE] Dataset %s purged", dataset.id)

    def upload_to_zenodo(
        self, dataset, ds_meta=None, dataset_type=None, current_user=None
    ):
        """Publish ``dataset`` on Zenodo and answer the DOI (see publish).

        The name the routes and the features stacked on top call. The type
        no longer decides the anonymity: the dataset does (DS-3), so
        ``ds_meta`` and ``dataset_type`` are only kept for the callers that
        still pass them. The temp folder of ``current_user`` goes after it.
        """
        doi = self.publish(dataset)
        if current_user is not None:
            shutil.rmtree(current_user.temp_folder(), ignore_errors=True)
        return doi

    def get_uvlhub_doi(self, dataset: DataSet) -> str:
        """Public landing URL of the dataset (/doi/<doi>).

        Inside a request it is built from the request's own host, never from
        SERVER_NAME in the app's config, which would also bind Flask's
        routing to that host. A draft has no DOI and gets ".../doi/None",
        which the API has always answered with.
        """
        doi = dataset.ds_meta_data.dataset_doi
        if has_request_context():
            if doi:
                return url_for("dataset.subdomain_index", doi=doi, _external=True)
            return f"{request.host_url.rstrip('/')}/doi/{doi}"

        # Outside a request (a command, a background task) there is no host
        # to build from, so the public one comes from the settings.
        # SERVER_NAME: the app's config, else the environment (read here only,
        # so it never binds Flask's routing to one host). PREFERRED_URL_SCHEME:
        # the environment first, since Flask's config always holds its "http"
        # default.
        config = current_app.config
        scheme = (
            os.getenv("PREFERRED_URL_SCHEME")
            or config.get("PREFERRED_URL_SCHEME")
            or "http"
        )
        server = config.get("SERVER_NAME") or os.getenv("SERVER_NAME") or "localhost"
        return f"{scheme}://{server}/doi/{doi}"

    def resolve_download_formats(self, formats: Optional[List[str]]) -> List[str]:
        if formats is None:
            return list(self.AVAILABLE_DOWNLOAD_FORMATS)

        normalized_formats = [
            fmt.strip().lower() for fmt in formats if fmt and fmt.strip()
        ]
        invalid_formats = sorted(
            set(normalized_formats) - set(self.AVAILABLE_DOWNLOAD_FORMATS)
        )
        if invalid_formats:
            raise ValueError(f"Invalid format(s): {', '.join(invalid_formats)}")

        selected_formats = [
            fmt for fmt in self.AVAILABLE_DOWNLOAD_FORMATS if fmt in normalized_formats
        ]
        if not selected_formats:
            raise ValueError("No download formats selected.")

        return selected_formats

    def zip_all_datasets(self, zip_path: str):
        self.zip_all_datasets_by_formats(zip_path, self.AVAILABLE_DOWNLOAD_FORMATS)

    def zip_all_datasets_by_formats(
        self, zip_path: str, formats: Optional[List[str]] = None
    ):
        selected_formats = self.resolve_download_formats(formats)
        uploads = storage.storage_root()
        with zipfile.ZipFile(zip_path, "w") as zipf:
            if not os.path.isdir(uploads):
                return
            for user_dir in os.listdir(uploads):
                user_path = os.path.join(uploads, user_dir)
                if not (os.path.isdir(user_path) and user_dir.startswith("user_")):
                    continue

                for dataset_dir in os.listdir(user_path):
                    dataset_path = os.path.join(user_path, dataset_dir)
                    if not (
                        os.path.isdir(dataset_path)
                        and dataset_dir.startswith("dataset_")
                    ):
                        continue
                    try:
                        dataset_id = int(dataset_dir.split("_")[1])
                    except ValueError:
                        continue
                    # Only what anyone may read: no drafts, nothing withdrawn.
                    if not self.is_public(dataset_id):
                        continue

                    for fmt in selected_formats:
                        format_path = os.path.join(dataset_path, fmt)
                        if not os.path.isdir(format_path):
                            continue

                        for subdir, _, files in os.walk(format_path):
                            for file in files:
                                full_path = os.path.join(subdir, file)
                                relative_path = os.path.relpath(full_path, format_path)
                                zipf.write(
                                    full_path,
                                    arcname=os.path.join(
                                        dataset_dir, fmt, relative_path
                                    ),
                                )

    def zip_from_storage(self, dataset, formats: Optional[List[str]] = None):
        dataset_base_path = dataset_storage_dir(dataset.user_id, dataset.id)
        selected_formats = self.resolve_download_formats(formats)

        temp_dir = tempfile.mkdtemp()
        zip_path = os.path.join(temp_dir, f"dataset_{dataset.id}.zip")
        written_files = 0

        with zipfile.ZipFile(zip_path, "w") as zipf:
            for fmt in selected_formats:
                format_path = os.path.join(dataset_base_path, fmt)
                if not os.path.isdir(format_path):
                    continue

                for subdir, _, files in os.walk(format_path):
                    for filename in files:
                        file_path = os.path.join(subdir, filename)
                        arcname = os.path.join(
                            fmt, os.path.relpath(file_path, format_path)
                        )
                        zipf.write(file_path, arcname=arcname)
                        written_files += 1

        if written_files == 0:
            current_app.logger.warning(
                f"[ZIP] No files found for selected formats in dataset {dataset.id}"
            )
            return None

        return zip_path


class AuthorService(BaseService):
    def __init__(self):
        super().__init__(AuthorRepository())


class DSDownloadRecordService(BaseService):
    def __init__(self):
        super().__init__(DSDownloadRecordRepository())

    def the_record_exists(self, dataset: DataSet, user_cookie: str):
        return self.repository.the_record_exists(dataset, user_cookie)

    def create_new_record(self, dataset: DataSet, user_cookie: str) -> DSDownloadRecord:
        return self.repository.create_new_record(dataset, user_cookie)

    def create_cookie(self, dataset: DataSet) -> str:
        user_cookie = request.cookies.get("download_cookie")
        if not user_cookie:
            user_cookie = str(uuid.uuid4())

        existing_record = self.the_record_exists(
            dataset=dataset, user_cookie=user_cookie
        )

        if not existing_record:
            self.create_new_record(dataset=dataset, user_cookie=user_cookie)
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

    def the_record_exists(self, dataset: DataSet, user_cookie: str):
        return self.repository.the_record_exists(dataset, user_cookie)

    def create_new_record(self, dataset: DataSet, user_cookie: str) -> DSViewRecord:
        return self.repository.create_new_record(dataset, user_cookie)

    def create_cookie(self, dataset: DataSet) -> str:
        user_cookie = request.cookies.get("view_cookie")
        if not user_cookie:
            user_cookie = str(uuid.uuid4())

        existing_record = self.the_record_exists(
            dataset=dataset, user_cookie=user_cookie
        )

        if not existing_record:
            self.create_new_record(dataset=dataset, user_cookie=user_cookie)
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
    def __init__(self):
        pass

    def get_human_readable_size(self, size: int) -> str:
        if size < 1024:
            return f"{size} bytes"
        elif size < 1024**2:
            return f"{round(size / 1024, 2)} KB"
        elif size < 1024**3:
            return f"{round(size / (1024**2), 2)} MB"
        else:
            return f"{round(size / (1024**3), 2)} GB"


class LocalDatasetService:
    def __init__(
        self,
        dsmetadata_service,
        dataset_service,
        author_service,
        feature_model_service,
        logger,
    ):
        self.dsmetadata_service = dsmetadata_service
        self.dataset_service = dataset_service
        self.author_service = author_service
        self.feature_model_service = feature_model_service
        self.logger = logger

    def create_local_dataset(self, form, current_user, temp_root: str = None):
        try:
            title = form.get("title")
            # The web upload and the API both land here, so this is where a
            # new dataset's description is cleaned and its publication DOI
            # checked, before anything is written.
            description = self.dataset_service.sanitize_description(
                form.get("description")
            )
            publication_type_id = form.get("publication_type")
            publication_doi = self.dataset_service.clean_publication_doi(
                form.get("publication_doi")
            )
            tags = form.getlist("tags[]")

            self.logger.info(
                f"[LOCAL] Metadata - title: {title}, description: {description}, "
                f"publication_type_id: {publication_type_id}, publication_doi: {publication_doi}, tags: {tags}"
            )

            publication_type = (
                PublicationType(publication_type_id) if publication_type_id else None
            )

            # Create DSMetaData. An anonymous upload is anonymous from the
            # start: the page, the FAIR metadata and the API read it from
            # here, and they named its authors while only the edit form set
            # the flag (DS-3).
            ds_meta = self.dsmetadata_service.create(
                title=title,
                description=description,
                publication_type=publication_type,
                publication_doi=publication_doi,
                tags=",".join(tags) if tags else "",
                metadata_synced=True,
                dataset_anonymous=form.get("dataset_type") == "zenodo_anonymous",
            )
            self.logger.info(f"[LOCAL] DSMetaData created with ID: {ds_meta.id}")

            # Create DataSet
            dataset = self.dataset_service.create(
                commit=False,
                user_id=current_user.id,
                ds_meta_data_id=ds_meta.id,
                status=DatasetStatus.DRAFT.value,
                visibility=(
                    DatasetVisibility.ANONYMOUS
                    if ds_meta.dataset_anonymous
                    else DatasetVisibility.PUBLIC
                ).value,
            )
            self.logger.info(f"[LOCAL] DataSet created with ID: {dataset.id}")

            # Create authors. Those of an anonymous dataset are its private
            # authorship, which no output reads (DS-3).
            concealed = []
            i = 0
            while True:
                name = form.get(f"authors[{i}][name]")
                if not name:
                    break
                affiliation = form.get(f"authors[{i}][affiliation]")
                orcid = form.get(f"authors[{i}][orcid]")

                if ds_meta.dataset_anonymous:
                    concealed.append(
                        {"name": name, "affiliation": affiliation, "orcid": orcid}
                    )
                else:
                    self.author_service.create(
                        ds_meta_data_id=ds_meta.id,
                        name=name,
                        affiliation=affiliation,
                        orcid=orcid,
                    )
                self.logger.info(
                    f"[LOCAL] Author #{i} added: {name}, {affiliation}, {orcid}"
                )
                i += 1
            if concealed:
                ds_meta.private_authors = concealed

            # Commit to DB
            db.session.commit()
            self.logger.info(f"[LOCAL] Dataset {dataset.id} committed to DB")

            ingest = _required("UploadIngestService")
            ingest_root = temp_root or current_user.temp_folder()
            stage_dir, staged_uvls = ingest.prepare_uvls(ingest_root)
            self.logger.info(f"[LOCAL] {len(staged_uvls)} UVLs listos en {stage_dir}")

            created_fms = self.feature_model_service.create_from_uvl_files(
                dataset, base_dir=stage_dir
            )
            dataset.feature_model_count = len(created_fms)
            db.session.commit()

            return dataset, ds_meta, created_fms

        except Exception as exc:
            db.session.rollback()
            self.logger.exception(f"[LOCAL ERROR] {exc}")
            raise
