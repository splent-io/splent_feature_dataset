"""The dataset pages that change things: upload, edit metadata, replace a
draft's file, publish a new version, publish (sync, retry), delete, and the
TinyMCE runtime the forms load.

The files go through hubfile (its uploads and its storage), publication
through a provider (zenodo, local_publication: publication.py): features
stacked on top of this one, reached through the service locator (see
services._optional), never imported. The import of a model by URL,
flamapyIDE's way in, is the uvl feature's (/dataset/import).

A publication waits at most DATASET_PUBLISH_WAIT seconds for its record
(publishing.py); past that the page answers 202, and the list shows the
dataset as publishing until it is. The hub's policy is asked first
(policy.py): one that sends it to review answers 202 too, with status
submitted, and one that holds it 423, or auth's 403 for an address to
confirm.
"""

import logging
import os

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
from splent_framework.decorators.decorators import role_required
from splent_framework.services.service_locator import service_proxy

from splent_io.splent_feature_auth.decorators import (
    confirm_email_first,
    login_required,
)
from splent_io.splent_feature_dataset import dataset_bp
from splent_io.splent_feature_dataset.access import DatasetAccessPolicy
from splent_io.splent_feature_dataset.creation import CreateDataset, DatasetDraft
from splent_io.splent_feature_dataset.decorators import is_dataset_owner
from splent_io.splent_feature_dataset.forms import DataSetForm
from splent_io.splent_feature_dataset.models import PublicationType, WithdrawalReason
from splent_io.splent_feature_dataset.policy import AddressUnconfirmed, PublicationHeld
from splent_io.splent_feature_dataset.publication import (
    ProviderError,
    PublicationFailed,
)
from splent_io.splent_feature_dataset.publishing import (
    PUBLISHED,
    PUBLISHING,
    SUBMITTED,
    PublicationThrottled,
)
from splent_io.splent_feature_dataset.services import (
    CONFIRM_NAMED_FIELD,
    DatasetMetadataUpdateError,
    DatasetMetadataValidationError,
)
from splent_io.splent_feature_dataset.signals import dataset_updated

logger = logging.getLogger(__name__)

dataset_service = service_proxy("DataSetService")
access = DatasetAccessPolicy()

# The field the publish step's confirmation sends (DS-4): publishing mints a
# DOI nobody can take back, so the request has to say it means it.
CONFIRM_PUBLISH_FIELD = "confirm"


def _announce_update(dataset):
    dataset_updated.send(current_app._get_current_object(), dataset=dataset)


def _refused(exc):
    """The JSON answer of a publication that did not happen (PB-4): the
    status its error says, and the message a person reads. One the hub's
    policy holds is a 423 (policy.PublicationHeld), but for an address to
    confirm, which auth answers with where to confirm it, as the page
    expects."""
    if isinstance(exc, AddressUnconfirmed):
        return confirm_email_first(json=True)
    if isinstance(exc, PublicationHeld):
        body = {"error": exc.message, "message": exc.message, "code": exc.code}
        return jsonify(body), 423
    if isinstance(exc, PublicationThrottled):
        return jsonify({"error": str(exc), "message": str(exc)}), 429
    if isinstance(exc, (ProviderError, PublicationFailed)):
        return (
            jsonify({"error": exc.user_message, "message": exc.user_message}),
            exc.http_status,
        )
    return jsonify({"error": str(exc), "message": str(exc)}), 400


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


@dataset_bp.route("/dataset/edit/<int:dataset_id>", methods=["GET", "POST"])
@login_required
def edit_metadata(dataset_id):
    dataset = access.writable_or_abort(dataset_service.get_or_404(dataset_id))
    form = DataSetForm()

    if request.method == "POST":
        is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
        try:
            update_result = dataset_service.update_metadata_from_request(
                dataset, request.form
            )
            _announce_update(dataset)  # explore re-indexes it
            if update_result.get("sync_deferred"):
                warning_message = (
                    "Dataset metadata updated locally. "
                    f"{dataset.provider_label()} is currently unavailable, so "
                    "synchronization is still pending."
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
        except ProviderError as exc:
            if is_ajax:
                return jsonify({"message": exc.user_message}), exc.http_status
            flash(exc.user_message, "danger")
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
    return jsonify({"message": "File replaced successfully"}), 200


@dataset_bp.route("/dataset/<int:dataset_id>/new-version", methods=["POST"])
@login_required
def new_dataset_version(dataset_id):
    dataset = access.writable_or_abort(dataset_service.get_or_404(dataset_id))
    refusal = _must_confirm_the_address_first()
    if refusal is not None:
        return refusal
    try:
        # Indexing: explore listens to dataset-published, sent on publication.
        new_dataset = dataset_service.create_new_version(
            dataset, request.files.get("file"), current_user
        )
    except (
        ProviderError,
        PublicationFailed,
        PublicationThrottled,
        PublicationHeld,
    ) as exc:
        return _refused(exc)
    except (DatasetMetadataValidationError, DatasetMetadataUpdateError) as exc:
        return jsonify({"message": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001 - surface the versioning failures to the client
        logger.exception("[NEW VERSION] Unexpected error for dataset %s", dataset_id)
        return jsonify(
            {"message": f"Unexpected error creating the new version: {exc}"}
        ), 500
    answer = {
        "dataset_id": new_dataset.id,
        "doi": new_dataset.ds_meta_data.dataset_doi,
        "pid": new_dataset.get_pid(),
        "version": new_dataset.dataset_version,
    }
    if new_dataset.status == SUBMITTED:
        answer["status"] = SUBMITTED
        answer["message"] = (
            "The new version was sent for review: it is published once a "
            "curator approves it."
        )
        return jsonify(answer), 202
    if not new_dataset.is_published():
        answer["message"] = (
            "The new version is being published: it shows as published once it is."
        )
        return jsonify(answer), 202
    answer["message"] = f"New version published to {new_dataset.provider_label()}."
    return jsonify(answer), 200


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

    if not dataset.is_synchronized():
        return jsonify({"error": "Dataset is not published yet"}), 400

    if dataset.status == "withdrawn":
        return jsonify({"error": "Dataset is withdrawn"}), 400

    if dataset.ds_meta_data.metadata_synced:
        return jsonify({"error": "Dataset metadata is already in sync"}), 400

    label = dataset.provider_label()
    try:
        dataset_service.sync_metadata(dataset)
        dataset_service.mark_metadata_synced(dataset)
        _announce_update(dataset)  # explore re-indexes it
    except ProviderError as exc:
        logger.warning("[RETRY SYNC] Dataset %s: %s", dataset_id, exc)
        return jsonify({"error": exc.user_message}), exc.http_status
    except Exception as exc:
        logger.exception(f"[RETRY SYNC ERROR] {exc}")
        return jsonify({"error": f"{label} sync failed: {exc}"}), 500

    return jsonify({"message": f"Metadata successfully synced to {label}"}), 200


@dataset_bp.route("/datasets/sync/<int:dataset_id>", methods=["POST"])
@login_required
@is_dataset_owner
def sync_dataset(dataset_id):
    """Publish a draft, which mints an identifier nobody can take back (a
    DOI at Zenodo).

    The publish step of DS-4, and the only way the web publishes. POST only,
    so it carries the form's CSRF token (as a GET, a link or an image on any
    page published the visitor's draft), and with the confirmation the
    dialog sends, so nothing publishes by posting here unasked. The record
    names the authors, or nobody, as the draft does. An account carried
    over from uvlhub.io confirms its address first. ``provider`` chooses
    one when the product has several.
    """
    dataset = dataset_service.get_or_404(dataset_id)
    refusal = _must_confirm_the_address_first()
    if refusal is not None:
        return refusal

    if dataset.is_synchronized():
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
        outcome = dataset_service.request_publication(
            dataset, provider=payload.get("provider") or None
        )
    except (ProviderError, PublicationThrottled, PublicationHeld) as exc:
        return _refused(exc)
    except DatasetMetadataValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        logger.exception(f"[SYNC ERROR] {exc}")
        return jsonify({"error": "The publication could not be completed."}), 500
    # Indexing: explore listens to dataset-published, sent on publication.
    if outcome.state == PUBLISHED:
        published = outcome.dataset
        return jsonify(
            {
                "message": "Dataset synchronized",
                "doi": published.ds_meta_data.dataset_doi,
                "pid": published.get_pid(),
                "landing_url": published.get_uvlhub_doi(),
            }
        ), 200
    if outcome.state == PUBLISHING:
        return jsonify(
            {
                "message": (
                    "The publication is under way: the dataset shows as "
                    "published once it is."
                ),
                "status": "publishing",
            }
        ), 202
    if outcome.state == SUBMITTED:
        # The hub's policy sends it to review (PB-8): nothing is minted
        # until a curator approves it.
        return jsonify(
            {
                "message": (
                    "The dataset was sent for review: it is published once a "
                    "curator approves it."
                ),
                "status": SUBMITTED,
            }
        ), 202
    return _refused(PublicationFailed(outcome.error))


@dataset_bp.route("/datasets/<int:dataset_id>/cancel-submission", methods=["POST"])
@login_required
@is_dataset_owner
def cancel_submission(dataset_id):
    """Take a dataset back from review, to change it (PB-8): a draft again,
    sent again with the publish step. Only while nobody has decided on it."""
    dataset = dataset_service.get_or_404(dataset_id)
    try:
        dataset_service.cancel_submission(dataset)
    except DatasetMetadataValidationError as exc:
        flash(str(exc), "danger")
    else:
        flash("The dataset is a draft again: change it, and send it again.", "success")
    return redirect(url_for("dataset.list_dataset"))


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
