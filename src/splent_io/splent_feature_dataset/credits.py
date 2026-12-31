"""Co-authors and their credits (DL-6, D18).

A dataset credits people besides its depositor, and what it publishes of
them (name, affiliation, ORCID) is permanent once it has a DOI. The
owner decided (D18 a) that co-authors without an account are published
with their name, affiliation and ORCID, on three conditions this module
keeps:

- the depositor's declaration: crediting anyone but themselves takes the
  depositor's word that the co-authors know their data is published for
  good. The upload and edit forms and the publish dialog ask for it with a
  checkbox, API v1 takes the request that sends the authors as it
  (``authors_declared`` says so explicitly), and the metadata keeps when
  and by whom (authors_declared_at, authors_declared_by_id). A dataset
  whose credit needs it and has none is not published;
- a notice to the credited accounts: a credit whose ORCID is linked to an
  account here is that account's (Author.user_id), and the account is
  told by mail when the dataset is published, or when a published one
  starts crediting it. ``dataset-credits-changed`` says, after every
  change of a credit, who was added and who was taken away, for whoever
  keeps a list of them (academic_profile's "My credits");
- a channel to claim: anyone credited, with an account or not, asks from
  the dataset page to be taken off or corrected, and the request goes by
  mail to the dataset's owner and the hub's administrators
  (send_claim).

What version 2.12 published sends nothing: the migration writes its rows,
and no notice or signal goes for them.
"""

import logging
import re
from datetime import datetime

import pytz
from flask import current_app

from splent_framework.db import db

from splent_io.splent_feature_dataset.fair_metadata import site_publisher
from splent_io.splent_feature_dataset.repositories import AccountRepository
from splent_io.splent_feature_dataset.stacked import optional

logger = logging.getLogger(__name__)

#: The field of a form, or of an API request, that carries the
#: depositor's declaration.
DECLARATION_FIELD = "authors_declared"

#: What the declaration says, as the forms show it next to its checkbox.
DECLARATION_TEXT = (
    "The co-authors know that their name, affiliation and ORCID are "
    "published with this dataset, permanently."
)

#: What a claim asks for.
CLAIM_KINDS = {
    "remove": "Take me off the authors",
    "correct": "Correct my name, affiliation or ORCID",
    "add": "Credit me as an author",
    "other": "Something else about the authorship or my data",
}

CLAIM_MESSAGE_MAX_LENGTH = 2000
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
FIELD_MAX_LENGTH = 200


def _now():
    return datetime.now(pytz.utc)


def co_authors(entries, owner_id) -> list[dict]:
    """The authors of ``entries`` (as Author.entry gives them) that are not
    the owner's own credit."""
    return [entry for entry in entries if entry.get("user_id") != owner_id]


def needs_declaration(dataset) -> bool:
    """Whether ``dataset``'s credit names someone but its owner, with the
    authors it would publish: none while it is anonymous."""
    if dataset.is_anonymous():
        return False
    entries = [author.entry() for author in dataset.ds_meta_data.authors]
    return bool(co_authors(entries, dataset.user_id))


def is_declared(dataset) -> bool:
    return dataset.ds_meta_data.authors_declared_at is not None


def declare(meta, user) -> None:
    """``user`` declares that the co-authors of ``meta`` know (D18)."""
    meta.authors_declared_at = _now()
    meta.authors_declared_by_id = getattr(user, "id", None)


def keep_declaration(dataset, user) -> None:
    """``user``'s declaration for a dataset that exists and had none, kept
    now, whatever comes of what the request asks next."""
    declare(dataset.ds_meta_data, user)
    db.session.commit()


def withdraw_declaration(meta) -> None:
    """A credit that changed asks again: the declaration was about the
    co-authors it named then."""
    meta.authors_declared_at = None
    meta.authors_declared_by_id = None


def declared(value) -> bool:
    """Whether a form's or a request's field says the depositor declares."""
    if value is True:
        return True
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


# ── Who a credit names, before and after a change ───────────────────────────


def _key(entry) -> tuple:
    return (entry.get("orcid") or None, entry.get("user_id"), entry.get("name"))


def snapshot(meta) -> list[dict]:
    """Who ``meta`` credits now, public or kept apart."""
    return meta.credited_authors() if meta is not None else []


def changes(before, after) -> tuple[list[dict], list[dict]]:
    """The authors ``after`` adds to ``before``, and those it takes away."""
    before_keys = {_key(entry) for entry in before}
    after_keys = {_key(entry) for entry in after}
    added = [entry for entry in after if _key(entry) not in before_keys]
    removed = [entry for entry in before if _key(entry) not in after_keys]
    return added, removed


def credited_changed(dataset, before) -> bool:
    """Whether the credit of ``dataset`` names other people than ``before``
    did."""
    added, removed = changes(before, snapshot(dataset.ds_meta_data))
    return bool(added or removed)


def announce(dataset, before) -> None:
    """Send ``dataset-credits-changed`` for what changed since ``before``,
    once the change is committed, and tell the accounts a published
    dataset starts crediting. Never raises: the change is committed."""
    from splent_io.splent_feature_dataset.signals import dataset_credits_changed

    added, removed = changes(before, snapshot(dataset.ds_meta_data))
    if not (added or removed):
        return
    try:
        dataset_credits_changed.send(
            current_app._get_current_object(),
            dataset=dataset,
            added=[_public(entry) for entry in added],
            removed=[_public(entry) for entry in removed],
        )
    except Exception as exc:  # noqa: BLE001 - the credit is committed
        logger.warning(
            "A listener failed after the credit of %s changed: %s", dataset.id, exc
        )
    if dataset.is_published() and not dataset.is_anonymous():
        notify_credited(dataset, added)


def _public(entry) -> dict:
    return {
        "name": entry.get("name"),
        "orcid": entry.get("orcid") or None,
        "user_id": entry.get("user_id"),
    }


# ── Notices ──────────────────────────────────────────────────────────────────


def _mail():
    try:
        return optional("MailService")
    except RuntimeError:
        return None


def _claim_url(dataset) -> str:
    from splent_io.splent_feature_dataset.urls import site_root

    return f"{site_root()}/datasets/{dataset.id}/authorship-claim"


def notify_credited(dataset, entries=None) -> int:
    """Tell each account ``entries`` credits (every account the dataset
    credits, by default) that ``dataset`` names it, with where to claim if
    it should not. Not the owner, who knows. Answers how many it told.
    Best effort: a mail that does not go is logged."""
    if entries is None:
        entries = [author.entry() for author in dataset.ds_meta_data.authors]
    accounts = {
        entry.get("user_id")
        for entry in entries
        if entry.get("user_id") and entry.get("user_id") != dataset.user_id
    }
    mail = _mail()
    if not accounts or mail is None:
        return 0
    site = site_publisher().name
    title = dataset.ds_meta_data.title
    repository = AccountRepository()
    told = 0
    for user_id in sorted(accounts):
        address = getattr(repository.get_by_id(user_id), "email", None)
        if not address:
            continue
        body = (
            f'The dataset "{title}" on {site} credits you as one of its authors:\n'
            f"{dataset.landing_url()}\n\n"
            "If you should not be credited, or the credit says something "
            f"wrong about you, ask for it to be corrected here:\n{_claim_url(dataset)}"
        )
        try:
            if mail.send(address, f"You are credited on {site}", body):
                told += 1
        except Exception as exc:  # noqa: BLE001 - a notice, not the credit
            logger.warning("[CREDITS] Could not tell account %s: %s", user_id, exc)
    return told


# ── Claims ───────────────────────────────────────────────────────────────────


class ClaimRefused(ValueError):
    """A claim that cannot be sent, in words its sender reads."""


def claim_recipients(dataset) -> list[str]:
    """Who reads a claim about ``dataset``: its owner and the hub's
    administrators, by address."""
    addresses = []
    owner = getattr(dataset, "user", None)
    if getattr(owner, "email", None):
        addresses.append(owner.email)
    for admin in AccountRepository().administrators():
        if (
            admin.email
            and getattr(admin, "active", True)
            and admin.email not in addresses
        ):
            addresses.append(admin.email)
    return addresses


def send_claim(dataset, name, email, kind, message, author=None) -> int:
    """Send a claim about the authorship of ``dataset`` (D18): who sends it
    (``name``, and ``email`` to answer to), what it asks (``kind``, of
    CLAIM_KINDS), the author it is about (``author``, the name the credit
    shows, or None) and why. Answers how many it reached; ClaimRefused for
    one that cannot be sent."""
    from splent_io.splent_feature_dataset.authors import clean_text

    name = clean_text(name)[:FIELD_MAX_LENGTH]
    email = clean_text(email)[:FIELD_MAX_LENGTH]
    message = (message or "").strip()[:CLAIM_MESSAGE_MAX_LENGTH]
    if not name:
        raise ClaimRefused("Say who you are.")
    if not EMAIL.match(email):
        raise ClaimRefused("Give an address to answer you at.")
    if kind not in CLAIM_KINDS:
        raise ClaimRefused("Choose what you ask for.")
    if not message:
        raise ClaimRefused("Say what is wrong, so it can be put right.")
    mail = _mail()
    recipients = claim_recipients(dataset)
    if mail is None or not recipients:
        raise ClaimRefused(
            "This site cannot send your request now. Please write to its "
            "administrators."
        )
    site = site_publisher().name
    title = dataset.ds_meta_data.title
    about = f"\nAbout the author: {clean_text(author)}" if author else ""
    body = (
        f'{name} <{email}> asks about the authorship of "{title}" on {site}:\n'
        f"{dataset.landing_url()}\n\n"
        f"Request: {CLAIM_KINDS[kind]}{about}\n\n{message}\n\n"
        "Answer them at the address above. A correction of a published "
        "dataset is an edit of its metadata; taking it down is its "
        "withdrawal."
    )
    if not mail.send(
        recipients, f"Authorship claim on {site}: {title}", body, reply_to=email
    ):
        raise ClaimRefused(
            "Your request could not be sent now. Please try again later."
        )
    logger.info(
        "[CREDITS] Authorship claim about dataset %s (%s) sent to %s recipients",
        dataset.id,
        kind,
        len(recipients),
    )
    return len(recipients)


def forget_account(session, user_id) -> None:
    """An account that goes is no longer credited by account (user-deleting):
    the credits stay, as a co-author without an account, and so does what
    it declared."""
    from splent_io.splent_feature_dataset.models import Author, DSMetaData

    for author in session.query(Author).filter_by(user_id=user_id):
        author.user_id = None
    for meta in session.query(DSMetaData).filter_by(authors_declared_by_id=user_id):
        meta.authors_declared_by_id = None
    for meta in session.query(DSMetaData).filter(
        DSMetaData.private_authors.isnot(None)
    ):
        entries = list(meta.private_authors or [])
        if any(entry.get("user_id") == user_id for entry in entries):
            meta.private_authors = [
                {**entry, "user_id": None} if entry.get("user_id") == user_id else entry
                for entry in entries
            ]
