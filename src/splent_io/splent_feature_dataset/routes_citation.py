"""version 2.12's addresses of the BibTeX and the QR, as this feature served
them up to 0.12.0: deprecated, for a product without citation 0.2.0.

Since 0.13.0 they are splent_feature_citation's, at the same addresses and
with the same methods, its BibTeX escaped and its QR codes cached with their
ETag (CT-1, CT-3). A product whose citation takes them over gets them from
it alone; one without it, or with an older one, gets these, registered on
dataset_bp as an app registers it (__init__.serve_citation_routes), with
their endpoints dataset.<view>. They go in 0.14.0.

| Address | What |
|---|---|
| ``/doi/<doi>/bibtex`` and ``/datasets/export-bibtex/<id>`` | The BibTeX, as ``<id>_bibtex.bib`` |
| ``/datasets/export-bibtex-content/<id>`` | The same as ``{content, filename}`` |
| ``/doi/<doi>/qr`` and ``/datasets/<id>/qr`` | The QR code of the landing, ``?format=png, jpg or svg``, ``?download=1`` |
"""

import logging
import os
from io import BytesIO

import qrcode
from flask import abort, current_app, request, send_file, url_for
from PIL import Image, ImageDraw
from qrcode.image.styledpil import StyledPilImage
from qrcode.image.styles.moduledrawers.pil import RoundedModuleDrawer
from splent_framework.services.service_locator import service_proxy
from werkzeug.security import safe_join

from splent_io.splent_feature_dataset.access import DatasetAccessPolicy
from splent_io.splent_feature_dataset.citation import bibtex
from splent_io.splent_feature_dataset.models import DataSet

logger = logging.getLogger(__name__)

dataset_service = service_proxy("DataSetService")
access = DatasetAccessPolicy()


def export_bibtex(dataset_id):
    dataset = access.readable_or_404(dataset_service.get_or_404(dataset_id))

    if not dataset.ds_meta_data.dataset_doi:
        abort(400, description="BibTeX export requires a dataset with DOI.")

    return send_file(
        BytesIO(bibtex(dataset).encode("utf-8")),
        mimetype="application/x-bibtex",
        as_attachment=True,
        download_name=f"{dataset.id}_bibtex.bib",
    )


def export_bibtex_content(dataset_id):
    """Get BibTeX content as JSON (for displaying in modal)."""
    dataset = access.readable_or_404(dataset_service.get_or_404(dataset_id))

    if not dataset.ds_meta_data.dataset_doi:
        abort(400, description="BibTeX export requires a dataset with DOI.")

    return {"content": bibtex(dataset), "filename": f"{dataset.id}_bibtex.bib"}, 200


def export_bibtex_by_doi(doi):
    dataset = access.by_doi_or_abort(doi)

    return send_file(
        BytesIO(bibtex(dataset).encode("utf-8")),
        mimetype="application/x-bibtex",
        as_attachment=True,
        download_name=f"{dataset.id}_bibtex.bib",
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


def dataset_qr_by_id(dataset_id):
    dataset = access.readable_or_404(dataset_service.get_or_404(dataset_id))
    fmt, download = _parse_qr_params()
    return _build_dataset_qr_response(dataset, fmt=fmt, download=download)


def dataset_qr_by_doi(doi):
    dataset = access.by_doi_or_abort(doi)
    fmt, download = _parse_qr_params()
    return _build_dataset_qr_response(dataset, fmt=fmt, download=download)


#: The rules, as dataset_bp served them up to 0.12.0: their endpoints stay
#: dataset.<view>.
ROUTES = (
    ("/datasets/export-bibtex/<int:dataset_id>", export_bibtex),
    ("/datasets/export-bibtex-content/<int:dataset_id>", export_bibtex_content),
    ("/doi/<path:doi>/bibtex", export_bibtex_by_doi),
    ("/doi/<path:doi>/bibtex/", export_bibtex_by_doi),
    ("/datasets/<int:dataset_id>/qr", dataset_qr_by_id),
    ("/datasets/<int:dataset_id>/qr/", dataset_qr_by_id),
    ("/doi/<path:doi>/qr", dataset_qr_by_doi),
    ("/doi/<path:doi>/qr/", dataset_qr_by_doi),
)


def register(state) -> None:
    """Add ROUTES to dataset_bp as an app registers it (``state`` is Flask's
    BlueprintSetupState): __init__.serve_citation_routes."""
    for rule, view in ROUTES:
        state.add_url_rule(rule, view_func=view, methods=["GET"])
