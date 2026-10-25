"""The authors of a dataset: one validator for every channel (DL-5).

The upload form, the edit form, the REST API and the import credit authors
the same way, through AuthorValidator. The web created a dataset with its
authors unchecked, the edit asked orcid.org about every ORCID on every save
and failed when it was down, and only the API cleaned the names (A01-11,
A05-13). Now, wherever they come from:

- each name and affiliation is plain text on one line, without the control
  and format characters that make a name render as another (the
  bidirectional overrides), in NFC, and no longer than its column;
- a person's names may come apart, ``given_name`` and ``family_name``, and
  the credit then reads "Family, Given"; a name written "Family, Given" is
  read apart the same way, and any other (an organization, a single name)
  is kept as written, its names unknown;
- an ORCID iD is checked offline, its shape and its check digit, and kept
  as its 19 characters, whatever form it came in (its URL, lower case);
- the same person twice is refused: the same ORCID, or, without one, the
  same name and affiliation;
- an ORCID linked to an account here (orcid's OrcidService) makes the
  credit that account's, and so does the credit the depositor gives
  themselves ("Add myself", or the profile's author of an upload); the
  rest are co-authors, whom the depositor declares (credits.py, D18);
- a dataset names at least one author, unless it is anonymous: the forms
  ask for one, and a publication refuses a dataset without one (A11-08).

Whether orcid.org knows an iD is not asked on the way in. It is looked up
once the credit is saved, in the background, and remembered for a while
(OrcidCheck, ORCID_CHECK_FRESH): a slow or unreachable orcid.org never
refuses a credit, and the edit form warns about an iD it does not know.
An iD linked to an account here is never looked up.
"""

import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta
from urllib import error as urllib_error
from urllib import request as urllib_request

import pytz
from flask import current_app, has_app_context
from werkzeug.datastructures import MultiDict

from splent_framework.db import db

from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError
from splent_io.splent_feature_dataset.models import AUTHOR_FIELDS, Author, OrcidCheck
from splent_io.splent_feature_dataset.stacked import optional

logger = logging.getLogger(__name__)

ORCID_REGEX = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[0-9X]$")
ORCID_URL = re.compile(r"^https?://(www\.)?orcid\.org/", re.IGNORECASE)

#: The longest name, affiliation and ORCID an author may have: their columns.
AUTHOR_FIELD_MAX_LENGTH = Author.name.type.length

#: The most authors one credit names. API v1 sends fewer at once
#: (MAX_API_AUTHORS), which bounds what a request can carry.
MAX_AUTHORS = 100
MAX_API_AUTHORS = 25

#: How long what orcid.org said of an iD is taken as true. An answer that it
#: could not give is asked again the next time the iD is credited.
ORCID_CHECK_FRESH = timedelta(days=30)
#: Seconds a look at orcid.org may take.
ORCID_CHECK_TIMEOUT = 5

#: The fields of an author in a form: a row with any of them is an author.
AUTHOR_FORM_FIELDS = ("name", "given_name", "family_name", "affiliation", "orcid")

#: The values of a form's checkbox that mean yes.
YES = {"1", "true", "yes", "on"}


def clean_text(value) -> str:
    """``value`` as one line of plain text that cannot make a name lie.

    Names, affiliations and titles travel to a permanent, public record and
    to the dataset page. Unicode control and format characters are removed,
    which covers the bidirectional overrides that let "Bad‮Name" render as
    something else entirely, plus newlines and tabs that break a one-line
    credit into several. Whitespace is collapsed and the result normalized
    to NFC, so names that look the same compare equal.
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


def _compare(value) -> str:
    return " ".join((value or "").strip().lower().split())


def normalize_orcid(value) -> str:
    """An ORCID iD as it is kept, "" for none: its URL's prefix dropped, upper
    case. Anything but text is refused, since an API client can put any JSON
    value in the field, and a number read as text would be refused for its
    shape, not for what it is."""
    if value is not None and not isinstance(value, str):
        raise DatasetMetadataValidationError("ORCID must be a text value.")
    raw = (value or "").strip()
    if not raw:
        return ""
    return ORCID_URL.sub("", raw).strip("/").upper()


def orcid_checksum_ok(orcid: str) -> bool:
    """The check digit of ISO 7064 11-2 that ends every ORCID iD."""
    digits = orcid.replace("-", "")
    if not re.match(r"^\d{15}[\dX]$", digits):
        return False
    total = 0
    for digit in digits[:15]:
        total = (total + int(digit)) * 2
    result = (12 - total % 11) % 11
    return digits[15] == ("X" if result == 10 else str(result))


def check_orcid(value) -> str:
    """``value`` as an ORCID iD, checked offline, or "" for none."""
    orcid = normalize_orcid(value)
    if not orcid:
        return ""
    if not ORCID_REGEX.match(orcid):
        raise DatasetMetadataValidationError(
            "Invalid ORCID format. Expected: 0000-0000-0000-0000."
        )
    if not orcid_checksum_ok(orcid):
        raise DatasetMetadataValidationError("Invalid ORCID checksum.")
    return orcid


def credit_name(given_name: str, family_name: str) -> str:
    """The credit of a person whose names are known apart: "Family, Given"."""
    return f"{family_name}, {given_name}" if given_name else family_name


def names_of(name: str) -> tuple[str | None, str | None]:
    """The given and family names a credit says, read off "Family, Given";
    (None, None) for a credit written otherwise, which is kept as it is."""
    family, comma, given = name.partition(",")
    if not comma or "," in given or not family.strip() or not given.strip():
        return None, None
    return given.strip(), family.strip()


def linked_account(orcid: str) -> int | None:
    """The account the ORCID iD is linked to here, through orcid (an iD is
    linked once its holder signed in with it), or None, also without
    orcid."""
    if not orcid or not has_app_context():
        return None
    orcid_service = optional("OrcidService")
    if orcid_service is None:
        return None
    identity = orcid_service.repository.get_by_orcid_id(orcid)
    return getattr(identity, "user_id", None)


def profile_author(profile, user=None) -> dict | None:
    """The author a user's profile credits, or None when it has no name.

    The credit is "Surname, Name", with the names apart. The affiliation
    and the ORCID iD come from features that add them to the profile (an
    academic profile, orcid), so both are read only when the profile has
    them, and a product without those features credits the name alone. The
    affiliation is cut to what the column holds. It is the user's own
    credit (``myself``).
    """
    if profile is None:
        return None
    surname = clean_text(getattr(profile, "surname", None))
    name = clean_text(getattr(profile, "name", None))
    if not (surname or name):
        return None
    affiliation = getattr(profile, "affiliation", None)
    get_orcid = getattr(profile, "get_orcid", None)
    return {
        "name": ", ".join(part for part in (surname, name) if part),
        "given_name": name or None,
        "family_name": surname or None,
        "affiliation": (
            clean_text(affiliation)[:AUTHOR_FIELD_MAX_LENGTH]
            if isinstance(affiliation, str)
            else ""
        ),
        "orcid": (get_orcid() or "") if callable(get_orcid) else "",
        "myself": True,
    }


# ── What a request sends ─────────────────────────────────────────────────────


def authors_from_form(form) -> list[dict]:
    """The authors a form sends, in its order: ``authors[i][name]`` (or
    ``[given_name]`` and ``[family_name]``), ``[affiliation]``, ``[orcid]``
    and ``[myself]``, which the upload and edit forms send
    (assets/js/submit.js), or the ``author_names[]`` lists of an older
    client."""
    form = form if isinstance(form, MultiDict) else MultiDict(form or {})
    authors = []
    index = 0
    while True:
        prefix = f"authors[{index}]"
        if not any(f"{prefix}[{field}]" in form for field in AUTHOR_FORM_FIELDS):
            break
        authors.append(
            {
                "name": form.get(f"{prefix}[name]", ""),
                "given_name": form.get(f"{prefix}[given_name]", ""),
                "family_name": form.get(f"{prefix}[family_name]", ""),
                "affiliation": form.get(f"{prefix}[affiliation]", ""),
                "orcid": form.get(f"{prefix}[orcid]", ""),
                "myself": (form.get(f"{prefix}[myself]") or "").lower() in YES,
            }
        )
        index += 1
    if authors:
        return authors
    return [
        {"name": name, "affiliation": affiliation, "orcid": orcid}
        for name, affiliation, orcid in zip(
            form.getlist("author_names[]"),
            form.getlist("author_affiliations[]"),
            form.getlist("author_orcids[]"),
        )
    ]


def authors_from_request(payload, form):
    """The authors an API request sends, or None when it sends none, which
    the caller reads as "credit the account's profile".

    Three shapes, in this order: JSON ``{"authors": [{"name": ...,
    "affiliation": ..., "orcid": ...}]}``, a form field ``authors`` holding
    that same JSON array, and the ``authors[0][name]`` fields of the web
    form. They are checked as every credit is (AuthorValidator).
    """
    if payload and "authors" in payload:
        return payload.get("authors")
    raw = form.get("authors") if form is not None else None
    if raw:
        try:
            return json.loads(raw)
        except ValueError:
            raise DatasetMetadataValidationError(
                "The authors field must be a JSON array of author objects."
            )
    if form is not None:
        return authors_from_form(form) or None
    return None


# ── The validator ────────────────────────────────────────────────────────────


class AuthorValidator:
    """The one check of a credit (see the module doc).

    ``max_authors`` is the most it takes, MAX_AUTHORS by default; API v1
    passes MAX_API_AUTHORS.
    """

    def __init__(self, max_authors: int | None = MAX_AUTHORS):
        self.max_authors = max_authors

    def clean(self, raw_authors, depositor=None, required=False) -> list[dict]:
        """The authors ``raw_authors`` describes, checked, in their order,
        each with the fields of AUTHOR_FIELDS, or DatasetMetadataValidationError
        naming the first that does not fit.

        ``depositor`` is the account that sends them: its own credit is its
        account's. ``required`` asks for at least one author (a dataset that
        names them, from a form).
        """
        if raw_authors is None:
            raw_authors = []
        if not isinstance(raw_authors, list):
            raise DatasetMetadataValidationError(
                "The authors field must be a list of author objects."
            )
        if self.max_authors is not None and len(raw_authors) > self.max_authors:
            raise DatasetMetadataValidationError(
                f"Too many authors (max {self.max_authors})."
            )
        authors = []
        seen_orcids, seen_people = set(), set()
        for raw in raw_authors:
            author = self._author(raw, depositor)
            if author["orcid"]:
                if author["orcid"] in seen_orcids:
                    raise DatasetMetadataValidationError(
                        f"Duplicate author detected: ORCID {author['orcid']} is "
                        "already in the list."
                    )
                seen_orcids.add(author["orcid"])
            else:
                person = (_compare(author["name"]), _compare(author["affiliation"]))
                if person in seen_people:
                    raise DatasetMetadataValidationError(
                        "Duplicate author detected: same name and affiliation."
                    )
                seen_people.add(person)
            authors.append(author)
        if required and not authors:
            raise DatasetMetadataValidationError(
                "Add at least one author: a dataset that names its authors "
                "names one at least."
            )
        return authors

    def _author(self, raw, depositor) -> dict:
        if isinstance(raw, str):
            raw = {"name": raw}
        if not isinstance(raw, dict):
            raise DatasetMetadataValidationError(
                "Each author must be an object with a name."
            )
        given = self._field(raw.get("given_name"), "given name")
        family = self._field(raw.get("family_name"), "family name")
        if given and not family:
            raise DatasetMetadataValidationError(
                f"The author '{given}' needs a family name."
            )
        if given:
            name = credit_name(given, family)
        else:
            # A family name alone is a credit written as one (an
            # organization, a single name, one carried over unsplit), read
            # apart only when it says "Family, Given".
            name = family or clean_text(raw.get("name"))
            if not name:
                raise DatasetMetadataValidationError("Each author must have a name.")
            given, family = names_of(name)
        if len(name) > AUTHOR_FIELD_MAX_LENGTH:
            raise DatasetMetadataValidationError(
                f"Author name is too long (max {AUTHOR_FIELD_MAX_LENGTH} characters)."
            )
        affiliation = self._field(raw.get("affiliation"), "affiliation")
        try:
            orcid = check_orcid(raw.get("orcid"))
        except DatasetMetadataValidationError as exc:
            raise DatasetMetadataValidationError(
                f"Invalid ORCID for author '{name}': {exc}"
            )
        myself = str(raw.get("myself") or "").lower() in YES
        user_id = linked_account(orcid)
        if user_id is None and myself and depositor is not None:
            user_id = depositor.id
        return {
            "name": name,
            "given_name": given or None,
            "family_name": family or None,
            "affiliation": affiliation,
            "orcid": orcid,
            "user_id": user_id,
        }

    @staticmethod
    def _field(value, label) -> str:
        text = clean_text(value)
        if len(text) > AUTHOR_FIELD_MAX_LENGTH:
            raise DatasetMetadataValidationError(
                f"Author {label} is too long (max {AUTHOR_FIELD_MAX_LENGTH} characters)."
            )
        return text


def author_rows(authors: list[dict]) -> list[Author]:
    """Author rows for the checked ``authors``, in their order."""
    return [
        Author(**{field: author.get(field) for field in AUTHOR_FIELDS})
        for author in authors
    ]


# ── Whether orcid.org knows an iD, after the commit ─────────────────────────


def _now():
    return datetime.now(pytz.utc).replace(tzinfo=None)


def orcid_check_url() -> str:
    """DATASET_ORCID_CHECK_URL, orcid.org's public API; empty: no look."""
    if not has_app_context():
        return ""
    return str(current_app.config.get("DATASET_ORCID_CHECK_URL") or "").rstrip("/")


def _value(author, field):
    return author.get(field) if isinstance(author, dict) else getattr(author, field)


def check_later(authors) -> list[str]:
    """Ask, once the transaction commits, whether orcid.org knows the iDs of
    ``authors`` (dicts or rows) that are linked to no account here (an
    account's iD was signed in with) and that were not looked at lately.
    Answers the iDs it asked about."""
    if not orcid_check_url():
        return []
    orcids = sorted(
        {
            _value(author, "orcid")
            for author in authors
            if _value(author, "orcid")
            and linked_account(_value(author, "orcid")) is None
        }
    )
    if not orcids:
        return []
    fresh = _now() - ORCID_CHECK_FRESH
    known = {
        check.orcid
        for check in OrcidCheck.query.filter(OrcidCheck.orcid.in_(orcids))
        if check.found is not None and check.checked_at >= fresh
    }
    asked = [orcid for orcid in orcids if orcid not in known]
    if not asked:
        return []
    from splent_framework.tasks import enqueue

    from splent_io.splent_feature_dataset.tasks import check_orcid as task

    for orcid in asked:
        try:
            enqueue(task, {"orcid": orcid}, key=orcid)
        except Exception as exc:  # noqa: BLE001 - a look that waits, not a refusal
            logger.warning("[ORCID] The look at %s could not be queued: %s", orcid, exc)
    return asked


def orcid_found(orcid: str) -> bool | None:
    """What orcid.org says of ``orcid``: True when it has it, False when it
    answers that it has not, None when it cannot say (a timeout, an error,
    no address to ask)."""
    base = orcid_check_url()
    if not base:
        return None
    try:
        request = urllib_request.Request(
            f"{base}/{orcid}", headers={"Accept": "application/json"}, method="GET"
        )
        with urllib_request.urlopen(request, timeout=ORCID_CHECK_TIMEOUT) as answer:
            return answer.status == 200 or None
    except urllib_error.HTTPError as exc:
        return False if exc.code == 404 else None
    except Exception as exc:  # noqa: BLE001 - orcid.org down is no answer
        logger.info(
            "[ORCID] orcid.org could not say whether it knows %s: %s", orcid, exc
        )
        return None


def record_check(orcid: str) -> bool | None:
    """Look ``orcid`` up at orcid.org now, and remember the answer (the
    background task of check_later)."""
    found = orcid_found(orcid)
    check = db.session.get(OrcidCheck, orcid) or OrcidCheck(orcid=orcid)
    check.found = found
    check.checked_at = _now()
    db.session.add(check)
    db.session.commit()
    return found


def unknown_orcids(authors) -> set[str]:
    """The iDs of ``authors`` (dicts or rows) that orcid.org said it does
    not know, for the warning of the edit form."""
    orcids = {_value(author, "orcid") for author in authors} - {None, ""}
    if not orcids:
        return set()
    return {
        check.orcid
        for check in OrcidCheck.query.filter(
            OrcidCheck.orcid.in_(sorted(orcids)), OrcidCheck.found.is_(False)
        )
    }
