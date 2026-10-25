import json
import logging
import os
import shutil
import tempfile
from datetime import datetime
from io import BytesIO

import qrcode
from flask import (
    abort,
    current_app,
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
from PIL import Image, ImageDraw
from qrcode.image.styledpil import StyledPilImage
from qrcode.image.styles.moduledrawers.pil import RoundedModuleDrawer
from splent_framework.decorators.decorators import has_role
from splent_framework.services.service_locator import service_proxy
from werkzeug.security import safe_join

from splent_io.splent_feature_auth.decorators import login_required
from splent_io.splent_feature_dataset import credits, dataset_bp, downloads
from splent_io.splent_feature_dataset import fair_metadata, publication
from splent_io.splent_feature_dataset.access import DatasetAccessPolicy
from splent_io.splent_feature_dataset.citation import bibtex, citation
from splent_io.splent_feature_dataset.models import (
    WITHDRAWAL_REASON_LABELS,
    DataSet,
)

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


@dataset_bp.route("/datasets/list", methods=["GET"])
@login_required
def list_dataset():
    """My datasets: the published, and the drafts. The publish dialog of a
    version draft says what it changes in the files of the version it
    comes from (DL-4), and that of a draft whose credit names co-authors
    without their declaration asks for it (D18)."""
    local_datasets = dataset_service.get_unsynchronized_datasets_by_user(
        current_user.id
    )
    return render_template(
        "dataset/list_datasets.html",
        datasets=dataset_service.get_synchronized_datasets_by_user(current_user.id),
        local_datasets=local_datasets,
        version_changes={
            dataset.id: lineage.changes(dataset)
            for dataset in local_datasets
            if dataset.dataset_origin_id is not None
        },
        undeclared={
            dataset.id
            for dataset in local_datasets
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


@dataset_bp.route("/datasets/export-bibtex/<int:dataset_id>", methods=["GET"])
def export_bibtex(dataset_id):
    dataset = access.readable_or_404(dataset_service.get_or_404(dataset_id))

    if not dataset.ds_meta_data.dataset_doi:
        abort(400, description="BibTeX export requires a dataset with DOI.")

    bibtex_content = bibtex(dataset)

    filename = f"{dataset.id}_bibtex.bib"

    return send_file(
        BytesIO(bibtex_content.encode("utf-8")),
        mimetype="application/x-bibtex",
        as_attachment=True,
        download_name=filename,
    )


@dataset_bp.route("/datasets/export-bibtex-content/<int:dataset_id>", methods=["GET"])
def export_bibtex_content(dataset_id):
    """Get BibTeX content as JSON (for displaying in modal)."""
    dataset = access.readable_or_404(dataset_service.get_or_404(dataset_id))

    if not dataset.ds_meta_data.dataset_doi:
        abort(400, description="BibTeX export requires a dataset with DOI.")

    bibtex_content = bibtex(dataset)
    filename = f"{dataset.id}_bibtex.bib"

    return {"content": bibtex_content, "filename": filename}, 200


@dataset_bp.route("/doi/<path:doi>/bibtex", methods=["GET"])
@dataset_bp.route("/doi/<path:doi>/bibtex/", methods=["GET"])
def export_bibtex_by_doi(doi):
    dataset = access.by_doi_or_abort(doi)

    bibtex_content = bibtex(dataset)

    filename = f"{dataset.id}_bibtex.bib"

    return send_file(
        BytesIO(bibtex_content.encode("utf-8")),
        mimetype="application/x-bibtex",
        as_attachment=True,
        download_name=filename,
    )


def _build_dataset_qr_response(
    dataset: DataSet, fmt: str = "png", download: bool = False
):
    if not dataset.is_synchronized():
        abort(404, description="QR available only for synchronized datasets with DOI.")

    fmt = (fmt or "png").lower()
    if fmt not in {"png", "jpg", "jpeg", "svg"}:
        fmt = "png"

    # Its landing: the DOI's, or the one its provider names.
    target_url = (
        url_for(
            "dataset.subdomain_index",
            doi=dataset.ds_meta_data.dataset_doi,
            _external=True,
        )
        if dataset.has_doi()
        else dataset.landing_url()
    )

    if fmt == "svg":
        import qrcode.image.svg as qr_svg

        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_H,
            box_size=12,
            border=4,
            image_factory=qr_svg.SvgPathImage,
        )
        qr.add_data(target_url)
        qr.make(fit=True)
        img = qr.make_image()
        img_io = BytesIO()
        img.save(img_io)
        img_io.seek(0)
        return send_file(
            img_io,
            mimetype="image/svg+xml",
            as_attachment=download,
            download_name=f"dataset_{dataset.id}_qr.svg",
        )

    # Raster (PNG / JPG): high resolution, rounded modules, centered logo.
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=24,
        border=4,
    )
    qr.add_data(target_url)
    qr.make(fit=True)

    img = qr.make_image(
        image_factory=StyledPilImage,
        module_drawer=RoundedModuleDrawer(radius_ratio=0.9),
        fill_color="black",
        back_color="white",
    ).convert("RGBA")

    logo_path = _qr_logo_path()
    if logo_path:
        logo = Image.open(logo_path).convert("RGBA")
        qr_width, qr_height = img.size

        logo_size = max(80, qr_width // 5)
        logo.thumbnail((logo_size, logo_size), Image.Resampling.LANCZOS)

        padding = max(8, logo_size // 12)
        logo_background = Image.new(
            "RGBA",
            (logo.width + (2 * padding), logo.height + (2 * padding)),
            (0, 0, 0, 0),
        )
        bg_draw = ImageDraw.Draw(logo_background)
        bg_radius = max(10, logo_background.width // 5)
        bg_draw.rounded_rectangle(
            [(0, 0), (logo_background.width - 1, logo_background.height - 1)],
            radius=bg_radius,
            fill=(255, 255, 255, 255),
        )

        rounded_logo = Image.new("RGBA", logo.size, (0, 0, 0, 0))
        logo_mask = Image.new("L", logo.size, 0)
        logo_mask_draw = ImageDraw.Draw(logo_mask)
        logo_radius = max(6, logo.width // 5)
        logo_mask_draw.rounded_rectangle(
            [(0, 0), (logo.width - 1, logo.height - 1)],
            radius=logo_radius,
            fill=255,
        )
        rounded_logo.paste(logo, (0, 0), logo_mask)

        bg_position = (
            (qr_width - logo_background.width) // 2,
            (qr_height - logo_background.height) // 2,
        )
        img.paste(logo_background, bg_position, logo_background)

        logo_position = (
            (qr_width - rounded_logo.width) // 2,
            (qr_height - rounded_logo.height) // 2,
        )
        img.paste(rounded_logo, logo_position, rounded_logo)

    img_io = BytesIO()
    if fmt in {"jpg", "jpeg"}:
        flat = Image.new("RGB", img.size, (255, 255, 255))
        flat.paste(img, mask=img.split()[3])  # use alpha channel as mask
        flat.save(img_io, format="JPEG", quality=95, optimize=True)
        mimetype = "image/jpeg"
        ext = "jpg"
    else:
        img.save(img_io, format="PNG", optimize=True)
        mimetype = "image/png"
        ext = "png"
    img_io.seek(0)

    return send_file(
        img_io,
        mimetype=mimetype,
        as_attachment=download,
        download_name=f"dataset_{dataset.id}_qr.{ext}",
    )


def _qr_logo_path():
    """The image DATASET_QR_LOGO names in the product's static folder, or
    None when it names none, a missing file or a path outside that folder."""
    logo = str(current_app.config.get("DATASET_QR_LOGO") or "").strip()
    if not logo:
        return None
    static_folder = current_app.static_folder or os.path.join(
        current_app.root_path, "static"
    )
    path = safe_join(static_folder, logo)
    if path is None or not os.path.isfile(path):
        logger.warning("DATASET_QR_LOGO names no file in the static folder: %s", logo)
        return None
    return path


def _parse_qr_params():
    return (
        request.args.get("format", "png"),
        request.args.get("download") in {"1", "true", "yes"},
    )


@dataset_bp.route("/datasets/<int:dataset_id>/qr", methods=["GET"])
@dataset_bp.route("/datasets/<int:dataset_id>/qr/", methods=["GET"])
def dataset_qr_by_id(dataset_id):
    dataset = access.readable_or_404(dataset_service.get_or_404(dataset_id))
    fmt, download = _parse_qr_params()
    return _build_dataset_qr_response(dataset, fmt=fmt, download=download)


@dataset_bp.route("/doi/<path:doi>/qr", methods=["GET"])
@dataset_bp.route("/doi/<path:doi>/qr/", methods=["GET"])
def dataset_qr_by_doi(doi):
    dataset = access.by_doi_or_abort(doi)
    fmt, download = _parse_qr_params()
    return _build_dataset_qr_response(dataset, fmt=fmt, download=download)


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


def _render_dataset(dataset: DataSet, fair_meta=None):
    """The dataset page. Its file workbench comes from the features that own
    the files (hubfile, uvl…) through the dataset.view.* hooks.

    An administrator gets the withdrawal of a published dataset (DL-2)."""
    can_withdraw = dataset.is_published() and has_role(
        "admin", endpoint="dataset.withdraw_dataset"
    )
    return render_template(
        "dataset/view_dataset.html",
        dataset=dataset,
        hubfiles=dataset.files(),
        fair_meta=fair_meta,
        can_withdraw=can_withdraw,
        withdrawal_reasons=[
            (reason.value, label) for reason, label in WITHDRAWAL_REASON_LABELS.items()
        ],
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
    concept's. The CLI's spl:outdated follows it."""
    versions = [
        version
        for version in lineage.get_lineage_by_concept_doi(concept_doi)
        if version.is_published() and version.ds_meta_data.dataset_doi
    ]
    if not versions:
        abort(404)
    latest = versions[-1]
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
    withdrawn (DL-2), its FAIR metadata for a client that asks for it, and
    its page otherwise. The /doi landing answers with it, and so does
    /records/<public_id>/."""
    # A withdrawn dataset leaves its tombstone at its identifier (DL-2).
    if dataset.is_withdrawn():
        return _tombstone(dataset)
    access.readable_or_404(dataset)

    host_url = request.host_url
    publisher = fair_metadata.site_publisher(host_url)
    link_header = fair_metadata.build_link_header(dataset, host_url)

    # Content negotiation: machine clients get structured metadata directly.
    accept = request.accept_mimetypes
    best = accept.best_match(
        [
            "text/html",
            "text/turtle",
            "application/x-turtle",
            "application/rdf+xml",
            "application/ld+json",
            "application/vnd.datacite.datacite+json",
        ],
        default="text/html",
    )

    if best in ("text/turtle", "application/x-turtle", "application/rdf+xml"):
        payload = fair_metadata.build_turtle(dataset, host_url, publisher)
        resp = make_response(payload, 200)
        resp.headers["Content-Type"] = "text/turtle; charset=utf-8"
        resp.headers["Link"] = link_header
        resp.headers["Vary"] = "Accept"
        return resp
    if best == "application/ld+json":
        payload = json.dumps(
            fair_metadata.build_json_ld(dataset, host_url, publisher),
            indent=2,
            ensure_ascii=False,
        )
        resp = make_response(payload, 200)
        resp.headers["Content-Type"] = "application/ld+json; charset=utf-8"
        resp.headers["Link"] = link_header
        resp.headers["Vary"] = "Accept"
        return resp
    if best == "application/vnd.datacite.datacite+json":
        payload = json.dumps(
            fair_metadata.build_datacite_json(dataset, publisher),
            indent=2,
            ensure_ascii=False,
        )
        resp = make_response(payload, 200)
        resp.headers["Content-Type"] = (
            "application/vnd.datacite.datacite+json; charset=utf-8"
        )
        resp.headers["Link"] = link_header
        resp.headers["Vary"] = "Accept"
        return resp

    # HTML fallback (default for browsers and crawlers)
    user_cookie = ds_view_record_service.create_cookie(dataset=dataset)

    meta = dataset.ds_meta_data
    json_ld_payload = json.dumps(
        fair_metadata.build_json_ld(dataset, host_url, publisher),
        ensure_ascii=False,
        indent=2,
    ).replace("</", "<\\/")
    fair_meta = {
        "dc_tags": fair_metadata.build_dublin_core_tags(dataset, publisher),
        "json_ld_str": json_ld_payload,
        "landing_url": (
            f"{host_url.rstrip('/')}/doi/{meta.dataset_doi}/"
            if meta.dataset_doi
            else fair_metadata.provider_landing(dataset)
            or f"{host_url.rstrip('/')}/doi//"
        ),
        "doi_url": (
            f"https://doi.org/{meta.dataset_doi}" if meta.dataset_doi else None
        ),
        "license_url": fair_metadata.dataset_license().url,
        # The record at its provider (Zenodo's), when it has one.
        "record_url": fair_metadata.record_url(dataset),
    }

    resp = make_response(_render_dataset(dataset, fair_meta=fair_meta))
    resp.set_cookie("view_cookie", user_cookie)
    resp.headers["Link"] = link_header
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
    tombstone = {
        "doi": meta.dataset_doi,
        "doi_url": f"https://doi.org/{meta.dataset_doi}" if meta.dataset_doi else None,
        "title": meta.title,
        "citation": citation(dataset, request.host_url),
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


# ── /profile/summary: the user's profile and their datasets ─────────────────


@dataset_bp.route("/profile/summary")
@login_required
def my_profile():
    page = request.args.get("page", 1, type=int)
    pagination = dataset_service.paginate_user_datasets(current_user.id, page=page)

    return render_template(
        "dataset/profile_summary.html",
        user_profile=getattr(current_user, "profile", None),
        user=current_user,
        datasets=pagination.items,
        pagination=pagination,
        total_datasets=pagination.total,
    )


# The pages that change things live in their own module. API v1 is
# dataset_api's; this feature serves it itself only in a product without
# dataset_api, for one minor (serve_api_v1, routes_api.py).
from splent_io.splent_feature_dataset import routes_edit  # noqa: E402,F401
from splent_io.splent_feature_dataset import serve_api_v1  # noqa: E402

dataset_bp.record(serve_api_v1)
