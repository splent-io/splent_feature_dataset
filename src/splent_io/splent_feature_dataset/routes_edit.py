"""The dataset pages that change things: upload (and import from a URL),
edit metadata, replace a draft's UVL, publish a new version, publish to
Zenodo (sync, retry), delete, and the TinyMCE runtime the forms load.

The files go through hubfile (its uploads and its storage), publication
through zenodo: features stacked on top of this one, reached through the
service locator (see services._optional), never imported.
"""

import ipaddress
import logging
import os
import socket
import time
import uuid
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from flask import (
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask_login import current_user
from splent_framework.blueprints.base_blueprint import is_build_only
from splent_framework.db import db
from splent_framework.decorators.decorators import role_required
from splent_framework.services.service_locator import service_proxy
from werkzeug.utils import secure_filename

from splent_io.splent_feature_auth.decorators import (
    confirm_email_first,
    login_required,
)
from splent_io.splent_feature_dataset import dataset_bp
from splent_io.splent_feature_dataset.access import DatasetAccessPolicy
from splent_io.splent_feature_dataset.config import (
    DEFAULT_IMPORT_MAX_BYTES,
    import_hosts,
)
from splent_io.splent_feature_dataset.creation import CreateDataset, DatasetDraft
from splent_io.splent_feature_dataset.decorators import is_dataset_owner
from splent_io.splent_feature_dataset.forms import DataSetForm
from splent_io.splent_feature_dataset.models import PublicationType, WithdrawalReason
from splent_io.splent_feature_dataset.services import (
    CONFIRM_NAMED_FIELD,
    DatasetMetadataUpdateError,
    DatasetMetadataValidationError,
    _optional,
    _required,
)
from splent_io.splent_feature_dataset.uvl import is_uvl
from splent_io.splent_feature_dataset.signals import dataset_published, dataset_updated

logger = logging.getLogger(__name__)

dataset_service = service_proxy("DataSetService")
access = DatasetAccessPolicy()

# The field the publish step's confirmation sends (DS-4): publishing mints a
# DOI nobody can take back, so the request has to say it means it.
CONFIRM_PUBLISH_FIELD = "confirm"


def _announce_update(dataset):
    dataset_updated.send(current_app._get_current_object(), dataset=dataset)


def _announce_published(dataset):
    dataset_published.send(current_app._get_current_object(), dataset=dataset)


# ── Importing a model by URL (the flamapy IDE's way in) ─────────────────────
#
# The server fetched whatever URL the query named, any host, any address,
# redirects followed and no size limit, so a signed-in visitor (or a page
# that sent one there) could make the hub read its own network (UV-1). The
# fetch now goes only to DATASET_IMPORT_ALLOWED_HOSTS, never to a private,
# loopback or link-local address, follows no redirect and stops at
# DATASET_IMPORT_MAX_BYTES. Moving the import to a POST with CSRF, behind the
# framework's safe fetch, is the rewrite of F5 (uvl feature, FW-2).

IMPORT_TIMEOUT_SECONDS = 15


class _NoRedirect(urllib_request.HTTPRedirectHandler):
    """Refuse every redirect: its target would skip the checks below."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise DatasetMetadataValidationError(
            "The import URL redirects elsewhere, and redirects are not followed."
        )


def _check_import_url(parsed_url) -> None:
    """Refuse a URL the import may not fetch: another scheme, a host off the
    allowlist, or a host that resolves to an address that is not public."""
    if parsed_url.scheme not in {"http", "https"}:
        raise DatasetMetadataValidationError("Import URL must use HTTP or HTTPS.")
    host = (parsed_url.hostname or "").lower().rstrip(".")
    allowed = import_hosts(current_app.config.get("DATASET_IMPORT_ALLOWED_HOSTS"))
    if not host or host not in allowed:
        raise DatasetMetadataValidationError(
            f"Models can only be imported from {', '.join(allowed) or 'no host'}."
        )
    port = parsed_url.port or (443 if parsed_url.scheme == "https" else 80)
    try:
        addresses = {
            info[4][0]
            for info in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
        }
    except (socket.gaierror, UnicodeError) as exc:
        raise DatasetMetadataValidationError(
            "Unable to reach the remote UVL URL."
        ) from exc
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
        if not ip.is_global or ip.is_multicast:
            raise DatasetMetadataValidationError(
                "The import URL leads to an address that is not public."
            )


def _fetch_remote_uvl(url: str, max_bytes: int) -> bytes:
    """The body at ``url``, at most ``max_bytes`` of it, within the timeout."""
    remote_request = urllib_request.Request(
        url, headers={"User-Agent": "splent_feature_dataset UVL import"}
    )
    opener = urllib_request.build_opener(_NoRedirect)
    deadline = time.monotonic() + IMPORT_TIMEOUT_SECONDS
    chunks, size = [], 0
    with opener.open(remote_request, timeout=IMPORT_TIMEOUT_SECONDS) as response:
        while True:
            if time.monotonic() > deadline:
                raise DatasetMetadataValidationError(
                    "The remote UVL file took too long to arrive."
                )
            chunk = response.read(64 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > max_bytes:
                raise DatasetMetadataValidationError(
                    f"The imported UVL file is larger than {max_bytes} bytes."
                )
            chunks.append(chunk)
    return b"".join(chunks)


def _import_remote_uvl(import_url: str, user) -> tuple[str, dict]:
    """Fetch the model at ``import_url`` and stage it in an upload of its
    own (hubfile's uploads), checked as every file that comes in is.
    Answers the upload and the file as the upload zone shows it."""
    normalized_url = (import_url or "").strip()
    if not normalized_url:
        raise DatasetMetadataValidationError("Missing import URL.")

    parsed_url = urllib_parse.urlparse(normalized_url)
    if parsed_url.scheme not in {"http", "https"}:
        raise DatasetMetadataValidationError("Import URL must use HTTP or HTTPS.")

    original_name = (
        os.path.basename(urllib_parse.unquote(parsed_url.path)) or "imported_model.uvl"
    )
    safe_name = secure_filename(original_name) or "imported_model.uvl"
    if not is_uvl(safe_name):
        raise DatasetMetadataValidationError(
            "The imported resource must be a .uvl file."
        )

    _check_import_url(parsed_url)
    max_bytes = int(
        current_app.config.get("DATASET_IMPORT_MAX_BYTES") or DEFAULT_IMPORT_MAX_BYTES
    )
    try:
        raw_content = _fetch_remote_uvl(normalized_url, max_bytes)
    except urllib_error.HTTPError as exc:
        raise DatasetMetadataValidationError(
            f"Unable to import the remote UVL file (HTTP {exc.code})."
        ) from exc
    except (urllib_error.URLError, OSError) as exc:
        raise DatasetMetadataValidationError(
            "Unable to reach the remote UVL URL."
        ) from exc

    if not raw_content:
        raise DatasetMetadataValidationError("The imported UVL file is empty.")

    try:
        decoded_content = raw_content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DatasetMetadataValidationError(
            "The imported UVL file must be UTF-8 encoded."
        ) from exc

    uploads = _required("UploadSessionService")
    part = uuid.uuid4().hex
    try:
        upload = uploads.open(user)
        staged = uploads.stage_bytes(
            upload, part, safe_name, decoded_content.encode("utf-8")
        )
        db.session.commit()
    except uploads.UploadError as exc:
        db.session.rollback()
        raise DatasetMetadataValidationError(str(exc)) from exc

    return upload.id, {
        "name": safe_name,
        "part": part,
        "size": sum(file.size for file in staged),
        "sourceUrl": normalized_url,
    }


@dataset_bp.route("/datasets/upload", methods=["GET", "POST"])
@login_required
def create_dataset():
    form = DataSetForm()

    if request.method == "POST":
        # The upload always creates a draft, whatever the type asks (DS-4):
        # publishing mints a DOI nobody can take back, so it is a step of
        # its own, with its confirmation (sync_dataset). Before publication
        # the type only says whether the draft names its authors.
        #
        # The draft, its authors and the files of the upload the form names
        # are made in one transaction, or none of them is (creation.py).
        dataset_type = request.form.get("dataset_type", "draft")
        if dataset_type not in {"draft", "zenodo", "zenodo_anonymous"}:
            return jsonify({"error": f"Invalid dataset_type: {dataset_type}"}), 400
        try:
            draft = DatasetDraft.from_form(request.form)
            dataset = CreateDataset().from_upload(
                current_user,
                draft,
                request.form.get("upload_id"),
                request.form.getlist("upload_parts[]"),
            )
        except DatasetMetadataValidationError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            logger.exception("[CREATE DATASET] Unexpected error creating a dataset")
            return jsonify({"error": f"Error creating dataset: {str(exc)}"}), 400

        return (
            jsonify(
                {
                    "message": (
                        "Dataset created as a draft. Publish it from My "
                        "datasets when it is ready."
                    ),
                    "dataset_id": dataset.id,
                }
            ),
            200,
        )

    # Nothing is emptied here: the zone draws an upload of its own, and one
    # left behind expires (hubfile's uploads-cleanup).
    return render_template(
        "dataset/create_and_edit_dataset.html", form=form, preloaded_temp_files=[]
    )


@dataset_bp.route("/dataset/import", methods=["GET"])
@dataset_bp.route("/dataset/import/", methods=["GET"])
@login_required
def import_dataset():
    form = DataSetForm()
    import_url = (request.args.get("import") or "").strip()
    preloaded_temp_files = []
    upload_id = None
    import_error = None
    status_code = 200

    if import_url:
        try:
            upload_id, imported = _import_remote_uvl(import_url, current_user)
            preloaded_temp_files.append(imported)
        except DatasetMetadataValidationError as exc:
            logger.warning(
                "[DATASET IMPORT] Validation error importing %s: %s", import_url, exc
            )
            import_error = str(exc)
            status_code = 400
        except Exception as exc:
            logger.exception(
                "[DATASET IMPORT] Unexpected error importing %s", import_url
            )
            import_error = f"Unexpected error importing dataset: {exc}"
            status_code = 400

    return (
        render_template(
            "dataset/create_and_edit_dataset.html",
            form=form,
            preloaded_temp_files=preloaded_temp_files,
            upload_id=upload_id,
            import_error=import_error,
        ),
        status_code,
    )


@dataset_bp.route("/dataset/edit/<int:dataset_id>", methods=["GET", "POST"])
@login_required
def edit_metadata(dataset_id):
    dataset = access.writable_or_abort(dataset_service.get_or_404(dataset_id))
    form = DataSetForm()

    if request.method == "POST":
        is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
        try:
            update_result = dataset_service.update_metadata_from_request(
                dataset,
                request.form,
                zenodo_service=_optional("ZenodoService"),
            )
            _announce_update(dataset)  # explore re-indexes it
            if update_result.get("sync_deferred"):
                warning_message = (
                    "Dataset metadata updated locally. Zenodo is currently unavailable, "
                    "so synchronization is still pending."
                )
                flash(warning_message, "warning")
                if is_ajax:
                    return (
                        jsonify(
                            {
                                "message": warning_message,
                                "metadata_synced": False,
                                "sync_deferred": True,
                            }
                        ),
                        200,
                    )
            if is_ajax:
                return (
                    jsonify(
                        {
                            "message": "Dataset updated successfully",
                            "metadata_synced": update_result.get(
                                "metadata_synced", True
                            ),
                            "sync_deferred": False,
                        }
                    ),
                    200,
                )
            flash("Dataset updated successfully!", "success")
        except DatasetMetadataValidationError as exc:
            if is_ajax:
                return jsonify({"message": str(exc)}), 400
            flash(str(exc), "danger")
            return redirect(url_for("dataset.edit_metadata", dataset_id=dataset_id))
        except DatasetMetadataUpdateError as exc:
            if is_ajax:
                return jsonify({"message": f"Error updating metadata: {exc}"}), 400
            flash(f"Error updating metadata: {exc}", "danger")
        except Exception as exc:
            logger.exception(
                "[EDIT DATASET] Unexpected error updating dataset %s", dataset_id
            )
            if is_ajax:
                return jsonify(
                    {"message": f"Unexpected error updating metadata: {exc}"}
                ), 400
            flash(f"Unexpected error updating metadata: {exc}", "danger")

        return redirect(url_for("dataset.list_dataset"))

    return render_template(
        "dataset/create_and_edit_dataset.html",
        dataset=dataset,
        is_edit=True,
        form=form,
        PublicationType=PublicationType,
        preloaded_temp_files=[],
    )


def _must_confirm_the_address_first():
    """None when the signed-in account may publish; otherwise auth's answer
    that sends it to confirm its address first, as JSON, since the pages
    that publish ask with fetch.

    An account carried over from uvlhub.io signs in with an address nobody
    confirmed, and what it publishes would go out under whoever typed that
    address (auth 1.23, User.may_act_sensitively). A token's routes are not
    asked: the API checks the token, not the address (CO-1).
    """
    if current_user.may_act_sensitively():
        return None
    return confirm_email_first(json=True)


def _confirmed(value) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


@dataset_bp.route("/dataset/<int:dataset_id>/name-authors", methods=["POST"])
@login_required
def name_authors(dataset_id):
    """Make an anonymous draft name its authors (DS-3).

    A step of its own, behind a dialog that shows who will be named and
    sends its confirmation: from then on the page, the FAIR metadata, the
    API and the record it is published with name them.
    """
    dataset = access.writable_or_abort(dataset_service.get_or_404(dataset_id))
    if not _confirmed(request.form.get(CONFIRM_NAMED_FIELD)):
        flash("Confirm that the dataset is to name its authors.", "danger")
    else:
        try:
            dataset_service.name_authors(dataset)
        except DatasetMetadataValidationError as exc:
            flash(str(exc), "danger")
        else:
            _announce_update(dataset)
            flash("The dataset names its authors now.", "success")
    return redirect(url_for("dataset.edit_metadata", dataset_id=dataset_id))


@dataset_bp.route(
    "/dataset/<int:dataset_id>/hubfile/<int:hubfile_id>/replace", methods=["POST"]
)
@login_required
def replace_hubfile(dataset_id, hubfile_id):
    dataset = access.writable_or_abort(dataset_service.get_or_404(dataset_id))
    try:
        dataset_service.replace_hubfile(dataset, hubfile_id, request.files.get("file"))
    except (DatasetMetadataValidationError, DatasetMetadataUpdateError) as exc:
        return jsonify({"message": str(exc)}), 400
    return jsonify({"message": "UVL replaced successfully"}), 200


@dataset_bp.route("/dataset/<int:dataset_id>/new-version", methods=["POST"])
@login_required
def new_dataset_version(dataset_id):
    dataset = access.writable_or_abort(dataset_service.get_or_404(dataset_id))
    refusal = _must_confirm_the_address_first()
    if refusal is not None:
        return refusal
    try:
        new_dataset = dataset_service.create_new_version(
            dataset,
            request.files.get("file"),
            current_user,
            zenodo_service=_required("ZenodoService"),
        )
        _announce_published(new_dataset)  # explore indexes it and its files
    except (DatasetMetadataValidationError, DatasetMetadataUpdateError) as exc:
        return jsonify({"message": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001 - surface Zenodo/versioning failures to the client
        logger.exception("[NEW VERSION] Unexpected error for dataset %s", dataset_id)
        return jsonify(
            {"message": f"Unexpected error creating the new version: {exc}"}
        ), 400
    return (
        jsonify(
            {
                "message": "New version published to Zenodo.",
                "dataset_id": new_dataset.id,
                "doi": new_dataset.ds_meta_data.dataset_doi,
                "version": new_dataset.dataset_version,
            }
        ),
        200,
    )


_DATASET_ASSETS_DIR = os.path.join(os.path.dirname(__file__), "assets")

_ASSET_MIMETYPES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
}


@dataset_bp.route("/dataset/dist/<path:filename>", methods=["GET"])
def dist_asset(filename):
    """Serve the dataset's bundle and the TinyMCE runtime the editor loads.

    The description editor loads its runtime (models/, themes/, skins/,
    icons/, plugins/) from base_url '/dataset/dist', and that runtime is the
    vendored package rather than a copy in dist/. This route answers the
    prefix ahead of the blueprint's asset route: dist/ first, then
    vendor/npm/tinymce, binary-safe and with a path converter.

    dist/ is the one of the copy the app imported, or, when that copy has no
    build, the one of the working copy at the workspace root, as the
    blueprint's asset route borrows any missing asset in development. A
    pinned feature is a clone of its tag, and git leaves the bundle out
    (.gitignore), so without this the upload form of a product that pins
    dataset gets a 404 for dataset.bundle.js while hubfile's bundle, served
    by the asset route, loads. Source maps and build files answer 404, as
    they do there.
    """
    if is_build_only(filename):
        abort(404)
    dist = os.path.join(_DATASET_ASSETS_DIR, "dist")
    if not os.path.isfile(os.path.join(dist, filename)):
        borrowed, folder = dataset_bp._resolve_asset_path("dist", filename)
        # TinyMCE's runtime is served from the vendored package, not copied.
        dist = (
            folder
            if borrowed
            else os.path.join(_DATASET_ASSETS_DIR, "vendor", "npm", "tinymce")
        )
    response = send_from_directory(dist, filename)
    mimetype = _ASSET_MIMETYPES.get(os.path.splitext(filename)[1])
    if mimetype:
        response.headers["Content-Type"] = mimetype
    return response


@dataset_bp.route("/datasets/retry-sync/<int:dataset_id>", methods=["POST"])
@login_required
@is_dataset_owner
def retry_sync_dataset(dataset_id):
    dataset = dataset_service.get_or_404(dataset_id)
    refusal = _must_confirm_the_address_first()
    if refusal is not None:
        return refusal

    if not dataset.ds_meta_data.dataset_doi:
        return jsonify({"error": "Dataset is not synchronized with Zenodo yet"}), 400

    if dataset.status == "withdrawn":
        return jsonify({"error": "Dataset is withdrawn"}), 400

    if dataset.ds_meta_data.metadata_synced:
        return jsonify({"error": "Dataset metadata is already in sync"}), 400

    try:
        dataset_service._sync_metadata_in_zenodo_if_needed(
            dataset, _required("ZenodoService")
        )
        dataset_service.mark_metadata_synced(dataset)
        _announce_update(dataset)  # explore re-indexes it
    except Exception as exc:
        logger.exception(f"[RETRY SYNC ERROR] {exc}")
        return jsonify({"error": f"Zenodo sync failed: {exc}"}), 500

    return jsonify({"message": "Metadata successfully synced to Zenodo"}), 200


@dataset_bp.route("/datasets/sync/<int:dataset_id>", methods=["POST"])
@login_required
@is_dataset_owner
def sync_dataset(dataset_id):
    """Publish a draft to Zenodo, which mints a DOI nobody can take back.

    The publish step of DS-4, and the only way the web publishes. POST only,
    so it carries the form's CSRF token (as a GET, a link or an image on any
    page published the visitor's draft), and with the confirmation the
    dialog sends, so nothing publishes by posting here unasked. The record
    names the authors, or nobody, as the draft does. An account carried
    over from uvlhub.io confirms its address first.
    """
    dataset = dataset_service.get_or_404(dataset_id)
    refusal = _must_confirm_the_address_first()
    if refusal is not None:
        return refusal

    if dataset.ds_meta_data.dataset_doi:
        return jsonify({"error": "Dataset already synchronized"}), 400

    payload = request.get_json(silent=True) or request.form
    if not _confirmed(payload.get(CONFIRM_PUBLISH_FIELD)):
        return (
            jsonify(
                {
                    "error": (
                        "Publishing mints a DOI that cannot be taken back: "
                        "confirm that you want to publish this dataset."
                    )
                }
            ),
            400,
        )

    try:
        doi = dataset_service.upload_to_zenodo(
            dataset, dataset.ds_meta_data, current_user=current_user
        )
    except DatasetMetadataValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        logger.exception(f"[SYNC ERROR] {exc}")
        return jsonify({"error": f"Zenodo upload failed: {exc}"}), 400
    # Indexing: explore listens to dataset-published, sent on publication.
    return jsonify({"message": "Dataset synchronized", "doi": doi}), 200


@dataset_bp.route("/datasets/<int:dataset_id>/withdraw", methods=["POST"])
@role_required("admin")
def withdraw_dataset(dataset_id):
    """Withdraw a published dataset: the administrators' action (DL-2).

    Its DOI answers with a tombstone from then on, 410, or 451 when the
    reason is a legal one; the form on the dataset page sends the reason,
    shown on the tombstone as written, and its kind.
    """
    dataset = dataset_service.get_or_404(dataset_id)
    try:
        code = WithdrawalReason(request.form.get("code") or WithdrawalReason.OTHER)
    except ValueError:
        abort(400, description="Unknown withdrawal reason.")
    try:
        dataset_service.withdraw(
            dataset, request.form.get("reason", ""), code=code, actor=current_user
        )
    except DatasetMetadataValidationError as exc:
        flash(str(exc), "danger")
        if dataset.is_synchronized():
            return redirect(
                url_for("dataset.subdomain_index", doi=dataset.ds_meta_data.dataset_doi)
            )
        return redirect(url_for("dataset.list_dataset"))
    flash("The dataset was withdrawn: its DOI shows its tombstone now.", "success")
    return redirect(
        url_for("dataset.subdomain_index", doi=dataset.ds_meta_data.dataset_doi)
    )


@dataset_bp.route("/dataset/delete/<int:dataset_id>", methods=["POST"])
@login_required
def delete_dataset(dataset_id):
    """Delete a draft that belongs to the current user.

    A published dataset is never deleted: its DOI resolves to this hub for
    good, and the deletion left a DOI pointing at nothing (DL-2). Withdrawing
    one, with a tombstone at its DOI, comes with the dataset lifecycle (F5).
    """
    dataset = access.readable_or_404(dataset_service.get_or_404(dataset_id))

    if dataset.user_id != current_user.id:
        abort(403)

    if not dataset.is_deletable():
        flash(
            "This dataset cannot be deleted: it is published, and its DOI "
            "has to keep leading to it. An administrator can withdraw it.",
            "danger",
        )
        return redirect(url_for("dataset.list_dataset"))

    try:
        dataset_service.delete_dataset(dataset)
        flash("Dataset deleted successfully.", "success")
        return redirect(url_for("dataset.list_dataset"))
    except Exception as exc:
        current_app.logger.exception(f"Error deleting dataset {dataset_id}: {exc}")
        flash(f"Error deleting dataset: {str(exc)}", "danger")
        return redirect(url_for("dataset.list_dataset"))
