import logging

from flask import current_app
from flask_babel import lazy_gettext as _l
from splent_framework.assets.asset_registry import register_asset
from splent_framework.blueprints.base_blueprint import create_blueprint
from splent_framework.services.service_locator import register_service

from splent_io.splent_feature_dataset.services import (
    AuthorService,
    DataSetService,
    DOIMappingService,
    DSDownloadRecordService,
    DSMetaDataService,
    DSViewRecordService,
)

logger = logging.getLogger(__name__)

dataset_bp = create_blueprint(__name__)


def init_feature(app):
    _register_api_scopes()
    # The looks of the home section, the DOI pill and the QR dialog, for the
    # public shell. The app shell gets the same file through layout.head.css
    # (hooks.py).
    register_asset(
        "css", "dataset.assets", order=100, subfolder="css", filename="dataset.css"
    )
    _exempt_api_from_csrf(app)
    _allow_flamapy_ide_uploads(app)
    register_service(app, "DataSetService", DataSetService)
    register_service(app, "DSMetaDataService", DSMetaDataService)
    register_service(app, "AuthorService", AuthorService)
    register_service(app, "DOIMappingService", DOIMappingService)
    register_service(app, "DSViewRecordService", DSViewRecordService)
    register_service(app, "DSDownloadRecordService", DSDownloadRecordService)


def _register_api_scopes():
    """The scopes the REST API checks (routes_api.py), declared by the feature
    that checks them so a token can be granted them. A product narrows what
    it offers with apikeys' APIKEYS_SCOPES and APIKEYS_DEFAULT_SCOPES.

    write_dataset lets a token publish under its owner's name, so it is
    offered but never granted to a caller that does not ask for it.

    The registry and its ``default`` argument came in the same apikeys
    release, so a registry that is there takes the argument.
    """
    try:
        from splent_io.splent_feature_apikeys.scopes import register_api_scope
    except (ImportError, AttributeError):
        # An apikeys release older than its scope registry, which other
        # products still pin. The product starts all the same, its tokens
        # carry the scopes that release defines, and no token can be granted
        # the two below, so the API refuses what needs them.
        logger.warning(
            "apikeys has no scope registry (it is older than one), so "
            "read_dataset and write_dataset are not registered and no token "
            "can be granted them"
        )
        return
    register_api_scope("read_dataset", _l("Read datasets and their files"))
    register_api_scope(
        "write_dataset", _l("Upload, publish and version datasets"), default=False
    )


def _exempt_api_from_csrf(app):
    """The REST API authenticates with a token, never with the session cookie.

    CSRF protection is registered after the features, so the exemption is
    made on the first request instead, by a handler that runs before CSRF's
    own check (it was registered first).
    """

    @app.before_request
    def _exempt():
        csrf = app.extensions.get("splent_csrf")
        if csrf is None or getattr(csrf, "_dataset_api_exempted", False):
            return
        from splent_io.splent_feature_dataset import routes_api

        for name, view in vars(routes_api).items():
            if callable(view) and name.startswith("api_"):
                csrf.exempt(f"{routes_api.__name__}.{name}")
        csrf._dataset_api_exempted = True


def _allow_flamapy_ide_uploads(app):
    """flamapyIDE saves a model to the hub with the user's session, from its
    own site, so /api/v1/datasets/upload is open to FLAMAPY_IDE_ORIGINS."""
    import os

    from flask_cors import CORS

    origins = [
        origin.strip()
        for origin in os.getenv("FLAMAPY_IDE_ORIGINS", "https://ide.flamapy.org").split(
            ","
        )
        if origin.strip()
    ]
    CORS(
        app,
        resources={
            r"/api/v1/datasets/upload": {
                "origins": origins,
                "supports_credentials": True,
            }
        },
    )


def endpoint_exists(endpoint: str) -> bool:
    """Whether the product serves this endpoint.

    The dataset pages link to actions other features (or later parts of this
    one) provide: uploading, editing, publishing. A link is only drawn when
    its endpoint exists, so the pages work with whatever is installed.
    """
    return endpoint in current_app.view_functions


def inject_context_vars(app):
    return {"endpoint_exists": endpoint_exists}
