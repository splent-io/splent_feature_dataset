"""Publication through a provider (F5-2, N6 of the OpenHubs design).

A dataset is published by a provider: zenodo deposits it and gets a DOI,
local_publication publishes it on the hub itself under an identifier of its
own. This module is the interface they implement and the place that picks
one; PublishDataset (publishing.py) is the one place that drives it.

- ``DepositionProvider``: what a provider implements. It registers itself
  with ``register_deposition_provider`` from its ``init_feature`` and does
  nothing else: no route, no signal, no template of the dataset's.
- What it is handed: a ``Deposit``, the record's metadata, built from the
  same source as the FAIR metadata (fair_metadata.deposit_for), and a
  ``DepositPackage``, the files, from hubfile's manifest (services.py).
- What it answers: a ``Record``, the record as the provider holds it.
- What it raises: a ``ProviderError``, one of the four kinds of PB-4, which
  carries the status a route answers and the message a person reads. A
  provider never builds a Flask response, and never sees the request.

The OpenHubs model has ``publicacion`` as an or-group: a product may install
several providers, and the provider is chosen per deposit. A dataset keeps
the one it reached for good (``DataSet.provider``): its retries, its new
versions and its metadata changes go back to it. A new publication takes the
one the request names, else DATASET_PUBLICATION_PROVIDER, else the only one
installed.

The pattern is captcha's (``CaptchaService`` and
``register_captcha_provider``), for an or-group instead of an alternative:
several providers may be registered, each under its own name.
"""

import inspect
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass

from flask import current_app, has_app_context, url_for
from splent_framework.services.service_locator import (
    get_service_class,
    register_service,
)

from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError

logger = logging.getLogger(__name__)

#: Where the registered providers are kept, in app.extensions: their name,
#: and the name of the service each one is registered under.
EXTENSION = "splent_feature_dataset.providers"

#: What a provider's name may be: it goes to datasets.provider (32
#: characters) and to DATASET_PUBLICATION_PROVIDER.
PROVIDER_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")

#: The identifier schemes the hub knows how to show: a DOI resolves at
#: doi.org, and anything else is the hub's own, read at its landing.
DOI = "doi"


# ── What a provider raises (PB-4) ────────────────────────────────────────────


class ProviderError(Exception):
    """Something a provider did not do. Every error a provider raises is one.

    ``str()`` is the detail for the log, the provider's own answer included.
    ``user_message`` is what a page or an API answer shows, ``http_status``
    the status a route of the hub answers with, and ``retry_after`` the
    seconds the provider asked to wait, when it said. The route translates;
    the provider knows nothing about the request that led to it.
    """

    user_message = "The publication could not be completed."
    http_status = 502
    #: The code an API answer carries next to the message.
    code = "provider_error"

    def __init__(self, message=None, *, user_message=None, retry_after=None):
        super().__init__(message or self.user_message)
        if user_message:
            self.user_message = user_message
        self.retry_after = retry_after


class ProviderUnavailable(ProviderError):
    """The provider did not answer, or failed on its side. Worth trying
    again later. Raised by the publish step it leaves the publication
    undetermined: the record may have been minted (see services.py)."""

    user_message = "The publisher is currently unavailable. Please try again later."
    http_status = 503
    code = "provider_unavailable"


class ProviderRateLimited(ProviderUnavailable):
    """The provider refused because the hub sent too many requests."""

    user_message = (
        "The publisher is receiving too many requests from this hub. "
        "Please try again in a few minutes."
    )
    code = "provider_rate_limited"


class ProviderAuthError(ProviderError):
    """The provider refused the hub's credentials, or the hub's setup of it
    is wrong: only an operator can fix it."""

    user_message = (
        "Publishing is not set up correctly on this hub. "
        "Please tell its administrators."
    )
    http_status = 502
    code = "provider_auth"


class ProviderValidationError(ProviderError):
    """The provider refused what it was sent, usually the metadata. Its
    ``user_message`` says what, so the person who filled it in can fix it."""

    user_message = "The publisher did not accept the dataset's metadata."
    http_status = 422
    code = "provider_validation"


class PublicationUnavailable(DatasetMetadataValidationError):
    """The product cannot publish this way: no provider is installed, the
    one asked for is not, or several are and none was chosen. The routes
    answer it as the 400 of any other refused change."""


class PublicationFailed(Exception):
    """A publication that ended without its record, as the dataset keeps it
    (DataSet.publication_error). The run that made it may have been in
    another thread or process, so this carries how it ended, not what it
    raised: the code, the message, the status a route answers, the seconds
    to wait, and ``minted`` (False, or None when the provider may have
    minted and could not say)."""

    def __init__(self, error: dict | None):
        self.error = dict(error or {})
        super().__init__(self.user_message)

    @property
    def user_message(self) -> str:
        return self.error.get("message") or ProviderError.user_message

    @property
    def http_status(self) -> int:
        return int(self.error.get("status") or 500)

    @property
    def code(self) -> str:
        return self.error.get("code") or "error"

    @property
    def retry_after(self):
        return self.error.get("retry_after")


# ── What a provider is handed, and what it answers ───────────────────────────


@dataclass(frozen=True)
class Creator:
    name: str
    affiliation: str = ""
    orcid: str = ""


@dataclass(frozen=True)
class RelatedIdentifier:
    """Another record the dataset points at, as DataCite relates them: the
    article it supplements is ("10.1234/abcd", "IsSupplementTo")."""

    identifier: str
    relation: str
    scheme: str = DOI


@dataclass(frozen=True)
class Deposit:
    """What a record says about a dataset (PB-6).

    Built by fair_metadata.deposit_for from the same fields, and with the
    same rules, as the DataCite record the landing serves: the public
    authors (nobody for an anonymous dataset, who is "Anonymous" here),
    the tags normalized, the license of the hub, the article as a related
    identifier. A provider adds what is its own (zenodo its keywords,
    community and access right) and leaves the rest as it is.
    """

    title: str
    description: str
    creators: tuple[Creator, ...]
    keywords: tuple[str, ...]
    #: The SPDX identifier of the license, DATASET_LICENSE.
    license: str
    #: What the record is, DataCite's resourceTypeGeneral in lower case.
    resource_type: str = "dataset"
    related: tuple[RelatedIdentifier, ...] = ()
    version: str | None = None
    anonymous: bool = False
    #: A note the record carries, such as who published it through the API.
    notes: str | None = None
    dataset_id: int | None = None


@dataclass(frozen=True)
class PackageEntry:
    """A file of a deposit: where it goes in the archive, and what it is."""

    path: str
    size: int | None = None
    sha256: str | None = None


@dataclass(frozen=True)
class DepositPackage:
    """The files a provider deposits: one ZIP, written from hubfile's
    manifest of the dataset's files, in the manifest's order (PB-7), so the
    same files make the same archive byte for byte. The caller removes it
    once the provider is done with it."""

    path: str
    name: str
    entries: tuple[PackageEntry, ...]
    size: int
    sha256: str


@dataclass(frozen=True)
class Record:
    """A record at a provider, as it stands.

    ``published`` once its identifier is minted; ``pid`` is that identifier
    (a DOI for zenodo), ``pid_scheme`` its scheme and ``concept_pid`` the one
    of every version of it, when the provider has one.
    """

    record_id: str
    published: bool = False
    pid: str | None = None
    pid_scheme: str | None = None
    concept_pid: str | None = None


# ── The interface ────────────────────────────────────────────────────────────


class DepositionProvider(ABC):
    """What a publication provider answers.

    The dataset feature drives it, always in this order for a new record:
    ``create`` (or ``new_version``), ``upload``, ``publish``. Before
    ``publish`` nothing is public, and every failure is undone with
    ``delete_unpublished`` (PB-3). ``publish`` is the step that cannot be
    taken back: when it fails without saying whether it minted, the record
    id the hub keeps is how ``fetch_record`` finds out later.

    Every method that talks to the provider raises a ProviderError and
    nothing else. Record ids are strings, whatever the provider uses.

    The provider is registered as a class and built anew for each call, as
    the service locator does with every service, so it keeps no state of
    its own between requests.
    """

    #: The name the dataset records, and DATASET_PUBLICATION_PROVIDER takes:
    #: lower case letters, digits and underscores, as in "zenodo".
    name: str = ""
    #: What the pages call it: "Zenodo".
    label: str = ""
    #: The scheme of the identifiers it mints: "doi", or the hub's own.
    pid_scheme: str = ""

    @property
    def syncs_metadata(self) -> bool:
        """Whether its records keep a copy of the metadata somewhere else,
        which a change made on the hub has to reach (update_metadata). The
        pages then speak of synchronizing with it, and My datasets offers to
        retry a change it did not take, once health_url says it answers.

        By default a provider that mints DOIs does (zenodo's record holds
        the metadata the DOI resolves to), and one of identifiers of the
        hub's own does not (local_publication's record is the dataset as it
        stands, a change is in it once saved). A provider that is neither
        says so with a class attribute."""
        return self.pid_scheme == DOI

    def is_configured(self) -> bool:
        """Whether the hub has what the provider needs (a token, say). The
        hub does not offer one that has not."""
        return True

    def health(self) -> bool:
        """Whether the provider answers right now. Read only, and cheap
        enough to be asked before each publication dialog."""
        return self.is_configured()

    def health_url(self) -> str | None:
        """Where a page asks whether the provider answers right now, for
        JSON {"success": bool, "messages": [...]}: by default this
        feature's /datasets/providers/<name>/health, which asks health().
        A provider with a check of its own answers its address instead.
        Asked inside a request."""
        return url_for("dataset.provider_health", name=self.name)

    @abstractmethod
    def create(self, deposit: Deposit) -> str:
        """Open a draft record holding ``deposit``, and answer its id.
        Nothing is public yet."""

    def new_version(self, record_id: str, deposit: Deposit) -> str:
        """Open a draft of a new version of the published record
        ``record_id``, holding ``deposit`` and none of the files of the
        version before, and answer its id. A provider without versions
        opens a record of its own."""
        return self.create(deposit)

    @abstractmethod
    def upload(self, record_id: str, package: DepositPackage) -> None:
        """Put the files of ``package`` in the draft ``record_id``."""

    @abstractmethod
    def publish(self, record_id: str) -> Record:
        """Make the draft ``record_id`` public and mint its identifier: the
        step that cannot be taken back. Answers the record, published."""

    @abstractmethod
    def fetch_record(self, record_id: str) -> Record:
        """The record ``record_id`` as the provider holds it now: whether it
        was published, and its identifiers."""

    @abstractmethod
    def delete_unpublished(self, record_id: str) -> None:
        """Delete the draft ``record_id``, which was never published. A
        draft already gone counts as deleted. Never deletes a published
        record: it refuses with a ProviderError instead."""

    def discard(self, record_id: str) -> None:
        """Drop the changes being made to the published record
        ``record_id``, which stays as it was published. For a provider whose
        records are opened for editing (update_metadata); nothing otherwise."""

    @abstractmethod
    def update_metadata(self, record_id: str, deposit: Deposit) -> None:
        """Give the published record ``record_id`` the metadata ``deposit``.
        A failure half way leaves it as it was published (discard)."""

    def landing_url(self, pid: str) -> str | None:
        """Where the record ``pid`` is read on the hub. None for the hub's
        DOI landing, /doi/<pid>/, which a DOI provider shares."""
        return None

    def record_url(self, record_id: str) -> str | None:
        """The record's page at the provider, or None for a provider that
        has no page of its own."""
        return None

    def deposition_id(self, record_id: str) -> int | None:
        """``record_id`` as the number API v1's ``deposition_id`` and the
        rows of uvlhub 2.12 hold, for a provider whose record ids are
        numbers (zenodo's). None otherwise."""
        return None


# ── Registering one ──────────────────────────────────────────────────────────


def _class_name(provider) -> str:
    return getattr(provider, "__qualname__", None) or repr(provider)


def accept_provider(app, provider) -> None:
    """Raise unless ``provider`` can be a publication provider of ``app``.

    TypeError when the class does not implement the interface or names no
    valid ``name`` and ``pid_scheme``, and RuntimeError when another class
    is registered under its name, or it under another name. The same class
    registered again is accepted: an app built again registers its features
    again.
    """
    name = _class_name(provider)
    if not (isinstance(provider, type) and issubclass(provider, DepositionProvider)):
        raise TypeError(
            f"{name} is not a publication provider: it has to subclass "
            "splent_io.splent_feature_dataset.publication.DepositionProvider."
        )
    if inspect.isabstract(provider):
        missing = ", ".join(sorted(provider.__abstractmethods__))
        raise TypeError(f"{name} does not implement {missing} of DepositionProvider.")
    if not isinstance(provider.name, str) or not PROVIDER_NAME.fullmatch(provider.name):
        raise TypeError(
            f"{name} names no valid name: lower case letters, digits and "
            "underscores, starting with a letter, at most 32 characters."
        )
    if not isinstance(provider.pid_scheme, str) or not provider.pid_scheme:
        raise TypeError(f"{name} names no pid_scheme, the scheme of what it mints.")
    registry = _registry(app)
    current = registry.get(provider.name)
    if current is not None and current != provider.__name__:
        raise RuntimeError(
            f"Two publication providers named {provider.name!r}: {current} and {name}."
        )
    others = [other for other, service in registry.items() if service == name]
    if others and others != [provider.name]:
        raise RuntimeError(f"{name} is a publication provider already, as {others[0]}.")


def register_deposition_provider(app, provider) -> None:
    """Make ``provider``, a subclass of DepositionProvider, one of the ways
    ``app`` publishes. A provider calls it from its ``init_feature``.

    It is registered in the service locator under its class name, so a
    refinement can still replace it with ``refine_service``, and listed
    under its ``name``, which a dataset records. Raises TypeError for a
    class that does not implement the interface and RuntimeError for a
    second class with the same name (see accept_provider).
    """
    accept_provider(app, provider)
    _registry(app)[provider.name] = provider.__name__
    register_service(app, provider.__name__, provider)


def _registry(app=None) -> dict[str, str]:
    app = app or current_app
    return app.extensions.setdefault(EXTENSION, {})


# ── Choosing one ─────────────────────────────────────────────────────────────


def provider_names(app=None) -> list[str]:
    """The providers the product installs, in the order they registered.
    Empty outside an app."""
    if app is None and not has_app_context():
        return []
    return list(_registry(app))


def _build(name: str) -> DepositionProvider:
    return get_service_class(current_app, _registry()[name])()


def get_provider(name: str) -> DepositionProvider:
    """The provider registered as ``name``. PublicationUnavailable when the
    product does not install it."""
    if name not in _registry():
        raise PublicationUnavailable(
            f"This product cannot publish through {name}: it is not installed."
        )
    return _build(name)


def default_provider_name() -> str | None:
    """The provider a new publication takes when its request names none:
    DATASET_PUBLICATION_PROVIDER, else the only one installed, else None
    (none, or several and the product did not say)."""
    configured = str(current_app.config.get("DATASET_PUBLICATION_PROVIDER") or "")
    if configured.strip():
        return configured.strip()
    names = provider_names()
    return names[0] if len(names) == 1 else None


def choose_provider(requested: str | None = None) -> DepositionProvider:
    """The provider a new publication goes through: the one ``requested``,
    else the default (default_provider_name). PublicationUnavailable when
    there is none, or several and nothing chooses."""
    name = (requested or "").strip() or default_provider_name()
    if name:
        return get_provider(name)
    if not provider_names():
        raise PublicationUnavailable(
            "This product cannot publish: no publication provider is installed."
        )
    raise PublicationUnavailable(
        "This product publishes through "
        f"{', '.join(provider_names())}: say which one "
        "(DATASET_PUBLICATION_PROVIDER, or the request's provider)."
    )


def provider_of(dataset) -> DepositionProvider | None:
    """The provider ``dataset`` reached, or None when it reached none or
    the product no longer installs it."""
    name = getattr(dataset, "provider", None)
    if not isinstance(name, str) or not has_app_context() or name not in _registry():
        return None
    return _build(name)


def provider_label(name: str | None) -> str:
    """What the pages call the provider ``name``: its label, else its name
    written for a person ("zenodo" is Zenodo, for a dataset whose provider
    the product no longer installs), else "" (a dataset that reached none)."""
    if not isinstance(name, str) or not name:
        return ""
    if has_app_context() and name in _registry():
        provider = get_service_class(current_app, _registry()[name])
        if provider.label:
            return provider.label
    return name.replace("_", " ").capitalize()


def publication_choices() -> list[tuple[str, str, bool]]:
    """The providers a draft may be published through, for the publish
    dialog: (name, label, default) of those installed and set up, the
    default first. A template global (publication_providers)."""
    if not has_app_context():
        return []
    default = default_provider_name()
    choices = []
    for name in provider_names():
        provider = _build(name)
        if provider.is_configured():
            choices.append((name, provider.label or name, name == default))
    return sorted(choices, key=lambda choice: not choice[2])


# ── What the pages say of publishing ─────────────────────────────────────────


def page_provider() -> DepositionProvider | None:
    """The provider the pages speak of when they speak of publishing a
    draft: the one the publish dialog names first (publication_choices),
    else the default, else the first installed. Its label names it ("Sync
    to Zenodo"), and whether it syncs metadata says whether a draft is
    synchronized with it or published (local_publication's). None when the
    product installs none, or outside an app. A template global
    (publication_provider)."""
    names = provider_names()
    if not names:
        return None
    choices = publication_choices()
    name = choices[0][0] if choices else default_provider_name()
    return _build(name if name in names else names[0])


def health_url_of(dataset) -> str | None:
    """Where a page asks whether the provider of ``dataset`` answers (its
    health_url), None when the product no longer installs it. A template
    global (publication_health_url)."""
    provider = provider_of(dataset)
    return provider.health_url() if provider is not None else None


def mints_dois() -> bool:
    """Whether every provider the product installs mints DOIs (zenodo): the
    pages then call a dataset's identifier its DOI, as uvlhub always has,
    and "identifier" otherwise, or without any. A template global
    (publication_mints_dois)."""
    names = provider_names()
    return bool(names) and all(
        get_service_class(current_app, _registry()[name]).pid_scheme == DOI
        for name in names
    )
