"""Who may publish, and whether somebody looks first (PB-8, D4).

Publishing mints an identifier nobody can take back, under the hub's own
account at its provider (a DOI at Zenodo), so it is no longer the effect of
an upload: it is a step of its own, and the hub's DATASET_PUBLISH_POLICY
says who takes it.

- ``open``: any owner. The web still asks an account carried over from an
  older site to confirm its address first, as it always did (auth's
  may_act_sensitively), and API v1 asks nothing of the address (CO-1).
- ``verified``: an owner whose address is confirmed (auth's
  email_verified_at), on the web and in API v1 alike.
- ``curated``: as verified, and an owner the reviewer does not trust sends
  the dataset to review instead (submitted). A reviewer approves it, and
  only then is it published, from approved and in the background. Who is
  trusted is the reviewer's rule (curation's CURATION_TRUSTED_ACCOUNTS).

DATASET_PUBLISH_PAUSED holds every publication whatever the policy: the
cutover of a hub to a new version (06 §9.3), when nothing may be minted
until the records are known to be in place. The web sends what it is asked
to publish to review then, when the hub has a reviewer, and API v1 answers
423 publication_paused with Retry-After and changes nothing, so a client
(the marketplace's uvlhub.py) reads it as a refusal it may send again
later, never as a publication that may have happened.

The reviewer is a feature that implements PublicationReviewer and registers
itself with register_publication_reviewer (curation). It also reads what
waits for it (access.py). A hub whose policy is curated and that installs
no reviewer would publish nothing at all, so it does not start
(check_at_boot), and a reviewer missing at a request refuses rather than
publish.

Every publication asks here first (publishing.PublishDataset), whatever
asks for it: the web's publish step and new version, API v1's publish and
new-version, and the retry of a failed one. A dataset a reviewer approved
is published as approved, without asking again, unless publication is
paused.
"""

import logging
from abc import ABC, abstractmethod
from enum import Enum

from flask import current_app, has_app_context
from splent_framework.services.service_locator import (
    get_service_class,
    register_service,
)
from splent_framework.utils.feature_utils import get_features_from_pyproject

from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError
from splent_io.splent_feature_dataset.models import DatasetStatus

logger = logging.getLogger(__name__)


class PublishPolicy(str, Enum):
    OPEN = "open"
    VERIFIED = "verified"
    CURATED = "curated"


#: What a request to publish leads to, when nothing holds it.
PUBLISH = "publish"
REVIEW = "review"

#: Where the registered reviewer is kept, in app.extensions: the name of
#: the service it is registered under.
EXTENSION = "splent_feature_dataset.reviewer"

#: The features of the catalog that review publications: what a product
#: whose policy is curated installs (check_at_boot).
REVIEWING_FEATURES = ("splent_feature_curation",)

#: Seconds a client is told to wait while publication is paused, when the
#: product does not say (DATASET_PUBLISH_PAUSED_RETRY_AFTER).
PAUSED_RETRY_AFTER = 3600


# ── What holds a publication ─────────────────────────────────────────────────


class PublicationHeld(DatasetMetadataValidationError):
    """A publication the hub's policy holds: nothing was published, and
    nothing was sent anywhere. API v1 answers it 423, with the ``code`` and
    the ``message`` a person reads; ``retry_after``, when there is one, is
    how long until it may be sent again."""

    code = "publication_held"
    message = "This hub holds this publication: nothing was published."
    retry_after = None

    def __init__(self, message=None, *, retry_after=None):
        super().__init__(message or self.message)
        self.message = message or self.message
        if retry_after is not None:
            self.retry_after = retry_after


class PublicationPaused(PublicationHeld):
    """DATASET_PUBLISH_PAUSED: the hub publishes nothing for now."""

    code = "publication_paused"
    message = (
        "Publication is paused on this hub for now, while it moves to a new "
        "version: nothing was published. Send it again later."
    )


class AddressUnconfirmed(PublicationHeld):
    """The policy publishes for a confirmed address, and the owner's is not."""

    code = "email_unconfirmed"
    message = (
        "Confirm the email address of this account before it publishes: "
        "nothing was published."
    )


class ReviewUnavailable(PublicationHeld):
    """The policy is curated, and no reviewer is installed: nobody would
    ever approve what is sent to review."""

    code = "publication_review_unavailable"
    message = (
        "This hub reviews what it publishes, and nobody can review it now: "
        "nothing was published. Please tell its administrators."
    )


class UnderReview(PublicationHeld):
    """Sent to review, or under review already: published once a reviewer
    approves it."""

    code = "publication_under_review"
    message = (
        "This dataset was sent for review: it is published once a curator "
        "approves it. Nothing was published yet."
    )


# ── The reviewer ─────────────────────────────────────────────────────────────


class PublicationReviewer(ABC):
    """What a feature that reviews publications answers (curation).

    Registered as a class with register_publication_reviewer and built anew
    for each call, as the service locator builds every service, so it keeps
    no state between requests. It is told what waits for it through
    dataset's signals (dataset-submitted, dataset-submission-cancelled), and
    approves and rejects through DataSetService (approve_submission,
    reject_submission).
    """

    #: The name the logs give it: "curation".
    name: str = ""

    @abstractmethod
    def is_trusted(self, user) -> bool:
        """Whether ``user`` publishes without review where the policy is
        curated."""

    @abstractmethod
    def may_review(self, user) -> bool:
        """Whether ``user`` reviews: reads the datasets that wait for review
        (access.py), and decides on them."""


def register_publication_reviewer(app, reviewer) -> None:
    """Make ``reviewer``, a subclass of PublicationReviewer, the one that
    reviews ``app``'s publications. A reviewer calls it from its
    init_feature.

    It is registered in the service locator under its class name, so a
    refinement can replace it with refine_service. TypeError for a class
    that does not implement the interface, RuntimeError for a second
    reviewer: one hub has one rule for whom it trusts. The same class
    registered again is accepted, as an app built again registers its
    features again.
    """
    name = getattr(reviewer, "__qualname__", None) or repr(reviewer)
    if not (isinstance(reviewer, type) and issubclass(reviewer, PublicationReviewer)):
        raise TypeError(
            f"{name} is not a publication reviewer: it has to subclass "
            "splent_io.splent_feature_dataset.policy.PublicationReviewer."
        )
    if getattr(reviewer, "__abstractmethods__", None):
        missing = ", ".join(sorted(reviewer.__abstractmethods__))
        raise TypeError(f"{name} does not implement {missing} of PublicationReviewer.")
    current = app.extensions.get(EXTENSION)
    if current is not None and current != reviewer.__name__:
        raise RuntimeError(
            f"Two publication reviewers: {current} and {name}. A hub has one."
        )
    app.extensions[EXTENSION] = reviewer.__name__
    register_service(app, reviewer.__name__, reviewer)


def publication_reviewer() -> PublicationReviewer | None:
    """The hub's reviewer, or None when it installs none (or outside an app)."""
    if not has_app_context():
        return None
    name = current_app.extensions.get(EXTENSION)
    if name is None:
        return None
    return get_service_class(current_app, name)()


def may_review(user) -> bool:
    """Whether ``user`` reviews this hub's publications: never, without a
    reviewer."""
    reviewer = publication_reviewer()
    return bool(reviewer is not None and reviewer.may_review(user))


# ── The policy ───────────────────────────────────────────────────────────────


def publish_policy(app=None) -> PublishPolicy:
    """DATASET_PUBLISH_POLICY, open when it is not set. A value of another
    kind is a ValueError: the framework's schema refuses it at boot, and an
    older framework leaves it to here."""
    config = (app or current_app).config
    return PublishPolicy(str(config.get("DATASET_PUBLISH_POLICY") or "open"))


def is_paused(app=None) -> bool:
    return bool((app or current_app).config.get("DATASET_PUBLISH_PAUSED"))


def paused_retry_after() -> int:
    try:
        seconds = int(current_app.config.get("DATASET_PUBLISH_PAUSED_RETRY_AFTER"))
    except (TypeError, ValueError):
        return PAUSED_RETRY_AFTER
    return seconds if seconds > 0 else PAUSED_RETRY_AFTER


def address_confirmed(user) -> bool:
    """Whether ``user`` proved its address is its own (auth's
    email_verified_at): a confirmation link, a reset link that reached it,
    a provider that vouches for it, or an administrator."""
    return getattr(user, "email_verified_at", None) is not None


def decide(dataset, *, submit_when_paused: bool = True) -> str:
    """What a request to publish ``dataset`` leads to: PUBLISH, or REVIEW
    (it waits, submitted, for a reviewer), or a PublicationHeld that says
    why it is held.

    ``submit_when_paused`` is the web's: while publication is paused it
    sends the dataset to review, when there is a reviewer. API v1 passes
    False, so a pause answers 423 and changes nothing.

    The owner is who publishes: every route that asks checks first that
    the caller is the owner, and the marketplace publishes what its own
    account owns.
    """
    status = dataset.get_status()
    if is_paused():
        if status is DatasetStatus.APPROVED or not submit_when_paused:
            raise PublicationPaused(retry_after=paused_retry_after())
        if publication_reviewer() is None:
            raise PublicationPaused(retry_after=paused_retry_after())
        if not address_confirmed(dataset.user):
            raise AddressUnconfirmed()
        return REVIEW
    # A reviewer approved it as it stands: it is not asked again.
    if status is DatasetStatus.APPROVED:
        return PUBLISH
    policy = publish_policy()
    if policy is PublishPolicy.OPEN:
        return PUBLISH
    if not address_confirmed(dataset.user):
        raise AddressUnconfirmed()
    if policy is PublishPolicy.VERIFIED:
        return PUBLISH
    reviewer = publication_reviewer()
    if reviewer is None:
        logger.error(
            "[PUBLISH] DATASET_PUBLISH_POLICY is curated and no reviewer is "
            "installed: dataset %s was not published.",
            dataset.id,
        )
        raise ReviewUnavailable()
    return PUBLISH if reviewer.is_trusted(dataset.user) else REVIEW


def check_at_boot(app) -> None:
    """Refuse to start a hub whose policy is curated and that installs no
    feature that reviews (REVIEWING_FEATURES): every publication would wait
    for a review nobody makes.

    The reviewer registers itself after this feature loads (it requires
    it), so the start reads what the product declares instead.
    """
    if publish_policy(app) is not PublishPolicy.CURATED:
        return
    declared = {
        entry.split("@", 1)[0].rsplit("/", 1)[-1]
        for entry in get_features_from_pyproject()
    }
    if declared & set(REVIEWING_FEATURES):
        return
    raise RuntimeError(
        "DATASET_PUBLISH_POLICY is curated, which needs a reviewer, and this "
        "product installs none: add splent-io/splent_feature_curation, or "
        "choose open or verified."
    )
