"""
dataset feature configuration.

Injects environment variables into Flask app.config.
Every value has a working default, so the feature needs no .env entry to run.

[tool.splent.config_schema] in pyproject.toml declares the type of every
key. A framework that reads it (1.22.0 and later) resolves them itself right
after inject_config, over what this module wrote; an older one leaves them
to this module.

To regenerate from source code: splent feature:inject-config splent_feature_dataset
"""

import os

#: The license every dataset is published under, as an SPDX identifier.
DEFAULT_LICENSE = "CC-BY-4.0"

#: How the home page orders its top datasets (hooks.home_datasets).
DEFAULT_HOME_ORDER = "newest"

#: Seconds a request that publishes waits for the record (publishing.py).
DEFAULT_PUBLISH_WAIT = 100

#: Publications of one account under way at once, at most.
DEFAULT_PUBLISH_MAX_IN_FLIGHT = 3

#: What a deposit carries: the dataset's files alone.
DEFAULT_DEPOSIT_CONTENT = "sources"

#: Who publishes, and whether somebody looks first (policy.py).
DEFAULT_PUBLISH_POLICY = "open"

#: Seconds a client is told to wait while publication is paused.
DEFAULT_PUBLISH_PAUSED_RETRY_AFTER = 3600

#: Where whether an ORCID iD exists is asked, after the commit (authors.py).
DEFAULT_ORCID_CHECK_URL = "https://pub.orcid.org/v3.0"

TRUE_WORDS = frozenset({"1", "true", "yes", "on"})


def _whole(raw, default: int) -> int:
    """A whole number from zero up, or the default when it is not one."""
    try:
        value = int(raw or default)
    except ValueError:
        return default
    return value if value >= 0 else default


def inject_config(app):
    app.config.update(
        {
            # Who publishes the datasets: the publisher, provider and data
            # catalog their FAIR metadata names, and the site the mails and
            # messages about them name. Empty uses SITE_NAME when the
            # metadata is built (it may come from a feature that loads after
            # this one), and without one the host name of the catalog.
            "DATASET_PUBLISHER_NAME": os.getenv("DATASET_PUBLISHER_NAME", ""),
            # Address of that catalog, the publisher's url in the metadata.
            # Empty uses the site's own external address: the one the request
            # reached, or PREFERRED_URL_SCHEME and SERVER_NAME outside one.
            "DATASET_CATALOG_URL": os.getenv("DATASET_CATALOG_URL", ""),
            # An image in the product's static folder drawn in the middle of
            # the PNG and JPG QR codes, for example media/logos/logo.png.
            # Empty draws none.
            "DATASET_QR_LOGO": os.getenv("DATASET_QR_LOGO", ""),
            # The license of every dataset, which its FAIR metadata and its
            # deposit name (fair_metadata.dataset_license).
            "DATASET_LICENSE": os.getenv("DATASET_LICENSE", "") or DEFAULT_LICENSE,
            # The datasets the home page puts first: the newest, those that
            # hold the most files, or the best rated (with rating).
            "DATASET_HOME_ORDER": os.getenv("DATASET_HOME_ORDER", "")
            or DEFAULT_HOME_ORDER,
            # The provider a publication goes through when it names none and
            # the product installs several (publication.py). Empty: the only
            # one installed.
            "DATASET_PUBLICATION_PROVIDER": os.getenv(
                "DATASET_PUBLICATION_PROVIDER", ""
            ),
            # Seconds a request that publishes (the web's, API v1's) waits
            # for the record before it answers that it is still under way.
            "DATASET_PUBLISH_WAIT": _whole(
                os.getenv("DATASET_PUBLISH_WAIT"), DEFAULT_PUBLISH_WAIT
            ),
            # Publications of one account under way at once; 0 for no limit.
            "DATASET_PUBLISH_MAX_IN_FLIGHT": _whole(
                os.getenv("DATASET_PUBLISH_MAX_IN_FLIGHT"),
                DEFAULT_PUBLISH_MAX_IN_FLIGHT,
            ),
            # What a deposit carries: sources, or sources_and_derived.
            "DATASET_DEPOSIT_CONTENT": os.getenv("DATASET_DEPOSIT_CONTENT", "")
            or DEFAULT_DEPOSIT_CONTENT,
            # Who publishes: open, verified (a confirmed address) or
            # curated (a reviewer approves the accounts it does not trust).
            "DATASET_PUBLISH_POLICY": os.getenv("DATASET_PUBLISH_POLICY", "")
            or DEFAULT_PUBLISH_POLICY,
            # Every publication held, whatever the policy: the cutover.
            "DATASET_PUBLISH_PAUSED": (
                os.getenv("DATASET_PUBLISH_PAUSED", "").strip().lower() in TRUE_WORDS
            ),
            # Seconds a client is told to wait while it is (Retry-After).
            "DATASET_PUBLISH_PAUSED_RETRY_AFTER": _whole(
                os.getenv("DATASET_PUBLISH_PAUSED_RETRY_AFTER"),
                DEFAULT_PUBLISH_PAUSED_RETRY_AFTER,
            ),
            # What a description keeps (descriptions.py, DS-1): element
            # names, comma separated, of descriptions.SAFE_TAGS. Empty keeps
            # descriptions.DEFAULT_ALLOWED_TAGS.
            "DATASET_DESCRIPTION_ALLOWED_TAGS": [
                tag.strip()
                for tag in os.getenv("DATASET_DESCRIPTION_ALLOWED_TAGS", "").split(",")
                if tag.strip()
            ],
            # orcid.org's public API, which is asked, in the background,
            # whether the ORCID iDs a dataset credits exist (DL-5). Empty
            # asks nothing: a deployment without a way out.
            "DATASET_ORCID_CHECK_URL": os.getenv(
                "DATASET_ORCID_CHECK_URL", DEFAULT_ORCID_CHECK_URL
            ),
        }
    )
