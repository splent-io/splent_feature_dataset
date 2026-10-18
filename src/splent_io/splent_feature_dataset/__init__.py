from flask import current_app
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

dataset_bp = create_blueprint(__name__)


def init_feature(app):
    _exempt_api_from_csrf(app)
    _allow_flamapy_ide_uploads(app)
    register_service(app, "DataSetService", DataSetService)
    register_service(app, "DSMetaDataService", DSMetaDataService)
    register_service(app, "AuthorService", AuthorService)
    register_service(app, "DOIMappingService", DOIMappingService)
    register_service(app, "DSViewRecordService", DSViewRecordService)
    register_service(app, "DSDownloadRecordService", DSDownloadRecordService)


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
    """flamapyIDE saves a model to UVLHub with the user's session, from its
    own site: uvlhub opened /api/v1/datasets/upload to FLAMAPY_IDE_ORIGINS."""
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
