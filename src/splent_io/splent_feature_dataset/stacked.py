"""The features stacked on top, reached without importing them.

Uploading files takes hubfile (and a file type, uvl's), publishing takes a
provider (zenodo, local_publication: publication.py), crediting an ORCID
takes orcid, and the notices take mail. All of them sit above this
feature, so it reaches them through the service locator and never imports
them: the lookups are soft, the feature works with whatever is installed,
and the dependency stays one-way. What the pages call a dataset's files is
theirs to say too, through a template hook (files_nouns).
"""

from flask_babel import gettext as _
from splent_framework.hooks.template_hooks import get_template_hooks
from splent_framework.services.service_locator import service_proxy

from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError


def optional(name: str):
    """The registered service ``name``, or None when its feature is absent."""
    try:
        return service_proxy(name)._get_current_object()
    except KeyError:
        return None


def required(name: str):
    """Like optional, but an absent feature is a validation error the user
    can read, not a crash."""
    service = optional(name)
    if service is None:
        raise DatasetMetadataValidationError(
            f"This product cannot do that: {name} is not installed."
        )
    return service


def storage():
    """hubfile's StorageService, which keeps a dataset's files by key and
    knows how to archive them and send them to the trash; None when the
    product has no hubfile, and so no files, or there is no app to ask."""
    try:
        return optional("StorageService")
    except RuntimeError:
        return None


def upload_error() -> tuple:
    """hubfile's UploadError, what a refused file raises, caught without
    importing it (an empty tuple without hubfile)."""
    uploads = optional("UploadSessionService")
    error = getattr(uploads, "UploadError", None)
    return (error,) if error else ()


def files_nouns() -> dict:
    """What the pages call the files of a dataset, as {"noun": ...,
    "nouns": ...}: file and files, unless a feature that knows them says
    otherwise through dataset.files.nouns (uvl, on a hub of UVL models:
    model and models, as uvlhub always called them). A template global
    (dataset_files_nouns)."""
    nouns = {"noun": _("file"), "nouns": _("files")}
    for hook in get_template_hooks("dataset.files.nouns"):
        nouns.update(hook() or {})
    return nouns
