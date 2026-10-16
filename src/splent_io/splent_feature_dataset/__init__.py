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
    register_service(app, "DataSetService", DataSetService)
    register_service(app, "DSMetaDataService", DSMetaDataService)
    register_service(app, "AuthorService", AuthorService)
    register_service(app, "DOIMappingService", DOIMappingService)
    register_service(app, "DSViewRecordService", DSViewRecordService)
    register_service(app, "DSDownloadRecordService", DSDownloadRecordService)


def endpoint_exists(endpoint: str) -> bool:
    """Whether the product serves this endpoint.

    The dataset pages link to actions other features (or later parts of this
    one) provide: uploading, editing, publishing. A link is only drawn when
    its endpoint exists, so the pages work with whatever is installed.
    """
    return endpoint in current_app.view_functions


def inject_context_vars(app):
    return {"endpoint_exists": endpoint_exists}
