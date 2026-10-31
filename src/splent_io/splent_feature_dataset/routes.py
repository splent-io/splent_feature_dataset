import logging
import os
import shutil
import tempfile
from datetime import datetime

from flask import (
    abort,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_babel import gettext as _
from flask_login import current_user
from splent_framework.decorators.decorators import has_role
from splent_framework.services.service_locator import service_proxy

from splent_io.splent_feature_auth.decorators import login_required
from splent_io.splent_feature_dataset import credits, dataset_bp, downloads
from splent_io.splent_feature_dataset import publication
from splent_io.splent_feature_dataset.access import DatasetAccessPolicy
from splent_io.splent_feature_dataset.citation import citation
from splent_io.splent_feature_dataset import fair_metadata
from splent_io.splent_feature_dataset.models import (
    WITHDRAWAL_REASON_LABELS,
    DataSet,
    DatasetStatus,
)
from splent_io.splent_feature_dataset.stacked import optional

logger = logging.getLogger(__name__)


def _plain_400(message: str):
    """A 400 whose body is ``message``, as plain text."""
    return make_response(message, 400, {"Content-Type": "text/plain; charset=utf-8"})


dataset_service = service_proxy("DataSetService")
lineage = service_proxy("LineageService")
access = DatasetAccessPolicy()
doi_mapping_service = service_proxy("DOIMappingService")
ds_view_record_service = service_proxy("DSViewRecordService")
ds_download_record_service = service_proxy("DSDownloadRecordService")


#: The groups My datasets filters by, in the order of its filter (UXA-49).
LIST_GROUPS = ("draft", "review", "published", "withdrawn")


def list_group(dataset: DataSet) -> str:
    """The group of My datasets ``dataset`` is in: a draft (publishing, or
    whose publication failed, too), one in review, published (its changes
    on its provider or not) or withdrawn."""
    if dataset.is_withdrawn():
        return "withdrawn"
    if dataset.is_published() or dataset.is_synchronized():
        return "published"
    if dataset.get_status() in (DatasetStatus.SUBMITTED, DatasetStatus.APPROVED):
        return "review"
    return "draft"


@dataset_bp.route("/datasets/list", methods=["GET"])
@login_required
def list_dataset():
    """My datasets: one list, the latest change first, filtered by group
    (?status=draft). The publish dialog of a version draft says what it
    changes in the files of the version it comes from (DL-4), and that of a
    draft whose credit names co-authors without their declaration asks for
    it (D18). ?done=<id>, where the page goes once a dataset is sent to
    publish, says how that went, from the dataset's own state."""
    drafts = dataset_service.get_unsynchronized_datasets_by_user(current_user.id)
    datasets = drafts + dataset_service.get_synchronized_datasets_by_user(
        current_user.id
    )
    datasets.sort(key=lambda d: d.updated_at or d.created_at, reverse=True)
    rows = [(dataset, list_group(dataset)) for dataset in datasets]
    counts = {group: 0 for group in LIST_GROUPS}
    for _dataset, group in rows:
        counts[group] += 1
    status = request.args.get("status")
    if status not in LIST_GROUPS:
        status = None
    done_id = request.args.get("done", type=int)
    return render_template(
        "dataset/list_datasets.html",
        rows=[row for row in rows if status is None or row[1] == status],
        counts=counts,
        total=len(rows),
        status=status,
        done=next((d for d in datasets if d.id == done_id), None),
        license=fair_metadata.dataset_license(),
        version_changes={
            dataset.id: lineage.changes(dataset)
            for dataset in drafts
            if dataset.dataset_origin_id is not None
        },
        undeclared={
            dataset.id
            for dataset in drafts
            if credits.needs_declaration(dataset) and not credits.is_declared(dataset)
        },
        declaration_text=credits.DECLARATION_TEXT,
    )


@dataset_bp.route("/datasets/providers/<string:name>/health", methods=["GET"])
@login_required
def provider_health(name):
    """Whether the publication provider ``name`` answers right now, for the
    retry dialog of My datasets: the check a provider points its health_url
    at unless it has one of its own (publication.py). Read only, so any
    signed-in account may ask; a provider the product does not install is
    a 404."""
    if name not in publication.provider_names():
        abort(404)
    provider = publication.get_provider(name)
    label = publication.provider_label(name)
    if not provider.is_configured():
        message = _("%(provider)s is not set up on this hub.", provider=label)
    elif provider.health():
        return jsonify({"success": True, "messages": []})
    else:
        message = _("%(provider)s is currently unavailable.", provider=label)
    return jsonify({"success": False, "messages": [message]})


# Sent by a format menu along with the formats ticked in it (the home
# section's). A link without "formats" asks for every format, and a menu sent
# with none ticked asks for none, which is refused rather than read the same.
FORMATS_CHOSEN_FIELD = "formats_chosen"


@dataset_bp.route("/datasets/download/<int:dataset_id>", methods=["GET"])
def download_dataset(dataset_id):
    # A draft is its owner's: anyone else is told it does not exist (DS-2).
    dataset = access.readable_or_404(dataset_service.get_or_404(dataset_id))
    selected_formats = request.args.getlist("formats")
    if not selected_formats:
        if request.args.get(FORMATS_CHOSEN_FIELD):
            # Plain text, so the reason shows with no page around it.
            return _plain_400(_("Choose at least one format to download."))
        selected_formats = None

    try:
        zip_path = downloads.zip_of(dataset, formats=selected_formats)
    except ValueError as exc:
        abort(400, description=str(exc))

    if not zip_path or not os.path.exists(zip_path):
        abort(404, description="ZIP file not found.")

    user_cookie = ds_download_record_service.create_cookie(dataset)

    # A temporary of the storage. send_file opens it right away, so its
    # folder goes now and the download is not cut short; one a crash leaves
    # behind expires with the other temporaries.
    try:
        resp = make_response(
            send_file(zip_path, as_attachment=True, mimetype="application/zip")
        )
    finally:
        shutil.rmtree(os.path.dirname(zip_path), ignore_errors=True)
    resp.set_cookie("download_cookie", user_cookie)
    return resp


@dataset_bp.route("/datasets/download/all", methods=["GET"])
def download_all_dataset():
    selected_formats = request.args.getlist("formats")
    selected_formats = selected_formats if selected_formats else None

    # Create a temporary directory
    temp_dir = tempfile.mkdtemp()
    zip_path = os.path.join(temp_dir, "all_datasets.zip")

    try:
        # Build the ZIP file
        downloads.zip_all(zip_path, formats=selected_formats)

        # Build the filename with the current date
        current_date = datetime.now().strftime("%Y_%m_%d")
        zip_filename = f"all_datasets_{current_date}.zip"

        # Send the file as the response (send_file opens it right away, so
        # removing the folder below does not cut the download short).
        return send_file(zip_path, as_attachment=True, download_name=zip_filename)
    except ValueError as exc:
        abort(400, description=str(exc))
    finally:
        if os.path.exists(temp_dir):
            shutil.rmtree(temp_dir)


def _render_dataset(dataset: DataSet, landing=None):
    """The dataset page. Its file workbench comes from the features that own
    the files (hubfile, uvl…) through the dataset.view.* hooks, and the FAIR
    metadata of its head from citation's (dataset.view.head) on its landing,
    whose canonical address and cite-as ``landing`` holds.

    An administrator gets the withdrawal of a published dataset (DL-2)."""
    can_withdraw = dataset.is_published() and has_role(
        "admin", endpoint="dataset.withdraw_dataset"
    )
    return render_template(
        "dataset/view_dataset.html",
        dataset=dataset,
        hubfiles=dataset.files(),
        landing=landing,
        can_withdraw=can_withdraw,
        withdrawal_reasons=[
            (reason.value, label) for reason, label in WITHDRAWAL_REASON_LABELS.items()
        ],
        license=fair_metadata.dataset_license(),
    )


@dataset_bp.route("/doi/<path:doi>", methods=["GET"])
@dataset_bp.route("/doi/<path:doi>/", methods=["GET"])
def subdomain_index(doi):
    # Redirect if the DOI has been superseded
    new_doi = doi_mapping_service.get_new_doi(doi)
    if new_doi:
        return redirect(url_for("dataset.subdomain_index", doi=new_doi), code=302)

    # Look up the dataset by DOI. Metadata a deletion left behind, with no
    # dataset any more, answered with a 500 (DL-2).
    dataset = dataset_service.find_by_doi(doi)
    if dataset is None:
        return _latest_of_concept(doi)
    return landing_response(dataset)


def _latest_of_concept(concept_doi: str):
    """What a concept DOI answers (CT-4): a 302 to the newest published
    version of its lineage, which is what the concept resolves to at
    Zenodo, and a 404 for a DOI that is neither a version's nor a
    concept's. The CLI's spl:outdated follows it. citation says which
    version that is, when the product has it; without it, the lineage."""
    citation_service = optional("CitationService")
    if citation_service is not None:
        latest = citation_service.latest_for_concept(concept_doi)
    else:
        versions = [
            version
            for version in lineage.get_lineage_by_concept_doi(concept_doi)
            if version.is_published() and version.ds_meta_data.dataset_doi
        ]
        latest = versions[-1] if versions else None
    if latest is None or not latest.ds_meta_data.dataset_doi:
        abort(404)
    location = url_for("dataset.subdomain_index", doi=latest.ds_meta_data.dataset_doi)
    response = redirect(location, code=302)
    response.headers["Link"] = f'<{location}>; rel="latest-version"'
    return response


@dataset_bp.route("/records/<string:pid>", methods=["GET"])
@dataset_bp.route("/records/<string:pid>/", methods=["GET"])
def record(pid):
    """The canonical landing of a dataset (CO-5): /records/<public_id>/,
    the page, the FAIR metadata and the tombstone /doi/<doi>/ answers, for
    a dataset that was published. A draft has no landing (404).

    It is also the landing of an identifier of the hub's own:
    local_publication publishes a dataset under its public id, and serves
    no landing of its own."""
    dataset = dataset_service.find_by_public_id(pid)
    if dataset is None or not dataset.is_synchronized():
        abort(404)
    return landing_response(dataset)


def landing_response(dataset: DataSet):
    """The landing of a published dataset: its tombstone when it was
    withdrawn (DL-2), and its page otherwise. The /doi landing answers with
    it, and so does /records/<public_id>/.

    Its FAIR metadata are citation's (CT-1, CT-4), asked through the
    CitationService the product has: the description a client asks for by
    content negotiation, the signposting of its Link header, the canonical
    address and the cite-as of its page, and its head (dataset.view.head).
    Without citation the landing answers its page, cited as its DOI."""
    # A withdrawn dataset leaves its tombstone at its identifier (DL-2).
    if dataset.is_withdrawn():
        return _tombstone(dataset)
    access.readable_or_404(dataset)

    citation_service = optional("CitationService")
    doi_url = (
        f"https://doi.org/{dataset.ds_meta_data.dataset_doi}"
        if dataset.ds_meta_data.dataset_doi
        else None
    )
    if citation_service is None:
        landing = {"canonical": dataset.landing_url(), "cite_as": doi_url}
        link = f'<{doi_url}>; rel="cite-as"' if doi_url else None
    else:
        # Content negotiation: machine clients get the description they ask.
        described = citation_service.negotiate(request.accept_mimetypes)
        link = citation_service.link_header(dataset)
        if described is not None:
            resp = citation_service.response(dataset, described.key)
            if resp.status_code == 200:
                resp.headers["Link"] = link
            resp.headers["Vary"] = "Accept"
            return resp
        canonical = citation_service.canonical_landing(dataset)
        landing = {"canonical": canonical, "cite_as": doi_url or canonical}

    user_cookie = ds_view_record_service.create_cookie(dataset=dataset)
    resp = make_response(_render_dataset(dataset, landing=landing))
    resp.set_cookie("view_cookie", user_cookie)
    if link:
        resp.headers["Link"] = link
    if citation_service is not None:
        resp.headers["Vary"] = "Accept"
    return resp


@dataset_bp.route(
    "/datasets/<int:dataset_id>/draft/", methods=["GET"], endpoint="view_draft"
)
@dataset_bp.route("/datasets/unsynchronized/<int:dataset_id>/", methods=["GET"])
@login_required
def get_unsynchronized_dataset(dataset_id):
    """A draft, for whoever may read it: its owner and an administrator
    (DS-2). A published dataset has its page at its landing.

    The pages link /datasets/<id>/draft/ (view_draft); uvlhub's
    /datasets/unsynchronized/<id>/ answers the same, for the links already
    out there, and its endpoint stays for url_for."""
    dataset = access.readable_or_404(dataset_service.get_or_404(dataset_id))
    if dataset.is_synchronized():
        abort(404)

    return _render_dataset(dataset)


# What a machine client of the landing asks for (JSON-LD, Turtle, DataCite,
# RDF/XML), which a tombstone answers as JSON.
_MACHINE_FORMATS = (
    "text/turtle",
    "application/x-turtle",
    "application/rdf+xml",
    "application/ld+json",
    "application/vnd.datacite.datacite+json",
)


def _tombstone(dataset: DataSet):
    """What the DOI of a withdrawn dataset answers: 410, or 451 when the law
    took it down, with its citation, why and when it went, and a link to the
    record at its publisher (DL-2). JSON for a client that does not ask for
    HTML."""
    status = 451 if dataset.is_legally_withdrawn() else 410
    meta = dataset.ds_meta_data
    citation_service = optional("CitationService")
    tombstone = {
        "doi": meta.dataset_doi,
        "doi_url": f"https://doi.org/{meta.dataset_doi}" if meta.dataset_doi else None,
        "title": meta.title,
        # citation's line when the product has it (CT-1), else this one's.
        "citation": (
            citation_service.citation_text(dataset)
            if citation_service is not None
            else citation(dataset, request.host_url)
        ),
        "reason": dataset.withdrawal_reason,
        "reason_label": dataset.withdrawal_label(),
        "note": dataset.withdrawal_note,
        "withdrawn_at": (
            dataset.withdrawn_at.isoformat() if dataset.withdrawn_at else None
        ),
        "record_url": dataset.record_url(),
    }
    # The machine clients of the landing (JSON-LD, Turtle, DataCite) get
    # the tombstone as JSON: nothing of the dataset's metadata to harvest.
    best = request.accept_mimetypes.best_match(
        ["text/html", "application/json", *_MACHINE_FORMATS], default="text/html"
    )
    if best != "text/html":
        resp = make_response({"error": "withdrawn", **tombstone}, status)
    else:
        resp = make_response(
            render_template(
                "dataset/tombstone.html", dataset=dataset, tombstone=tombstone
            ),
            status,
        )
    resp.headers["Vary"] = "Accept"
    if tombstone["doi_url"]:
        resp.headers["Link"] = f'<{tombstone["doi_url"]}>; rel="cite-as"'
    return resp


# ── Claims about the authorship (D18) ───────────────────────────────────────


@dataset_bp.route(
    "/datasets/<int:dataset_id>/authorship-claim", methods=["GET", "POST"]
)
def authorship_claim(dataset_id):
    """Ask to be taken off the authors of a published dataset, to have a
    credit corrected, or to be credited (D18): anyone, with an account or
    not, since a co-author without one is credited too. The request goes by
    mail to the dataset's owner and the hub's administrators, who answer
    it; nothing changes here."""
    dataset = access.readable_or_404(dataset_service.get_or_404(dataset_id))
    if not dataset.is_published():
        abort(404)
    authors = [author.name for author in dataset.public_authors()]
    sent = False
    error = None
    values = {
        "name": "",
        "email": getattr(current_user, "email", "") or "",
        "kind": "correct",
        "author": "",
        "message": "",
    }
    if request.method == "POST":
        values.update({key: request.form.get(key, "") for key in values})
        # A field no person fills in, which a bot does.
        if request.form.get("website"):
            abort(400)
        author = values["author"] if values["author"] in authors else None
        try:
            credits.send_claim(
                dataset,
                values["name"],
                values["email"],
                values["kind"],
                values["message"],
                author=author,
            )
            sent = True
        except credits.ClaimRefused as exc:
            error = str(exc)
    return render_template(
        "dataset/authorship_claim.html",
        dataset=dataset,
        authors=authors,
        kinds=credits.CLAIM_KINDS,
        values=values,
        sent=sent,
        error=error,
    ), (400 if error else 200)


# ── /profile/summary: uvlhub 2.12's page, now My datasets ─────────────────


@dataset_bp.route("/profile/summary")
@login_required
def my_profile():
    """uvlhub 2.12's profile summary, which said again what the profile and
    My datasets say: the address goes on, to My datasets."""
    return redirect(url_for("dataset.list_dataset"), code=301)


# The pages that change things live in their own module. API v1 is
# dataset_api's; this feature serves it itself only in a product without
# dataset_api, for one minor (serve_api_v1, routes_api.py). uvlhub 2.12's
# BibTeX and QR addresses are citation's, and this feature serves them only
# in a product whose citation does not, for one minor (serve_citation_routes,
# routes_citation.py).
from splent_io.splent_feature_dataset import routes_edit  # noqa: E402,F401
from splent_io.splent_feature_dataset import (  # noqa: E402
    serve_api_v1,
    serve_citation_routes,
)

dataset_bp.record(serve_api_v1)
dataset_bp.record(serve_citation_routes)
