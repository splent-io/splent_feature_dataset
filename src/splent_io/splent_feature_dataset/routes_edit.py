"""The dataset pages that change things: upload, edit metadata and
authors, the files of a draft (add, replace, remove), a new version, publish
(sync, retry), withdraw, delete and the preview of a description. The
bundles the pages load are the blueprint's assets, as every feature's.

The files go through hubfile (its uploads and its storage), publication
through a provider (zenodo, local_publication: publication.py): features
stacked on top of this one, reached through the service locator
(stacked.py), never imported. The import of a model by URL, flamapyIDE's
way in, is the uvl feature's (/dataset/import).

A new version is a version draft (lineage.py, DL-4): the edit page of a
published dataset opens one, with every file of it, which its owner changes
and then publishes from My datasets, after a summary of what changed and a
confirmation.

A publication waits at most DATASET_PUBLISH_WAIT seconds for its record
(publishing.py); past that the page answers 202, and the list shows the
dataset as publishing until it is. The hub's policy is asked first
(policy.py): one that sends it to review answers 202 too, with status
submitted, and one that holds it 423, or auth's 403 for an address to
confirm.
"""

import logging

from flask_babel import gettext as _
from flask import (
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user
from splent_framework.db import db
from splent_framework.decorators.decorators import role_required
from splent_framework.front import long_request
from splent_framework.services.service_locator import service_proxy

from splent_io.splent_feature_auth.decorators import (
    confirm_email_first,
    login_required,
)
from splent_io.splent_feature_dataset import authors as author_rules
from splent_io.splent_feature_dataset import (
    background,
    credits,
    dataset_bp,
    descriptions,
)
from splent_io.splent_feature_dataset.errors import DatasetStateError
from splent_io.splent_feature_dataset.fair_metadata import dataset_license
from splent_io.splent_feature_dataset.access import DatasetAccessPolicy
from splent_io.splent_feature_dataset.creation import (
    CreateDataset,
    DatasetDraft,
    read_dataset_type,
    upload_parts_of,
)
from splent_io.splent_feature_dataset.decorators import is_dataset_owner
from splent_io.splent_feature_dataset.editing import CONFIRM_NAMED_FIELD
from splent_io.splent_feature_dataset.errors import (
    DatasetMetadataUpdateError,
    DatasetMetadataValidationError,
)
from splent_io.splent_feature_dataset.forms import DataSetForm
from splent_io.splent_feature_dataset.models import PublicationType, WithdrawalReason
from splent_io.splent_feature_dataset.policy import (
    AddressUnconfirmed,
    PublicationHeld,
)
from splent_io.splent_feature_dataset.publication import (
    ProviderError,
    PublicationFailed,
    mints_dois,
)
from splent_io.splent_feature_dataset.publishing import (
    PUBLISHED,
    PUBLISHING,
    SUBMITTED,
    PublicationThrottled,
    PublishDataset,
)
from splent_io.splent_feature_dataset.signals import dataset_updated

logger = logging.getLogger(__name__)

dataset_service = service_proxy("DataSetService")
commands = service_proxy("DatasetCommands")
lineage = service_proxy("LineageService")
access = DatasetAccessPolicy()

# The field the publish step's confirmation sends (DS-4): publishing mints
# an identifier nobody can take back, so the request has to say it means it.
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
@long_request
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
        # Version 2.12's zenodo and zenodo_anonymous are taken as published
        # and anonymous (creation.read_dataset_type).
        dataset_type = request.form.get("dataset_type", "draft")
        try:
            read_dataset_type(dataset_type)
        except DatasetMetadataValidationError:
            return jsonify({"error": f"Invalid dataset_type: {dataset_type}"}), 400
        # An upload of many files is created in the background, and the form
        # follows its progress (background.py, RU-02).
        upload_id = request.form.get("upload_id")
        try:
            parts = upload_parts_of(request.form, request.files)
            draft = DatasetDraft.from_form(request.form, depositor=current_user)
            creation = CreateDataset()
            total = creation.staged_count(current_user, upload_id, parts)
            if total >= background.threshold():
                token = background.start(current_user, draft, upload_id, parts, total)
                return (
                    jsonify(
                        {
                            "message": "The dataset is being created.",
                            "progress_url": url_for(
                                "dataset.creation_progress", token=token
                            ),
                            "total": total,
                        }
                    ),
                    202,
                )
            dataset = creation.from_upload(current_user, draft, upload_id, parts)
        except DatasetMetadataValidationError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception:
            # The exception's own text says how the code failed, not what the
            # depositor can do: it stays in the log.
            logger.exception("[CREATE DATASET] Unexpected error creating a dataset")
            return jsonify({"error": background.UNEXPECTED}), 500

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
    # left behind expires (hubfile's uploads-cleanup). ?upload=<id> is an
    # upload of this account's that the form had already staged files in
    # (form_memory.js, coming back to the form): the zone draws it with them.
    upload_id, preloaded = _earlier_upload(request.args.get("upload"))
    return render_template(
        "dataset/create_and_edit_dataset.html",
        form=form,
        preloaded_temp_files=preloaded,
        upload_id=upload_id,
        declaration_text=credits.DECLARATION_TEXT,
        license=dataset_license(),
    )


def _earlier_upload(upload_id):
    """(upload_id, its staged files) of an upload of the signed-in account
    that has not expired, else (None, []): what the upload zone draws again
    for a form coming back to it."""
    if not upload_id:
        return None, []
    from splent_io.splent_feature_dataset.creation import _upload_service

    try:
        uploads = _upload_service()
    except Exception:
        # A hub without the feature that stages files.
        return None, []
    try:
        upload = uploads.owned(current_user, upload_id)
    except uploads.UploadError:
        return None, []
    return upload.id, [
        {
            "name": file.relative_path,
            "part": file.part,
            "size": file.size,
            "label": "Uploaded earlier",
        }
        for file in upload.files
    ]


def _form_authors(dataset) -> list[dict]:
    """The authors the edit form starts with, in their order: those of an
    anonymous dataset are its private authorship, which only its owner sees,
    here, and the form sends back (DS-3). ``myself`` marks the owner's own
    credit, which the form keeps theirs."""
    meta = dataset.ds_meta_data
    if meta.dataset_anonymous:
        entries = [dict(entry) for entry in meta.private_authors or []]
    else:
        entries = [author.entry() for author in meta.authors]
    unknown = author_rules.unknown_orcids(entries)
    return [
        {
            "name": entry.get("name") or "",
            "given_name": entry.get("given_name") or "",
            "family_name": entry.get("family_name") or "",
            "affiliation": entry.get("affiliation") or "",
            "orcid": entry.get("orcid") or "",
            "myself": entry.get("user_id") == dataset.user_id,
            "orcid_unknown": (entry.get("orcid") or "") in unknown,
        }
        for entry in entries
    ]


@dataset_bp.route("/datasets/creating/<token>", methods=["GET"])
@login_required
def creation_progress(token):
    """How far a dataset created in the background is (background.py): its
    state, files done of the total, and where to go when it is done. Only
    for the account that started it."""
    found = background.progress_of(token, current_user)
    if found is None:
        abort(404)
    if found["state"] == background.DONE:
        found["list_url"] = url_for("dataset.list_dataset")
    return jsonify(found)


@dataset_bp.route("/dataset/edit/<int:dataset_id>", methods=["GET", "POST"])
@login_required
@long_request
def edit_metadata(dataset_id):
    dataset = access.writable_or_abort(dataset_service.get_or_404(dataset_id))
    form = DataSetForm()

    if request.method == "POST":
        is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
        try:
            update_result = commands.update_metadata(
                dataset, request.form, user=current_user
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
            flash(_("Dataset updated successfully!"), "success")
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

    is_version_draft = dataset.dataset_origin_id is not None and not (
        dataset.is_synchronized()
    )
    return render_template(
        "dataset/create_and_edit_dataset.html",
        dataset=dataset,
        is_edit=True,
        form=form,
        PublicationType=PublicationType,
        preloaded_temp_files=[],
        form_authors=_form_authors(dataset),
        declaration_text=credits.DECLARATION_TEXT,
        license=dataset_license(),
        version_changes=lineage.changes(dataset) if is_version_draft else None,
        open_version=(
            lineage.open_draft_of(dataset) if dataset.is_published() else None
        ),
    )


def _must_confirm_the_address_first():
    """None when the signed-in account may publish; otherwise auth's answer
    that sends it to confirm its address first, as JSON, since the pages
    that publish ask with fetch.

    An account carried over by a migration signs in with an address nobody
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
        flash(_("Confirm that the dataset is to name its authors."), "danger")
    else:
        try:
            commands.name_authors(dataset)
        except DatasetMetadataValidationError as exc:
            flash(str(exc), "danger")
        else:
            _announce_update(dataset)
            flash(_("The dataset names its authors now."), "success")
    return redirect(url_for("dataset.edit_metadata", dataset_id=dataset_id))


@dataset_bp.route(
    "/dataset/<int:dataset_id>/hubfile/<int:hubfile_id>/replace", methods=["POST"]
)
@login_required
def replace_hubfile(dataset_id, hubfile_id):
    dataset = access.writable_or_abort(dataset_service.get_or_404(dataset_id))
    try:
        commands.replace_file(dataset, hubfile_id, request.files.get("file"))
    except (DatasetMetadataValidationError, DatasetMetadataUpdateError) as exc:
        return jsonify({"message": str(exc)}), 400
    return jsonify({"message": "File replaced successfully"}), 200


@dataset_bp.route(
    "/dataset/<int:dataset_id>/hubfile/<int:hubfile_id>/remove", methods=["POST"]
)
@login_required
def remove_hubfile(dataset_id, hubfile_id):
    """Take a file out of a draft or a version draft (DL-4), which keeps one
    at least."""
    dataset = access.writable_or_abort(dataset_service.get_or_404(dataset_id))
    try:
        commands.remove_file(dataset, hubfile_id)
    except (DatasetMetadataValidationError, DatasetMetadataUpdateError) as exc:
        return jsonify({"message": str(exc)}), 400
    return jsonify({"message": "File removed"}), 200


@dataset_bp.route("/dataset/<int:dataset_id>/new-version", methods=["POST"])
@login_required
@long_request
def new_dataset_version(dataset_id):
    """Open the version draft of a published dataset (DL-4): a draft with
    its metadata, its authors and every one of its files, which its owner
    changes and then publishes from My datasets. The one its owner opened
    already, if there is one. Nothing is published here."""
    dataset = access.writable_or_abort(dataset_service.get_or_404(dataset_id))
    # A version is made to be published, which an account carried over from
    # a migration does once its address is confirmed.
    refusal = _must_confirm_the_address_first()
    if refusal is not None:
        return refusal
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    try:
        version = lineage.open_version(dataset, current_user)
    except (DatasetMetadataValidationError, DatasetMetadataUpdateError) as exc:
        if is_ajax:
            return jsonify({"message": str(exc)}), 400
        flash(str(exc), "danger")
        return redirect(url_for("dataset.edit_metadata", dataset_id=dataset_id))
    edit_url = url_for("dataset.edit_metadata", dataset_id=version.id)
    message = (
        f"Version {version.dataset_version} is a draft with the files of "
        f"version {dataset.dataset_version}: change it, and publish it from My "
        "datasets."
    )
    if is_ajax:
        return jsonify(
            {
                "message": message,
                "dataset_id": version.id,
                "version": version.dataset_version,
                "edit_url": edit_url,
            }
        ), 200
    flash(message, "success")
    return redirect(edit_url)


@dataset_bp.route("/datasets/description/preview", methods=["POST"])
@login_required
def preview_description():
    """A description's Markdown as the dataset page will draw it, for the
    preview of the upload and edit forms (D21): rendered and cleaned by the
    one sanitiser (descriptions.py), as {"html"}. Nothing is stored."""
    text = descriptions.normalized(request.form.get("description"))
    try:
        descriptions.check_length(text)
    except DatasetMetadataValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"html": str(descriptions.render(text))})


@dataset_bp.route("/datasets/retry-sync/<int:dataset_id>", methods=["POST"])
@login_required
@is_dataset_owner
@long_request
def retry_sync_dataset(dataset_id):
    """Send the metadata changes a published dataset's provider did not
    take to it again: only a provider that syncs metadata leaves any
    (DepositionProvider.syncs_metadata)."""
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
        commands.sync_metadata(dataset)
        commands.mark_metadata_synced(dataset)
        _announce_update(dataset)  # explore re-indexes it
    except ProviderError as exc:
        logger.warning("[RETRY SYNC] Dataset %s: %s", dataset_id, exc)
        return jsonify({"error": exc.user_message}), exc.http_status
    except Exception as exc:
        logger.exception(f"[RETRY SYNC ERROR] {exc}")
        return jsonify({"error": f"{label} sync failed: {exc}"}), 500

    return jsonify({"message": f"Metadata successfully synced to {label}"}), 200


@dataset_bp.route(
    "/datasets/<int:dataset_id>/publish", methods=["POST"], endpoint="publish_dataset"
)
@dataset_bp.route("/datasets/sync/<int:dataset_id>", methods=["POST"])
@login_required
@is_dataset_owner
@long_request
def sync_dataset(dataset_id):
    """Publish a draft, which mints an identifier nobody can take back (a
    DOI at Zenodo).

    The publish step of DS-4, and the only way the web publishes. POST only,
    so it carries the form's CSRF token (as a GET, a link or an image on any
    page published the visitor's draft), and with the confirmation the
    dialog sends, so nothing publishes by posting here unasked. The record
    names the authors, or nobody, as the draft does. An account carried
    over by a migration confirms its address first. ``provider`` chooses
    one when the product has several.

    At /datasets/<id>/publish (publish_dataset), which My datasets posts to,
    and at version 2.12's /datasets/sync/<id>.
    """
    dataset = dataset_service.get_or_404(dataset_id)
    refusal = _must_confirm_the_address_first()
    if refusal is not None:
        return refusal

    if dataset.is_synchronized():
        return jsonify({"error": "Dataset already synchronized"}), 400

    payload = request.get_json(silent=True) or request.form
    if not _confirmed(payload.get(CONFIRM_PUBLISH_FIELD)):
        identifier = "a DOI" if mints_dois() else "an identifier"
        return (
            jsonify(
                {
                    "error": (
                        f"Publishing mints {identifier} that cannot be taken "
                        "back: confirm that you want to publish this dataset."
                    )
                }
            ),
            400,
        )

    # A credit that names co-authors and has no declaration (a draft
    # carried over from version 2.12) takes it here, in the dialog (D18).
    if credits.needs_declaration(dataset) and not credits.is_declared(dataset):
        if not credits.declared(payload.get(credits.DECLARATION_FIELD)):
            return (
                jsonify(
                    {
                        "error": (
                            "Confirm that you may credit your co-authors: "
                            f"{credits.DECLARATION_TEXT}"
                        ),
                        "code": "authors_undeclared",
                    }
                ),
                400,
            )
        credits.declare(dataset.ds_meta_data, current_user)
        db.session.commit()

    try:
        outcome = PublishDataset().request(dataset, payload.get("provider") or None)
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
                "message": "Dataset published",
                "doi": published.ds_meta_data.dataset_doi,
                "pid": published.get_pid(),
                "landing_url": published.landing_url(),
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
        commands.cancel_submission(dataset)
    except DatasetMetadataValidationError as exc:
        flash(str(exc), "danger")
    else:
        flash(
            _("The dataset is a draft again: change it, and send it again."), "success"
        )
    return redirect(url_for("dataset.list_dataset"))


@dataset_bp.route("/datasets/<int:dataset_id>/hidden", methods=["POST"])
@login_required
def set_hidden(dataset_id):
    """Take a published dataset out of the listings, or bring it back: its
    owner's. ``hidden`` is 1 to hide it. Its DOI goes on leading to it."""
    dataset = access.writable_or_abort(dataset_service.get_or_404(dataset_id))
    hidden = request.form.get("hidden") == "1"
    try:
        commands.set_hidden(dataset, hidden)
    except DatasetStateError as exc:
        flash(str(exc), "danger")
    else:
        flash(
            _("It is out of the listings now. Its DOI still leads to it.")
            if hidden
            else _("It is back in the listings."),
            "success",
        )
    return redirect(url_for("dataset.list_dataset"))


@dataset_bp.route("/datasets/<int:dataset_id>/withdraw", methods=["POST"])
@role_required("admin")
def withdraw_dataset(dataset_id):
    """Withdraw a published dataset: the administrators' action (DL-2).

    Its identifier answers with a tombstone from then on, 410, or 451 when
    the reason is a legal one; the form on the dataset page sends the
    reason, shown on the tombstone as written, and its kind.
    """
    dataset = dataset_service.get_or_404(dataset_id)
    try:
        code = WithdrawalReason(request.form.get("code") or WithdrawalReason.OTHER)
    except ValueError:
        abort(400, description="Unknown withdrawal reason.")
    try:
        commands.withdraw(
            dataset, request.form.get("reason", ""), code=code, actor=current_user
        )
    except DatasetMetadataValidationError as exc:
        flash(str(exc), "danger")
        if dataset.is_synchronized():
            return redirect(dataset.landing_path())
        return redirect(url_for("dataset.list_dataset"))
    identifier = "DOI" if dataset.has_doi() else "identifier"
    flash(
        f"The dataset was withdrawn: its {identifier} shows its tombstone now.",
        "success",
    )
    return redirect(dataset.landing_path())


@dataset_bp.route("/dataset/delete/<int:dataset_id>", methods=["POST"])
@login_required
def delete_dataset(dataset_id):
    """Delete a draft that belongs to the current user, a version draft
    among them.

    A published dataset is never deleted: its DOI resolves to this hub for
    good, and the deletion left a DOI pointing at nothing (DL-2). An
    administrator withdraws it instead (withdraw_dataset), and its DOI
    answers with a tombstone.
    """
    dataset = access.readable_or_404(dataset_service.get_or_404(dataset_id))

    if dataset.user_id != current_user.id:
        abort(403)

    if not dataset.is_deletable():
        identifier = "DOI" if dataset.has_doi() else "identifier"
        flash(
            f"This dataset cannot be deleted, as it is published and its "
            f"{identifier} has to keep leading to it. An administrator can "
            "withdraw it.",
            "danger",
        )
        return redirect(url_for("dataset.list_dataset"))

    try:
        commands.delete(dataset)
        flash(_("Dataset deleted successfully."), "success")
        return redirect(url_for("dataset.list_dataset"))
    except Exception as exc:
        current_app.logger.exception(f"Error deleting dataset {dataset_id}: {exc}")
        flash(f"Error deleting dataset: {str(exc)}", "danger")
        return redirect(url_for("dataset.list_dataset"))
