"""
dataset feature configuration.

Injects environment variables into Flask app.config.
Every value has a working default, so the feature needs no .env entry to run.

To regenerate from source code: splent feature:inject-config splent_feature_dataset
"""

import os

# Where a model may be imported from by URL (/dataset/import?import=<url>):
# the flamapy IDE and GitHub's raw files, the two places the IDE hands over.
DEFAULT_IMPORT_HOSTS = "ide.flamapy.org,raw.githubusercontent.com"
DEFAULT_IMPORT_MAX_BYTES = 10 * 1024 * 1024


def import_hosts(value) -> list[str]:
    """The host names a comma separated DATASET_IMPORT_ALLOWED_HOSTS names
    (a list is taken as it is), lower case and without blanks."""
    items = value if isinstance(value, (list, tuple)) else str(value or "").split(",")
    return [
        str(item).strip().lower().rstrip(".") for item in items if str(item).strip()
    ]


def _int(value, default: int) -> int:
    try:
        return int(value or default)
    except ValueError:
        return default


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
            # The hosts a model may be imported from by URL, the flamapy IDE's
            # way in. Any other host is refused, and so is a host that
            # resolves to a private, loopback or link-local address, so the
            # import cannot be pointed at the hub's own network (UV-1).
            "DATASET_IMPORT_ALLOWED_HOSTS": import_hosts(
                os.getenv("DATASET_IMPORT_ALLOWED_HOSTS", DEFAULT_IMPORT_HOSTS)
            ),
            # The most bytes an imported model may have.
            "DATASET_IMPORT_MAX_BYTES": _int(
                os.getenv("DATASET_IMPORT_MAX_BYTES", ""), DEFAULT_IMPORT_MAX_BYTES
            ),
        }
    )
