import importlib
import importlib.util
import logging

from flask import current_app, url_for
from flask_babel import lazy_gettext as _l
from splent_framework.assets.asset_registry import register_asset
from splent_framework.blueprints.base_blueprint import create_blueprint
from splent_framework.nav.menu_registry import (
    register_menu_item,
    register_menu_section,
)
from splent_framework.refinement.registry import get_registry
from splent_framework.services.file_access import register_file_access_resolver
from splent_framework.services.service_locator import register_service

from splent_io.splent_feature_dataset import descriptions, fair_metadata
from splent_io.splent_feature_dataset.access import (
    FILE_ACCESS_OWNER,
    DatasetAccessPolicy,
)
from splent_io.splent_feature_dataset.downloads import (
    download_formats,
    ready_formats,
    format_description,
)
from splent_io.splent_feature_dataset.editing import DatasetCommands
from splent_io.splent_feature_dataset.lineage import LineageService
from splent_io.splent_feature_dataset.policy import (
    PublicationReviewer,
    check_at_boot,
    register_publication_reviewer,
)
from splent_io.splent_feature_dataset.publication import (
    DepositionProvider,
    health_url_of,
    mints_dois,
    page_provider,
    publication_choices,
    register_deposition_provider,
)
from splent_io.splent_feature_dataset.stacked import files_nouns
from splent_io.splent_feature_dataset.services import (
    AuthorService,
    DataSetService,
    DOIMappingService,
    DSDownloadRecordService,
    DSMetaDataService,
    DSViewRecordService,
)

# What a publication provider (zenodo, local_publication) implements and
# registers itself with, from its init_feature (publication.py), and what
# the reviewer of a curated hub does (curation, policy.py).
__all__ = [
    "DepositionProvider",
    "register_deposition_provider",
    "PublicationReviewer",
    "register_publication_reviewer",
]

logger = logging.getLogger(__name__)

dataset_bp = create_blueprint(__name__)


#: The feature that serves API v1 since it left this one (H7), and the one
#: whose tokens API v1 takes.
DATASET_API = "splent_feature_dataset_api"
APIKEYS = "splent_feature_apikeys"


def serves_api_v1() -> bool:
    """Whether this feature answers API v1 (/api/v1/datasets*, /api/v1/me/
    datasets, /api/v1/files*) itself, as it did up to 0.10.0.

    Since 0.11.0 the API is dataset_api's. A product that pins this feature
    without it keeps the routes here for one minor, deprecated
    (routes_api.py), and they go in 0.12.0: install dataset_api. A product
    with dataset_api gets them from it alone, so no rule is served twice. A
    product without apikeys has no API at all: v1 takes a token, and this
    feature no longer needs apikeys to start.

    Asked of the features the product loads (the framework's registry of
    them), or, outside a product, of what can be imported.
    """
    features = get_registry().features
    if features:
        return APIKEYS in features and DATASET_API not in features
    return _importable(APIKEYS) and not _importable(DATASET_API)


def _importable(feature: str) -> bool:
    try:
        return importlib.util.find_spec(f"splent_io.{feature}") is not None
    except (ImportError, ValueError):
        return False


def serve_api_v1(state) -> None:
    """dataset_bp's routes of API v1, when this feature serves it
    (serves_api_v1). Recorded on the blueprint, so it runs as each app
    registers it, with that app's features."""
    if not serves_api_v1():
        return
    from splent_io.splent_feature_dataset import routes_api

    logger.warning(
        "dataset serves API v1 itself, deprecated since dataset 0.11.0 and "
        "gone in 0.12.0: install splent_feature_dataset_api, which serves it "
        "at the same addresses"
    )
    routes_api.register(state)


#: The feature that serves version 2.12's addresses of the BibTeX and the QR
#: since they left this one, and whose CitationService the landing asks for
#: its FAIR metadata.
CITATION = "splent_feature_citation"


def serves_citation_routes() -> bool:
    """Whether this feature answers version 2.12's addresses of the BibTeX and
    the QR itself (/doi/<doi>/bibtex, /datasets/export-bibtex/<id> and its
    -content, /doi/<doi>/qr and /datasets/<id>/qr, each with its slash), as
    it did up to 0.12.0.

    Since 0.13.0 they are citation's: a citation that takes them (0.2.0 and
    later, TAKES_V212_ADDRESSES) serves them alone, so no rule is served
    twice. A product without citation, or with an older one, keeps them
    here for one minor, deprecated (routes_citation.py), and they go in
    0.14.0: install citation. Asked of the features the product loads, or,
    outside a product, of what can be imported.
    """
    features = get_registry().features
    if not (CITATION in features if features else _importable(CITATION)):
        return True
    try:
        citation = importlib.import_module(f"splent_io.{CITATION}")
    except ImportError:
        return True
    return not getattr(citation, "TAKES_V212_ADDRESSES", False)


def serve_citation_routes(state) -> None:
    """dataset_bp's routes of 2.12's BibTeX and QR addresses, when this
    feature serves them (serves_citation_routes). Recorded on the
    blueprint, so it runs as each app registers it, with that app's
    features."""
    if not serves_citation_routes():
        return
    from splent_io.splent_feature_dataset import routes_citation

    logger.warning(
        "dataset serves version 2.12's BibTeX and QR addresses itself, "
        "deprecated since dataset 0.13.0 and gone in 0.14.0: install "
        "splent_feature_citation 0.2.0 or later, which serves them at the "
        "same addresses"
    )
    routes_citation.register(state)


def citation_endpoint(view: str) -> str | None:
    """The endpoint of ``view``, one of the 2.12 addresses (export_bibtex,
    dataset_qr_by_id…) or citation's own (cite_dataset): citation's when it
    serves it, else this feature's, None when the product serves neither.
    The pages link through it, so they name no feature they do not
    require."""
    for endpoint in (f"citation.{view}", f"dataset.{view}"):
        if endpoint_exists(endpoint):
            return endpoint
    return None


def init_feature(app):
    # A curated hub without a reviewer would publish nothing (PB-8).
    check_at_boot(app)
    if serves_api_v1():
        _register_api_scopes()
        _exempt_api_from_csrf(app)
    register_menus()
    # The looks of the home section, the DOI pill and the QR dialog, for the
    # public shell. The app shell gets the same file through layout.head.css
    # (hooks.py).
    register_asset(
        "css", "dataset.assets", order=100, subfolder="css", filename="dataset.css"
    )
    register_service(app, "DataSetService", DataSetService)
    # What changes a dataset and its versions, its owner included (DL-8),
    # by name, so a product refines them as it does any service. The offers
    # of a lineage to another account are dataset_transfer's (DL-17).
    register_service(app, "DatasetCommands", DatasetCommands)
    register_service(app, "LineageService", LineageService)
    register_service(app, "DSMetaDataService", DSMetaDataService)
    register_service(app, "AuthorService", AuthorService)
    register_service(app, "DOIMappingService", DOIMappingService)
    register_service(app, "DSViewRecordService", DSViewRecordService)
    register_service(app, "DSDownloadRecordService", DSDownloadRecordService)
    # Who may read a dataset and its files, one rule for every feature
    # (access.py): on the framework's file access, and as a service for the
    # features stacked on top.
    register_service(app, "DatasetAccessPolicy", DatasetAccessPolicy)
    register_file_access_resolver(FILE_ACCESS_OWNER, DatasetAccessPolicy().resolve)
    # The published datasets, their facets and orders, for a search feature
    # and explore to browse (search_sources.py).
    from splent_io.splent_feature_dataset.search_sources import (
        register as register_search_source,
    )

    register_search_source(app)
    # The versions of a lineage the visitor may read, for the dataset page,
    # which hubfile draws too.
    app.add_template_global(
        DatasetAccessPolicy().readable_versions, name="readable_versions"
    )
    # The formats of the download menus, a global: the menus are macros
    # other templates import, which see no context (downloads.py).
    app.add_template_global(download_formats, name="download_formats")
    app.add_template_global(ready_formats, name="ready_formats")
    app.add_template_global(format_description, name="format_description")
    # The providers the publish dialog offers, when the product has several,
    # and what the pages say of publishing from them: the provider they name,
    # whether its identifiers are DOIs, where its check is (publication.py).
    app.add_template_global(publication_choices, name="publication_providers")
    app.add_template_global(page_provider, name="publication_provider")
    app.add_template_global(mints_dois, name="publication_mints_dois")
    app.add_template_global(health_url_of, name="publication_health_url")
    # What the pages call a dataset's files, from the features that hold
    # them (stacked.py): files, or uvl's models.
    app.add_template_global(files_nouns, name="dataset_files_nouns")
    # The license every dataset is published under (fair_metadata.py), for
    # the dataset page however a route draws it (hubfile's file pages too).
    app.add_template_global(fair_metadata.dataset_license, name="dataset_license")
    # The longest description the forms take (descriptions.py), for the
    # textarea of every page that draws the form, uvl's import's included.
    app.add_template_global(descriptions.MAX_LENGTH, name="description_max_length")


def register_menus():
    """The Datasets section of the application shell's sidebar.

    A section of its own for the signed-in accounts, after the main one:
    the upload, current on the import page as well, and My datasets,
    current on the edit form a dataset of the list opens. The registry
    leaves out an entry whose endpoint the product does not serve, so a
    product that cannot upload shows My datasets alone.
    """
    register_menu_section("datasets", _l("Datasets"), 110)
    register_menu_item(
        "dataset_upload",
        _l("Upload dataset"),
        endpoint="dataset.create_dataset",
        icon="upload",
        section="datasets",
        order=10,
        match=("dataset.create_dataset", "dataset.import_dataset"),
    )
    register_menu_item(
        "dataset_list",
        _l("My datasets"),
        endpoint="dataset.list_dataset",
        icon="folder",
        section="datasets",
        order=20,
        match=("dataset.list_dataset", "dataset.edit_metadata"),
    )


def _register_api_scopes():
    """The scopes the REST API checks (routes_api.py), declared by the feature
    that checks them so a token can be granted them, while it is this one
    (serves_api_v1): dataset_api registers them otherwise, as the aliases of
    its datasets:* scopes. A product narrows what it offers with apikeys'
    APIKEYS_SCOPES and APIKEYS_DEFAULT_SCOPES.

    write_dataset lets a token publish under its owner's name, so it is
    offered but never granted to a caller that does not ask for it.

    The registry and its ``default`` argument came in the same apikeys
    release, so a registry that is there takes the argument. apikeys is
    imported by name: a product without it has no API to register for.
    """
    try:
        register_api_scope = importlib.import_module(
            "splent_io.splent_feature_apikeys.scopes"
        ).register_api_scope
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
    """The REST API authenticates with a token, so it is outside CSRF.

    The upload also takes the session (routes_api.py). That holds only while
    the session cookie is SameSite=Lax, the framework's default: a browser
    then sends it with no POST from another site, so no other site can post
    as the user. A product that relaxes the cookie has to give the upload a
    CSRF defence of its own first.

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


def endpoint_exists(endpoint: str) -> bool:
    """Whether the product serves this endpoint.

    The dataset pages link to actions other features (or later parts of this
    one) provide: uploading, editing, publishing. A link is only drawn when
    its endpoint exists, so the pages work with whatever is installed.
    """
    return endpoint in current_app.view_functions


# The pages besides the login where a caller that is not signed in can get
# in, each one only when the product serves it.
SIGN_IN_PAGES = (
    ("signup_url", "signup.show_signup_form"),
    ("orcid_url", "orcid.login"),
)


def sign_in_links() -> dict[str, str]:
    """Where a caller that is not signed in can get in, as absolute URLs:
    login_url, plus signup_url and orcid_url when the product serves them.

    The upload's 401 carries them (routes_api.py). A feature that sends the
    same caller to sign in reuses this, so every answer names the same pages.
    """
    links = {"login_url": url_for("auth.login", _external=True)}
    for key, endpoint in SIGN_IN_PAGES:
        if endpoint_exists(endpoint):
            links[key] = url_for(endpoint, _external=True)
    return links


def inject_context_vars(app):
    return {"endpoint_exists": endpoint_exists, "citation_endpoint": citation_endpoint}
