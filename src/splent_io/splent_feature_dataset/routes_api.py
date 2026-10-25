"""The REST API (v1) for datasets and their files, as this feature served
it up to 0.10.0. DEPRECATED since 0.11.0, gone in 0.12.0.

API v1 is splent_feature_dataset_api's since dataset 0.11.0 (H7): the same
addresses, methods and answers, with finer scopes (datasets:read,
datasets:publish...), public reads of what is published and tokens limited
to some datasets. These routes answer only in a product that has apikeys
and not dataset_api (serves_api_v1 in __init__.py), so a product that pins
this feature alone keeps its API for one minor. They are added to
dataset_bp as each app registers it (register, at the bottom), never in a
product with dataset_api, which would serve every rule twice.

apikeys is imported by name, here only: a product without it has no API v1,
and this feature does not need apikeys to start.

Authenticated with an apikeys token carrying the read_dataset or
write_dataset scope, which this feature registers (see __init__.py). The
token travels in Authorization: Bearer, or raw in any header the product
names in APIKEYS_HEADER_ALIASES (X-API-Key, say); apikeys reads both. The
upload also accepts a session, the way flamapyIDE posts a model.
Outside CSRF (see _exempt_api_from_csrf in __init__.py for the session).

The two calls that mint a record, publish and new-version, keep v1's
contract with the clients that call them (the marketplace's uvlhub.py
first, D5 (a)): they answer 200 only with the identifier minted, after
waiting for the publication at most DATASET_PUBLISH_WAIT seconds, and 202
only to a request that says ``Prefer: respond-async``. What they answer
when the wait runs out is a 503, never a 4xx: a client reads a 4xx as
"nothing was minted, send it again". The upload and both of them take an
optional Idempotency-Key (idempotency.py).

Both ask the hub's policy first (policy.py, PB-8). What it holds is a 423,
with a ``code`` that says why and a ``message`` for a person, and nothing
was minted: ``publication_paused`` while publication is paused
(DATASET_PUBLISH_PAUSED, the cutover), with Retry-After, and nothing
changed; ``email_unconfirmed`` for an owner whose address the policy wants
confirmed; ``publication_under_review`` for a dataset sent to review, which
is published once a curator approves it, and whose status_url says when;
``publication_review_unavailable`` for a hub that reviews and has nobody
to. A hub whose policy is open answers as it always did (CO-1).
"""

import importlib
import logging
import os
import shutil
import tempfile

from flask import current_app, g, jsonify, request, url_for
from flask_login import current_user
from splent_framework.db import db
from splent_framework.services.service_locator import service_proxy
from werkzeug.utils import secure_filename

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_dataset import api_export, creation, credits
from splent_io.splent_feature_dataset import sign_in_links
from splent_io.splent_feature_dataset.access import DatasetAccessPolicy
from splent_io.splent_feature_dataset.authors import authors_from_request
from splent_io.splent_feature_dataset.errors import (
    DatasetMetadataUpdateError,
    DatasetMetadataValidationError,
    DatasetOwnershipError,
)
from splent_io.splent_feature_dataset.fair_metadata import site_publisher
from splent_io.splent_feature_dataset.idempotency import answer_once
from splent_io.splent_feature_dataset.models import DataSet, DatasetStatus
from splent_io.splent_feature_dataset.policy import PublicationHeld, UnderReview
from splent_io.splent_feature_dataset.publication import (
    ProviderError,
    PublicationFailed,
)
from splent_io.splent_feature_dataset.publishing import (
    PUBLISHED,
    PUBLISHING,
    SUBMITTED,
    PublicationThrottled,
    PublishDataset,
)
from splent_io.splent_feature_dataset.stacked import optional, required
from splent_io.splent_feature_dataset.uvl import is_uvl

logger = logging.getLogger(__name__)

# apikeys' token checks. This module is imported only when the product has
# apikeys (serves_api_v1), so the failure below never happens there.
try:
    _tokens = importlib.import_module("splent_io.splent_feature_apikeys.decorators")
except ImportError:  # pragma: no cover - see above
    _tokens = None
bearer_token = getattr(_tokens, "bearer_token", None)
require_token = getattr(_tokens, "require_token", None)
resolve_token = getattr(_tokens, "resolve_token", None)

dataset_service = service_proxy("DataSetService")
commands = service_proxy("DatasetCommands")
lineage_service = service_proxy("LineageService")
transfer_service = service_proxy("TransferService")


def _readable(dataset) -> bool:
    """Whether the token's owner may read ``dataset`` (DatasetAccessPolicy):
    a public one, or one of their own. The read endpoints answer 404
    otherwise, as for a dataset that does not exist, so a draft's id gives
    nothing away (DS-2)."""
    return DatasetAccessPolicy().can_read(dataset, g.get("api_user"))


def _readable_lineage(dataset) -> list[DataSet]:
    """The versions of ``dataset``'s lineage the token's owner may read."""
    return [
        version
        for version in lineage_service.get_lineage(dataset)
        if _readable(version)
    ]


def _sign_in_required_payload() -> tuple[dict, int]:
    """What the upload answers a caller with neither a session nor a token:
    the pages where they can sign in, and sign up when the product has
    them."""
    payload = {
        "authenticated": False,
        "message": f"You need to sign in before uploading to {site_publisher().name}.",
        **sign_in_links(),
    }
    return payload, 401


# REST API

# Hard cap for UVL payloads on the API-key write endpoints: the synchronous
# flamapy check parses slowly and with heavy memory amplification, so oversized
# models are rejected before reaching the parser.
UVL_MAX_BYTES = 1 * 1024 * 1024


def _check_uvl_content(uvl_content: str, filename: str | None) -> str | None:
    """Run the synchronous flamapy syntax check on raw UVL content.

    Returns None when the model parses, or a human-readable error message
    otherwise. The content is staged in a temp file because check_uvl works
    on file paths.
    """
    safe_name = (
        secure_filename(os.path.basename(filename or "model.uvl")) or "model.uvl"
    )
    if not is_uvl(safe_name):
        safe_name = f"{safe_name}.uvl"

    check_dir = tempfile.mkdtemp(prefix="uvl_check_")
    try:
        check_path = os.path.join(check_dir, safe_name)
        with open(check_path, "w", encoding="utf-8", newline="\n") as check_file:
            check_file.write(uvl_content or "")
        # The UVL layer validates (uvl's FlamapyService); a product without it
        # accepts the model unchecked.
        flamapy_service = optional("FlamapyService")
        if flamapy_service is None:
            return None
        result, status_code = flamapy_service.check_uvl(check_path)
        if status_code == 200:
            return None
        errors = result.get("errors") or [result.get("error") or "Invalid UVL model."]
        return " ".join(errors)
    finally:
        shutil.rmtree(check_dir, ignore_errors=True)


# ── Publishing: how long a call waits, and what it answers ──────────────────

#: Seconds a client that gets the 202 of a publication under way, or the 503
#: of one that is still running, is told to wait before it asks again.
POLL_AFTER = 5
PENDING_RETRY_AFTER = 30


def _preferences() -> dict:
    """The preferences of the request's Prefer header (RFC 7240), by name:
    ``respond-async`` and ``wait=<seconds>`` are the ones read here."""
    preferences = {}
    for header in request.headers.getlist("Prefer"):
        for token in header.split(","):
            name, _, value = token.split(";")[0].strip().partition("=")
            if name:
                preferences[name.strip().lower()] = value.strip().strip('"')
    return preferences


def _asynchronous() -> bool:
    return "respond-async" in _preferences()


def _wait() -> float:
    """How long the call waits for the publication: DATASET_PUBLISH_WAIT,
    or less when the request's Prefer: wait says so."""
    limit = float(current_app.config.get("DATASET_PUBLISH_WAIT") or 0)
    try:
        asked = float(_preferences().get("wait", ""))
    except ValueError:
        return limit
    return max(min(asked, limit), 0.0)


def _requested_provider() -> str | None:
    """The provider the request asks for (``provider``, a field added in
    dataset 0.7.0), or None for the dataset's own or the default."""
    payload = request.get_json(silent=True) if request.is_json else None
    value = (payload or {}).get("provider") or request.form.get("provider")
    return str(value).strip() if value else None


def _status_url(dataset_id: int) -> str:
    return url_for("dataset.api_dataset_detail", dataset_id=dataset_id, _external=True)


def _answer(body: dict, status: int, retry_after=None, **headers):
    response = jsonify(body)
    response.status_code = status
    if retry_after:
        response.headers["Retry-After"] = str(int(retry_after))
    for name, value in headers.items():
        response.headers[name.replace("_", "-")] = value
    return response


def _publication_refused(exc):
    """What a publication that did not happen answers (PB-4): the status
    its error says (422 for what the provider refused, 502 for a hub whose
    provider is not set up, 503 for one that cannot be reached, 429 for an
    account with too many publications under way, 400 for a dataset that
    cannot be published), with the message a person reads. ``minted`` is
    false when nothing was minted and null when the provider may have
    minted and could not say: a client must not send that one again, the
    hub finds out (reconciliation)."""
    if isinstance(exc, PublicationHeld):
        return _publication_held(exc)
    if isinstance(exc, PublicationThrottled):
        return _answer(
            {"error": str(exc), "code": "publication_throttled"},
            429,
            retry_after=exc.retry_after,
        )
    if isinstance(exc, (ProviderError, PublicationFailed)):
        body = {"error": exc.user_message, "code": exc.code}
        if isinstance(exc, PublicationFailed):
            body["minted"] = exc.error.get("minted", False)
        return _answer(body, exc.http_status, retry_after=exc.retry_after)
    return _answer({"error": str(exc)}, 400)


def _publication_held(exc: PublicationHeld, dataset: DataSet | None = None):
    """What a publication the hub's policy holds answers: 423, nothing
    minted (policy.py). ``error`` is the code, as frozen_urls fixes it for
    the pause (``publication_paused``), and ``message`` says it for a
    person. A dataset sent to review names where to follow it."""
    body = {"error": exc.code, "code": exc.code, "message": exc.message}
    if dataset is not None:
        body.update(
            {
                "dataset_id": dataset.id,
                "status": dataset.status,
                "status_url": _status_url(dataset.id),
            }
        )
    return _answer(body, 423, retry_after=exc.retry_after)


def _publication_under_way(dataset: DataSet, asynchronous: bool, before: bool):
    """A publication that has not ended. 202 to a request that asked not to
    wait. 409 when it was under way before this request came, which then
    claimed nothing. Otherwise the wait ran out: 503, since the record may
    be minted any moment, and a 4xx would read as "send it again"."""
    body = {
        "dataset_id": dataset.id,
        "status": DatasetStatus.PUBLISHING.value,
        "status_url": _status_url(dataset.id),
    }
    if before:
        return _answer(
            {
                "error": "This dataset is being published already.",
                "code": "publication_in_progress",
                **body,
            },
            409,
            retry_after=POLL_AFTER,
        )
    if asynchronous:
        return _answer(
            {"message": "The publication is under way.", **body},
            202,
            retry_after=POLL_AFTER,
            Location=body["status_url"],
            Preference_Applied="respond-async",
        )
    return _answer(
        {
            "error": (
                "The publication is still under way, and its identifier is not "
                "known yet. Do not publish it again: its status_url says when it "
                "is published."
            ),
            "code": "publication_pending",
            **body,
        },
        503,
        retry_after=PENDING_RETRY_AFTER,
    )


def api_upload_dataset():
    """
    Create a draft dataset from a UVL model
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    consumes:
      - multipart/form-data
      - application/json
    parameters:
      - name: title
        in: formData
        type: string
        required: false
        description: Draft dataset title. If omitted, the filename stem is used.
      - name: description
        in: formData
        type: string
        required: false
        description: Optional draft description, HTML as uvlhub 2.12 takes it, kept as inherited HTML.
      - name: description_markdown
        in: formData
        type: string
        required: false
        description: Optional draft description in Markdown, which wins over description.
      - name: filename
        in: formData
        type: string
        required: false
        description: Original UVL filename.
      - name: uvl_file
        in: formData
        type: file
        required: false
        description: UVL file to import.
      - name: uvl_content
        in: formData
        type: string
        required: false
        description: Raw UVL content when no file is provided.
      - name: authors
        in: formData
        type: string
        required: false
        description: >
          Optional JSON array of authors to credit, in their order, each with
          name (or given_name and family_name, credited as "Family, Given"),
          affiliation and orcid; a plain string entry is read as a name. In a
          JSON body it is a real array. When omitted, the dataset is credited
          to the account owning the request, exactly as before. These authors
          are the creators sent to Zenodo on publication. An orcid is checked
          offline (its shape and its check digit); one linked to an account on
          this hub makes the credit that account's, which is told when the
          dataset is published. Sending authors is the depositor's
          declaration that the co-authors know their name, affiliation and
          ORCID are published with the dataset, permanently; anyone credited
          can ask from the dataset page to be taken off or corrected. The
          publishing account is recorded and published in the Zenodo
          record's notes.
      - name: Idempotency-Key
        in: header
        type: string
        required: false
        description: >
          Up to 255 characters, unique per upload. The same key and the same
          upload get the first answer back for a day, with
          Idempotent-Replayed: true, instead of a second draft.
    responses:
      201:
        description: Draft dataset created successfully
      400:
        description: >
          Invalid import payload, invalid author data, or UVL that does not
          parse
      401:
        description: Authentication required
      403:
        description: API key invalid or missing the write_dataset scope
      409:
        description: A request with the same Idempotency-Key is still being processed
      413:
        description: UVL payload exceeds the 1 MB limit
      422:
        description: The Idempotency-Key was sent with another request
    """

    # Two auth mechanisms: the flamapyIDE session (cookie) and an API key with
    # the write_dataset scope. Only the API-key path runs the synchronous
    # flamapy check, so the IDE flow keeps its current behaviour. A key counts
    # in whatever header apikeys reads one from (Bearer or the product's
    # aliases); the session wins when both arrive.
    authenticated_user = current_user if current_user.is_authenticated else None
    api_key_user = None
    if not authenticated_user and bearer_token():
        _, api_key_error = resolve_token("write_dataset")
        if api_key_error:
            return api_key_error
        api_key_user = g.api_user
        authenticated_user = api_key_user
    if not authenticated_user:
        payload, status_code = _sign_in_required_payload()
        return jsonify(payload), status_code

    return answer_once(
        authenticated_user,
        lambda resumed: _upload(authenticated_user, api_key_user),
    )


def _upload(authenticated_user, api_key_user):
    """The upload once its caller is known (api_upload_dataset): a UVL model
    on a hub with the UVL layer, and on one without it any file the hub
    takes (_upload_file)."""
    payload = request.get_json(silent=True) if request.is_json else {}
    uploaded_file = request.files.get("uvl_file") or request.files.get("file")
    if optional("FlamapyService") is None:
        return _upload_file(authenticated_user, api_key_user, payload, uploaded_file)

    title = (payload or {}).get("title") or request.form.get("title")
    description = (
        (payload or {}).get("description") or request.form.get("description") or ""
    )
    description_markdown = (payload or {}).get(
        "description_markdown"
    ) or request.form.get("description_markdown")
    filename = (payload or {}).get("filename") or request.form.get("filename")
    uvl_content = (payload or {}).get("uvl_content") or request.form.get("uvl_content")

    if uploaded_file:
        filename = uploaded_file.filename or filename
        try:
            uvl_content = uploaded_file.read().decode("utf-8")
        except UnicodeDecodeError:
            return jsonify({"error": "UVL file must be UTF-8 encoded."}), 400

    if not title:
        inferred_filename = filename or "model.uvl"
        title = (
            os.path.splitext(os.path.basename(inferred_filename))[0]
            .replace("_", " ")
            .strip()
            or "Imported model"
        )

    if api_key_user is not None and (uvl_content or "").strip():
        if len(uvl_content.encode("utf-8")) > UVL_MAX_BYTES:
            return jsonify({"error": "UVL file too large (max 1 MB)."}), 413
        uvl_error = _check_uvl_content(uvl_content, filename)
        if uvl_error:
            return jsonify({"error": uvl_error}), 400

    # Optional credit: the marketplace publishes with its own key while the
    # dataset is attributed to the real developer. Validated before anything
    # is written, same discipline as the UVL payload.
    try:
        authors = authors_from_request(payload, request.form)
    except DatasetMetadataValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        dataset = creation.import_draft(
            authenticated_user,
            title,
            uvl_content,
            filename=filename,
            description=description,
            description_markdown=description_markdown,
            authors=authors,
            api_publisher=api_key_user,
        )
        created_fms = list(getattr(dataset, "feature_models", None) or [])
    except DatasetMetadataValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        logger.exception("[API UPLOAD] Unexpected error importing UVL from flamapyIDE")
        return jsonify({"error": f"Unexpected error creating dataset: {exc}"}), 400

    return (
        jsonify(
            {
                "message": "Dataset draft created successfully.",
                "dataset_id": dataset.id,
                "feature_models_created": len(created_fms),
                "files_created": len(dataset.files()),
                "authors": [
                    author.to_dict() for author in dataset.ds_meta_data.authors
                ],
                "edit_url": url_for(
                    "dataset.edit_metadata", dataset_id=dataset.id, _external=True
                ),
                "view_url": url_for(
                    "dataset.get_unsynchronized_dataset",
                    dataset_id=dataset.id,
                    _external=True,
                ),
                "list_url": url_for("dataset.list_dataset", _external=True),
            }
        ),
        201,
    )


def _upload_file(authenticated_user, api_key_user, payload, uploaded_file):
    """The upload on a hub without the UVL layer, as dataset_api's: one file
    of any kind, its bytes as they came, which hubfile's ingest takes or
    refuses (creation.file_draft); or the text of one, content, named by
    filename."""
    payload = payload or {}
    title = payload.get("title") or request.form.get("title")
    description = payload.get("description") or request.form.get("description") or ""
    description_markdown = payload.get("description_markdown") or request.form.get(
        "description_markdown"
    )
    filename = payload.get("filename") or request.form.get("filename")
    text = payload.get("content") or request.form.get("content")
    if payload.get("uvl_content") or request.form.get("uvl_content"):
        return jsonify(
            {
                "error": "This hub takes no UVL model: send the file as file, "
                "or its text as content with its filename."
            }
        ), 400
    if uploaded_file:
        filename = uploaded_file.filename or filename
        content = uploaded_file.read()
    elif text and filename:
        content = text.encode("utf-8")
    else:
        return jsonify(
            {
                "error": "Send the file as file, or its text as content with its filename."
            }
        ), 400
    if not title:
        stem = os.path.splitext(os.path.basename(filename))[0]
        title = stem.replace("_", " ").strip() or "Imported file"
    try:
        authors = authors_from_request(payload, request.form)
        dataset = creation.file_draft(
            authenticated_user,
            title,
            filename,
            content,
            description=description,
            description_markdown=description_markdown,
            authors=authors,
            api_publisher=api_key_user,
        )
    except creation.FileRefused as exc:
        return jsonify({"error": str(exc)}), exc.status
    except DatasetMetadataValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        logger.exception("[API UPLOAD] Unexpected error storing a file")
        return jsonify({"error": f"Unexpected error creating dataset: {exc}"}), 400
    return jsonify(
        {
            "message": "Dataset draft created successfully.",
            "dataset_id": dataset.id,
            "feature_models_created": 0,
            "files_created": len(dataset.files()),
            "authors": [author.to_dict() for author in dataset.ds_meta_data.authors],
            "edit_url": url_for(
                "dataset.edit_metadata", dataset_id=dataset.id, _external=True
            ),
            "view_url": url_for(
                "dataset.get_unsynchronized_dataset",
                dataset_id=dataset.id,
                _external=True,
            ),
            "list_url": url_for("dataset.list_dataset", _external=True),
        }
    ), 201


@require_token("write_dataset")
def api_publish_dataset(dataset_id):
    """
    Publish a draft dataset
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    description: >
      Mints the dataset's identifier at its provider (a DOI at Zenodo), which
      cannot be taken back. The call waits for it at most the hub's
      DATASET_PUBLISH_WAIT seconds, and answers 200 only with the
      identifier minted. Past the wait it answers 503 publication_pending:
      the publication goes on, and status_url says when it ends. Do not
      send it again then; with the same Idempotency-Key, sending it again
      answers how it ended. A request with Prefer: respond-async is answered
      202 at once instead.
    parameters:
      - name: dataset_id
        in: path
        type: integer
        required: true
        description: ID of the draft dataset to publish
      - name: Prefer
        in: header
        type: string
        required: false
        description: >
          respond-async to be answered 202 at once and follow status_url;
          wait=<seconds> to wait less than the hub does.
      - name: Idempotency-Key
        in: header
        type: string
        required: false
        description: >
          Up to 255 characters, unique per publication. The same key and the
          same call get the first answer back for a day, with
          Idempotent-Replayed: true.
      - name: provider
        in: formData
        type: string
        required: false
        description: >
          The provider to publish through (zenodo, local_publication) when
          the hub has several. The hub's default otherwise.
      - name: authors_declared
        in: formData
        type: boolean
        required: false
        description: >
          The depositor's declaration that the co-authors know their name,
          affiliation and ORCID are published, permanently, for a draft that
          credits co-authors and was made without it (one carried over from
          uvlhub 2.12). A draft uploaded with its authors has it already.
    responses:
      200:
        description: Dataset published, with the identifier it was minted under
        content:
          application/json:
            schema:
              type: object
              properties:
                doi:
                  type: string
                  nullable: true
                  description: The DOI, null for an identifier of the hub's own
                concept_doi:
                  type: string
                  nullable: true
                  description: Permanent DOI of the lineage, always resolving to the newest version
                deposition_id:
                  type: integer
                files:
                  type: array
                  items:
                    type: object
                    properties:
                      name:
                        type: string
                      raw_url:
                        type: string
                pid:
                  type: string
                pid_scheme:
                  type: string
                provider:
                  type: string
                landing_url:
                  type: string
              example:
                doi: "10.5072/zenodo.123"
                concept_doi: "10.5072/zenodo.122"
                deposition_id: 123
                files:
                  - name: "model.uvl"
                    raw_url: "https://hub.example.org/doi/10.5072/zenodo.123/files/raw/model.uvl/"
                pid: "10.5072/zenodo.123"
                pid_scheme: "doi"
                provider: "zenodo"
                landing_url: "https://hub.example.org/doi/10.5072/zenodo.123/"
      202:
        description: >
          Only with Prefer: respond-async. The publication is under way;
          Location and status_url say where to follow it.
      400:
        description: >
          Dataset already published, or it cannot be published: no files, no
          author while it is not anonymous, no provider
      403:
        description: API key invalid, missing write_dataset scope, or not the dataset owner
      404:
        description: Dataset not found
      409:
        description: >
          The dataset is being published already, or a request with the same
          Idempotency-Key is still being processed. Nothing new was started;
          try again after Retry-After.
      422:
        description: >
          The provider refused the dataset's metadata (nothing was minted), or
          the Idempotency-Key was sent with another request.
      423:
        description: >
          The hub's policy holds the publication, and nothing was minted.
          code says why: publication_paused while publication is paused
          (with Retry-After; nothing changed, send it again later),
          email_unconfirmed for an owner whose address is to be confirmed,
          publication_under_review for a dataset sent to review, published
          once a curator approves it (status_url says when), and
          publication_review_unavailable for a hub with nobody to review.
      429:
        description: >
          Too many publications of this account under way at once
          (DATASET_PUBLISH_MAX_IN_FLIGHT). Nothing was started; Retry-After
          says when to try again.
      502:
        description: Publishing is not set up correctly on this hub (its provider's credentials)
      503:
        description: >
          The provider could not be reached, or the publication is still under
          way (publication_pending). minted is false when nothing was minted
          and null when it may have been: then do not send it again, the hub
          finds out and status_url tells.
    """
    dataset = dataset_service.get_by_id(dataset_id)
    if not dataset:
        return jsonify({"error": "Dataset not found"}), 404
    if dataset.user_id != g.api_user.id:
        return jsonify({"error": "Forbidden: you do not own this dataset"}), 403
    return answer_once(g.api_user, lambda resumed: _publish(dataset, resumed))


def _keep_the_declaration(dataset: DataSet) -> None:
    """The depositor's declaration that the co-authors know (credits.py),
    when the call sends it (``authors_declared``) for a dataset whose
    credit needs one and has none: a draft carried over from uvlhub 2.12.
    A draft the upload made with its authors has it already."""
    payload = request.get_json(silent=True) if request.is_json else None
    value = (payload or {}).get(credits.DECLARATION_FIELD) or request.form.get(
        credits.DECLARATION_FIELD
    )
    if (
        credits.declared(value)
        and credits.needs_declaration(dataset)
        and not credits.is_declared(dataset)
    ):
        credits.declare(dataset.ds_meta_data, g.api_user)
        db.session.commit()


def _publish(dataset: DataSet, resumed: bool):
    """The publication of ``dataset`` (api_publish_dataset). ``resumed``: a
    call with the same Idempotency-Key ran before and did not settle, so a
    dataset published since is that call's answer."""
    if dataset.is_synchronized():
        if resumed and dataset.is_published():
            return _answer(
                api_export.published_payload(
                    dataset, "Dataset published successfully."
                ),
                200,
            )
        return jsonify({"error": "Dataset already synchronized"}), 400
    before = dataset.get_status() is DatasetStatus.PUBLISHING
    asynchronous = _asynchronous()
    _keep_the_declaration(dataset)
    try:
        # A pause answers 423 and sends nothing to review: a client cannot
        # follow a review it did not ask for.
        outcome = PublishDataset().request(
            dataset,
            provider=_requested_provider(),
            wait=_wait(),
            asynchronous=asynchronous,
            submit_when_paused=False,
        )
    except PublicationHeld as exc:
        return _publication_held(exc, dataset)
    except (ProviderError, PublicationThrottled) as exc:
        return _publication_refused(exc)
    except DatasetMetadataValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001 - a 5xx: the client must not read it as nothing done
        logger.exception("[API PUBLISH ERROR] %s", exc)
        return jsonify({"error": "The publication could not be completed."}), 500

    # Indexing: explore listens to dataset-published, sent on publication.
    if outcome.state == PUBLISHED:
        return _answer(
            api_export.published_payload(
                outcome.dataset, "Dataset published successfully."
            ),
            200,
        )
    if outcome.state == PUBLISHING:
        return _publication_under_way(outcome.dataset, asynchronous, before)
    if outcome.state == SUBMITTED:
        return _publication_held(UnderReview(), outcome.dataset)
    return _publication_refused(PublicationFailed(outcome.error))


@require_token("write_dataset")
def api_new_dataset_version(dataset_id):
    """
    Publish a new version of a published dataset with a replaced UVL
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    consumes:
      - multipart/form-data
    description: >
      The new version holds every file of the version it comes from, and the
      uploaded file replaces the one at its path (whatever the case of its
      extension), or the only file of a dataset that has one, and joins the
      others otherwise; replaces names the file it replaces. It mints the new
      version's identifier at the provider of the dataset, which cannot be
      taken back, and waits for it as publish does: 200 only with the
      identifier, 503 publication_pending past the wait, 202 at once with
      Prefer: respond-async. A version that fails before anything was minted
      is removed again.
    parameters:
      - name: dataset_id
        in: path
        type: integer
        required: true
        description: ID of the published dataset to version
      - name: file
        in: formData
        type: file
        required: true
        description: Replacement .uvl file for the new version
      - name: replaces
        in: formData
        type: string
        required: false
        description: >
          The path in the dataset of the file it replaces, when that is not
          the uploaded file's own
      - name: Prefer
        in: header
        type: string
        required: false
        description: respond-async, or wait=<seconds>, as for publish
      - name: Idempotency-Key
        in: header
        type: string
        required: false
        description: As for publish
    responses:
      200:
        description: New version published
        content:
          application/json:
            schema:
              type: object
              properties:
                doi:
                  type: string
                concept_doi:
                  type: string
                  nullable: true
                  description: Same permanent DOI as every other version of this dataset
                version:
                  type: integer
                files:
                  type: array
                  items:
                    type: object
              example:
                doi: "10.5072/zenodo.124"
                concept_doi: "10.5072/zenodo.122"
                version: 2
                files:
                  - name: "model_v2.uvl"
                    raw_url: "https://hub.example.org/doi/10.5072/zenodo.124/files/raw/model_v2.uvl/"
      202:
        description: >
          Only with Prefer: respond-async. The new version is being published
      400:
        description: >
          Missing or invalid .uvl file, a replaces the dataset does not have,
          a dataset not published yet, or one whose new version is being
          prepared on the web already
      403:
        description: API key invalid, missing write_dataset scope, or not the dataset owner
      404:
        description: Dataset not found
      409:
        description: A request with the same Idempotency-Key is still being processed
      413:
        description: UVL payload exceeds the 1 MB limit
      422:
        description: The provider refused the metadata, or the Idempotency-Key was sent with another request
      423:
        description: >
          As for publish: the hub's policy holds it, and nothing was minted.
          A new version sent to review (publication_under_review) names its
          dataset_id; one held otherwise was not made
      429:
        description: Too many publications of this account under way at once
      502:
        description: Publishing is not set up correctly on this hub
      503:
        description: The provider could not be reached, or the new version is still being published
    """
    dataset = dataset_service.get_by_id(dataset_id)
    if not dataset:
        return jsonify({"error": "Dataset not found"}), 404
    if dataset.user_id != g.api_user.id:
        return jsonify({"error": "Forbidden: you do not own this dataset"}), 403
    return answer_once(g.api_user, lambda resumed: _new_version(dataset, resumed))


def _new_version(dataset: DataSet, resumed: bool):
    """The new version of ``dataset`` (api_new_dataset_version). ``resumed``
    as for _publish: the version a call with the same key started answers
    for it."""
    if resumed and dataset.dataset_versions:
        successor = max(
            dataset.dataset_versions, key=lambda v: (v.dataset_version or 1, v.id)
        )
        if successor.is_published():
            return _answer(api_export.version_payload(successor), 200)
        if successor.get_status() is DatasetStatus.PUBLISHING:
            return _publication_under_way(successor, False, True)
        if successor.get_status() is DatasetStatus.SUBMITTED:
            return _publication_held(UnderReview(), successor)

    uploaded_file = request.files.get("file")
    if uploaded_file is None:
        return jsonify({"error": "A .uvl file is required."}), 400

    # Validate the replacement UVL before touching the provider: a new
    # version mints a permanent identifier, so garbage must be rejected here.
    raw_content = uploaded_file.read()
    if len(raw_content) > UVL_MAX_BYTES:
        return jsonify({"error": "UVL file too large (max 1 MB)."}), 413
    try:
        uvl_content = raw_content.decode("utf-8")
    except UnicodeDecodeError:
        return jsonify({"error": "UVL file must be UTF-8 encoded."}), 400
    uvl_error = _check_uvl_content(uvl_content, uploaded_file.filename)
    if uvl_error:
        return jsonify({"error": uvl_error}), 400
    # The version reads the file again, so rewind after the checks.
    uploaded_file.stream.seek(0)

    asynchronous = _asynchronous()
    try:
        new_dataset = lineage_service.new_version(
            dataset,
            uploaded_file,
            g.api_user,
            wait=_wait(),
            asynchronous=asynchronous,
            submit_when_paused=False,
            replaces=request.form.get("replaces") or None,
        )
    except (
        ProviderError,
        PublicationFailed,
        PublicationThrottled,
        PublicationHeld,
    ) as exc:
        return _publication_refused(exc)
    except (DatasetMetadataValidationError, DatasetMetadataUpdateError) as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001 - a 5xx: the client must not read it as nothing done
        logger.exception(
            "[API NEW VERSION] Unexpected error for dataset %s", dataset.id
        )
        return jsonify(
            {"error": f"Unexpected error creating the new version: {exc}"}
        ), 500

    # Indexing: explore listens to dataset-published, sent on publication.
    if new_dataset.is_published():
        return _answer(api_export.version_payload(new_dataset), 200)
    if new_dataset.get_status() is DatasetStatus.SUBMITTED:
        return _publication_held(UnderReview(), new_dataset)
    return _publication_under_way(new_dataset, asynchronous, False)


def _resolve_transfer_target(payload: dict):
    """Find the account a transfer is aimed at, or an error response.

    ``user_id`` is parsed strictly. A permissive ``int()`` accepts JSON true
    (1) and 1.9 (1), which would offer the dataset to whichever account holds
    that id instead of failing, so anything that is not a whole number is
    rejected outright.
    """
    raw_user_id = payload.get("user_id", request.form.get("user_id"))
    raw_email = payload.get("email", request.form.get("email"))

    if raw_user_id not in (None, ""):
        user_id = _parse_strict_int(raw_user_id)
        if user_id is None:
            return None, (jsonify({"error": "user_id must be an integer."}), 400)
        return db.session.get(User, user_id), None

    if raw_email:
        if not isinstance(raw_email, str):
            return None, (jsonify({"error": "email must be a string."}), 400)
        # active=None so a deactivated account is reported as such instead of
        # looking like a typo in the email.
        return User.query.filter_by(email=raw_email.strip().lower()).first(), None

    return None, (
        jsonify({"error": "A target account is required (user_id or email)."}),
        400,
    )


def _parse_strict_int(value):
    """Whole numbers only, in either JSON or form shape.

    bool is a subclass of int in Python and float truncates, so both slip past
    ``int(value)`` untouched and hand the dataset to the wrong account. Only an
    actual integer, or a string of digits, is accepted.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("+-").isdigit():
            return int(text)
    return None


def _transfer_payload(transfer, extra: dict | None = None) -> dict:
    body = transfer.to_dict()
    if extra:
        body.update(extra)
    return body


@require_token("write_dataset")
def api_transfer_dataset_ownership(dataset_id):
    """
    Offer a dataset and its whole version lineage to another account
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    consumes:
      - application/json
      - multipart/form-data
    parameters:
      - name: dataset_id
        in: path
        type: integer
        required: true
        description: ID of any version of the lineage to transfer
      - name: user_id
        in: formData
        type: integer
        required: false
        description: ID of the account the dataset is offered to
      - name: email
        in: formData
        type: string
        required: false
        description: Email of the account the dataset is offered to, when user_id is not known
      - name: message
        in: formData
        type: string
        required: false
        description: Optional note shown to the receiving account
    responses:
      202:
        description: >
          Offer created and waiting for the receiving account to answer.
          Nothing has changed owner yet.
        content:
          application/json:
            schema:
              type: object
              properties:
                transfer_id:
                  type: integer
                status:
                  type: string
                dataset_id:
                  type: integer
                from_user_id:
                  type: integer
                to_user_id:
                  type: integer
                lineage_dataset_ids:
                  type: array
                  items:
                    type: integer
              example:
                message: "Transfer offered. It moves once the receiving account accepts."
                transfer_id: 12
                status: "pending"
                dataset_id: 4
                from_user_id: 1
                to_user_id: 7
                lineage_dataset_ids: [4, 9]
      400:
        description: >
          No target account given, target equals the current owner, an offer is
          already pending, or the lineage cannot be moved
      403:
        description: API key invalid, missing write_dataset scope, or not the dataset owner
      404:
        description: Dataset or target account not found
    """
    dataset = dataset_service.get_by_id(dataset_id)
    if not dataset:
        return jsonify({"error": "Dataset not found"}), 404
    if dataset.user_id != g.api_user.id:
        return jsonify({"error": "Forbidden: you do not own this dataset"}), 403

    payload = request.get_json(silent=True) if request.is_json else {}
    payload = payload or {}

    new_owner, error = _resolve_transfer_target(payload)
    if error:
        return error
    if new_owner is None:
        return jsonify({"error": "Target account not found"}), 404
    if not new_owner.active:
        return jsonify({"error": "The target account is not active."}), 400

    note = payload.get("message", request.form.get("message"))
    if note is not None and not isinstance(note, str):
        return jsonify({"error": "message must be a string."}), 400

    try:
        transfer = transfer_service.request(
            dataset, g.api_user, new_owner, message=note
        )
    except DatasetOwnershipError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001 - surface storage/DB failures to the client
        logger.exception(
            "[API TRANSFER] Unexpected error offering dataset %s", dataset_id
        )
        return jsonify({"error": f"Unexpected error offering the transfer: {exc}"}), 400

    lineage = lineage_service.get_lineage(dataset)
    return (
        jsonify(
            _transfer_payload(
                transfer,
                {
                    "message": "Transfer offered. It moves once the receiving account accepts.",
                    "lineage_dataset_ids": [version.id for version in lineage],
                },
            )
        ),
        202,
    )


@require_token("read_dataset")
def api_list_dataset_transfers():
    """
    List the dataset transfers this account sent or received
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: status
        in: query
        type: string
        required: false
        description: Filter by status (pending, accepted, declined, cancelled)
    responses:
      200:
        description: Transfers involving this account, newest first
        content:
          application/json:
            schema:
              type: object
              properties:
                incoming:
                  type: array
                  items:
                    type: object
                outgoing:
                  type: array
                  items:
                    type: object
              example:
                incoming:
                  - transfer_id: 12
                    dataset_id: 4
                    from_user_id: 1
                    to_user_id: 7
                    status: "pending"
                    message: null
                    created_at: "2026-07-26T10:00:00+00:00"
                    resolved_at: null
                outgoing: []
      400:
        description: Unknown status filter
      403:
        description: API key invalid or missing the read_dataset scope
    """
    try:
        transfers = transfer_service.involving(
            g.api_user.id, request.args.get("status")
        )
    except DatasetOwnershipError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify(
        {
            "incoming": [
                t.to_dict() for t in transfers if t.to_user_id == g.api_user.id
            ],
            "outgoing": [
                t.to_dict() for t in transfers if t.from_user_id == g.api_user.id
            ],
        }
    )


def _load_transfer_or_error(transfer_id):
    transfer = transfer_service.get(transfer_id)
    if transfer is None:
        return None, (jsonify({"error": "Transfer not found"}), 404)
    if g.api_user.id not in (transfer.from_user_id, transfer.to_user_id):
        # Not a party to it, so it does not exist as far as this key is concerned.
        return None, (jsonify({"error": "Transfer not found"}), 404)
    return transfer, None


@require_token("write_dataset")
def api_accept_dataset_transfer(transfer_id):
    """
    Accept a dataset offered to this account and take over its whole lineage
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: transfer_id
        in: path
        type: integer
        required: true
        description: ID of the pending transfer
    responses:
      200:
        description: Ownership transferred
        content:
          application/json:
            schema:
              type: object
              properties:
                transfer_id:
                  type: integer
                status:
                  type: string
                previous_owner_id:
                  type: integer
                new_owner_id:
                  type: integer
                transferred_dataset_ids:
                  type: array
                  items:
                    type: integer
              example:
                message: "Ownership transferred."
                transfer_id: 12
                status: "accepted"
                dataset_id: 4
                previous_owner_id: 1
                new_owner_id: 7
                transferred_dataset_ids: [4, 9]
      400:
        description: Transfer already resolved, or the lineage cannot be moved
      403:
        description: API key invalid, missing write_dataset scope, or not the receiving account
      404:
        description: Transfer not found
    """
    transfer, error = _load_transfer_or_error(transfer_id)
    if error:
        return error
    if transfer.to_user_id != g.api_user.id:
        return jsonify({"error": "Forbidden: this dataset was not offered to you"}), 403

    previous_owner_id = transfer.from_user_id
    try:
        lineage = transfer_service.accept(transfer, g.api_user)
    except DatasetOwnershipError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001 - surface storage/DB failures to the client
        logger.exception(
            "[API TRANSFER] Unexpected error accepting transfer %s", transfer_id
        )
        return jsonify(
            {"error": f"Unexpected error transferring ownership: {exc}"}
        ), 400

    return (
        jsonify(
            _transfer_payload(
                transfer,
                {
                    "message": "Ownership transferred.",
                    "previous_owner_id": previous_owner_id,
                    "new_owner_id": g.api_user.id,
                    "transferred_dataset_ids": [version.id for version in lineage],
                    "versions": api_export.lineage_payload(lineage)["versions"],
                },
            )
        ),
        200,
    )


@require_token("write_dataset")
def api_decline_dataset_transfer(transfer_id):
    """
    Decline a dataset offered to this account
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: transfer_id
        in: path
        type: integer
        required: true
        description: ID of the pending transfer
    responses:
      200:
        description: Offer declined, nothing changed owner
        content:
          application/json:
            schema:
              type: object
              example:
                message: "Transfer declined."
                transfer_id: 12
                status: "declined"
                dataset_id: 4
      400:
        description: Transfer already resolved
      403:
        description: API key invalid, missing write_dataset scope, or not the receiving account
      404:
        description: Transfer not found
    """
    transfer, error = _load_transfer_or_error(transfer_id)
    if error:
        return error
    if transfer.to_user_id != g.api_user.id:
        return jsonify({"error": "Forbidden: this dataset was not offered to you"}), 403

    try:
        transfer_service.decline(transfer, g.api_user)
    except DatasetOwnershipError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify(_transfer_payload(transfer, {"message": "Transfer declined."})), 200


@require_token("write_dataset")
def api_cancel_dataset_transfer(transfer_id):
    """
    Withdraw a transfer this account offered
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: transfer_id
        in: path
        type: integer
        required: true
        description: ID of the pending transfer
    responses:
      200:
        description: Offer withdrawn
        content:
          application/json:
            schema:
              type: object
              example:
                message: "Transfer cancelled."
                transfer_id: 12
                status: "cancelled"
                dataset_id: 4
      400:
        description: Transfer already resolved
      403:
        description: API key invalid, missing write_dataset scope, or not the offering account
      404:
        description: Transfer not found
    """
    transfer, error = _load_transfer_or_error(transfer_id)
    if error:
        return error
    if transfer.from_user_id != g.api_user.id:
        return jsonify({"error": "Forbidden: you did not offer this dataset"}), 403

    try:
        transfer_service.cancel(transfer, g.api_user)
    except DatasetOwnershipError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify(_transfer_payload(transfer, {"message": "Transfer cancelled."})), 200


@require_token("write_dataset")
def api_delete_dataset(dataset_id):
    """
    Delete a dataset owned by the current API key holder
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: dataset_id
        in: path
        type: integer
        required: true
        description: ID of the dataset to delete
    responses:
      200:
        description: Dataset deleted
        content:
          application/json:
            schema:
              type: object
              example:
                message: "Dataset deleted successfully"
      403:
        description: Not the owner of the dataset, or the dataset is published
      404:
        description: Dataset not found
    """
    dataset = dataset_service.get_or_404(dataset_id)

    if not _readable(dataset):
        return jsonify({"error": "Dataset not found"}), 404

    if dataset.user_id != g.api_user.id:
        return jsonify({"error": "Forbidden: you don't own this dataset"}), 403

    if not dataset.is_deletable():
        return (
            jsonify(
                {
                    "error": (
                        "Forbidden: a published dataset has a DOI and cannot be deleted"
                    )
                }
            ),
            403,
        )

    try:
        commands.delete(dataset)
        return jsonify({"message": "Dataset deleted successfully"}), 200
    except Exception as exc:
        current_app.logger.exception(f"Error deleting dataset {dataset_id}: {exc}")
        return jsonify({"error": str(exc)}), 500


@require_token("read_dataset")
def api_dataset_by_doi(doi):
    """
    Get a dataset by DOI
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: doi
        in: path
        type: string
        required: true
        description: DOI of the dataset to retrieve
    responses:
      200:
        description: Dataset matching the DOI, with its position in the version lineage
        content:
          application/json:
            schema:
              type: object
              properties:
                dataset_id:
                  type: integer
                doi:
                  type: string
                title:
                  type: string
                concept_doi:
                  type: string
                  nullable: true
                  description: Permanent DOI of the lineage, always resolving to the newest version
                version:
                  type: integer
                is_latest:
                  type: boolean
                latest:
                  type: object
                  properties:
                    dataset_id:
                      type: integer
                    version:
                      type: integer
                    doi:
                      type: string
                      nullable: true
                files:
                  type: array
                  items:
                    type: object
              example:
                dataset_id: 4
                doi: "10.5072/zenodo.123"
                title: "My Dataset"
                concept_doi: "10.5072/zenodo.122"
                version: 1
                is_latest: false
                latest:
                  dataset_id: 9
                  version: 2
                  doi: "10.5072/zenodo.456"
                files:
                  - name: "model.uvl"
                    raw_url: "https://hub.example.org/doi/10.5072/zenodo.123/files/raw/model.uvl/"
      404:
        description: No dataset with that DOI
    """
    dataset = dataset_service.find_by_doi(doi)
    if dataset is not None and dataset.is_withdrawn():
        # The DOI's tombstone (DL-2), in the API's own shape.
        status = 451 if dataset.is_legally_withdrawn() else 410
        return jsonify({"error": "Dataset withdrawn", "doi": doi}), status
    if not _readable(dataset):
        return jsonify({"error": "Dataset not found"}), 404

    ds_meta_data = dataset.ds_meta_data
    lineage_payload = api_export.lineage_payload(_readable_lineage(dataset))

    # Additive only: dataset_id, doi, title and files keep their meaning and
    # position so existing clients are unaffected.
    return jsonify(
        {
            "dataset_id": dataset.id,
            "doi": ds_meta_data.dataset_doi,
            "title": ds_meta_data.title,
            "files": api_export.files_payload(dataset),
            "concept_doi": lineage_payload["concept_doi"],
            "version": dataset.dataset_version,
            "total_versions": lineage_payload["total_versions"],
            "is_latest": dataset.id == lineage_payload["latest"]["dataset_id"],
            "latest": lineage_payload["latest"],
            "versions_url": url_for(
                "dataset.api_dataset_versions", dataset_id=dataset.id, _external=True
            ),
        }
    )


@require_token("read_dataset")
def api_dataset_versions(dataset_id):
    """
    List the whole version lineage of a dataset
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: dataset_id
        in: path
        type: integer
        required: true
        description: ID of any version of the lineage
    responses:
      200:
        description: Every version of the lineage, oldest first
        content:
          application/json:
            schema:
              type: object
              properties:
                dataset_id:
                  type: integer
                concept_doi:
                  type: string
                  nullable: true
                total_versions:
                  type: integer
                latest:
                  type: object
                versions:
                  type: array
                  items:
                    type: object
                    properties:
                      dataset_id:
                        type: integer
                      version:
                        type: integer
                      doi:
                        type: string
                        nullable: true
                      publication_date:
                        type: string
                        format: date-time
                        nullable: true
                      is_latest:
                        type: boolean
              example:
                dataset_id: 4
                concept_doi: "10.5072/zenodo.122"
                total_versions: 2
                latest:
                  dataset_id: 9
                  version: 2
                  doi: "10.5072/zenodo.456"
                versions:
                  - dataset_id: 4
                    version: 1
                    doi: "10.5072/zenodo.123"
                    publication_date: "2026-07-01T10:00:00+00:00"
                    created_at: "2026-07-01T10:00:00+00:00"
                    is_latest: false
                  - dataset_id: 9
                    version: 2
                    doi: "10.5072/zenodo.456"
                    publication_date: "2026-07-20T09:30:00+00:00"
                    created_at: "2026-07-20T09:30:00+00:00"
                    is_latest: true
      404:
        description: Dataset not found
    """
    dataset = dataset_service.get_by_id(dataset_id)
    if not _readable(dataset):
        return jsonify({"error": "Dataset not found"}), 404

    payload = api_export.lineage_payload(_readable_lineage(dataset))
    payload["dataset_id"] = dataset.id
    return jsonify(payload)


@require_token("read_dataset")
def api_dataset_lineage_by_concept_doi(concept_doi):
    """
    Resolve a version lineage by its concept DOI
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: concept_doi
        in: path
        type: string
        required: true
        description: Concept DOI shared by every version of the lineage
    responses:
      200:
        description: Every version of the lineage, oldest first
        content:
          application/json:
            schema:
              type: object
              properties:
                concept_doi:
                  type: string
                total_versions:
                  type: integer
                latest:
                  type: object
                versions:
                  type: array
                  items:
                    type: object
              example:
                concept_doi: "10.5072/zenodo.122"
                total_versions: 2
                latest:
                  dataset_id: 9
                  version: 2
                  doi: "10.5072/zenodo.456"
                versions:
                  - dataset_id: 4
                    version: 1
                    doi: "10.5072/zenodo.123"
                    publication_date: "2026-07-01T10:00:00+00:00"
                    created_at: "2026-07-01T10:00:00+00:00"
                    is_latest: false
                  - dataset_id: 9
                    version: 2
                    doi: "10.5072/zenodo.456"
                    publication_date: "2026-07-20T09:30:00+00:00"
                    created_at: "2026-07-20T09:30:00+00:00"
                    is_latest: true
      404:
        description: No lineage with that concept DOI
    """
    lineage = [
        version
        for version in lineage_service.get_lineage_by_concept_doi(concept_doi)
        if _readable(version)
    ]
    if not lineage:
        return jsonify({"error": "Dataset not found"}), 404

    payload = api_export.lineage_payload(lineage)
    payload["concept_doi"] = concept_doi
    return jsonify(payload)


@require_token("read_dataset")
def api_list_datasets():
    """
    List datasets
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: page
        in: query
        type: integer
        description: Page number
        required: false
        default: 1
    responses:
      200:
        description: Paginated list of datasets
    """

    page = request.args.get("page", 1, type=int)
    per_page = 5

    pagination = dataset_service.paginate_readable_by(
        g.get("api_user"), page=page, per_page=per_page
    )
    items = [ds.to_dict() for ds in pagination.items]

    return jsonify(
        {
            "page": page,
            "per_page": per_page,
            "total": pagination.total,
            "pages": pagination.pages,
            "datasets": items,
        }
    )


@require_token("read_dataset")
def api_my_datasets():
    """
    List the datasets of the token's owner that are not public yet
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: page
        in: query
        type: integer
        description: Page number
        required: false
        default: 1
    responses:
      200:
        description: >
          The owner's drafts, publications under way and failed ones, newest
          first, each as /api/v1/datasets/<id> answers it plus its status and
          visibility. /api/v1/datasets lists what anyone may read.
    """
    page = request.args.get("page", 1, type=int)
    per_page = 5

    pagination = dataset_service.paginate_own_unpublished(
        g.api_user, page=page, per_page=per_page
    )
    items = [
        {**ds.to_dict(), "status": ds.status, "visibility": ds.visibility}
        for ds in pagination.items
    ]

    return jsonify(
        {
            "page": page,
            "per_page": per_page,
            "total": pagination.total,
            "pages": pagination.pages,
            "datasets": items,
        }
    )


@require_token("read_dataset")
def api_dataset_detail(dataset_id):
    """
    Get dataset detail
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: dataset_id
        in: path
        type: integer
        required: true
        description: ID of the dataset to retrieve
    responses:
      200:
        description: Dataset details
        content:
          application/json:
            schema:
              type: object
              properties:
                id:
                  type: integer
                name:
                  type: string
                description:
                  type: string
                created_at:
                  type: string
                  format: date-time
              example:
                id: 1
                name: "Example Dataset"
                description: "A sample dataset for demonstration purposes."
                created_at: "2025-07-27T10:00:00Z"
      404:
        description: Dataset not found
    """
    dataset = dataset_service.get_by_id(dataset_id)
    if not _readable(dataset):
        return jsonify({"error": "Dataset not found"}), 404
    return jsonify(dataset.to_dict())


@require_token("read_dataset")
def api_dataset_summary(dataset_id):
    """
    Get dataset summary
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: dataset_id
        in: path
        type: integer
        required: true
        description: ID of the dataset to summarize
    responses:
      200:
        description: Summary of the dataset
        content:
          application/json:
            schema:
              type: object
              properties:
                id:
                  type: integer
                title:
                  type: string
                description:
                  type: string
                publication_type:
                  type: string
                files_count:
                  type: integer
                total_size_in_bytes:
                  type: integer
                total_size_human:
                  type: string
                doi:
                  type: string
                  nullable: true
                created_at:
                  type: string
                  format: date-time
              example:
                id: 2
                title: "My Dataset"
                description: "A dataset summary"
                publication_type: "Journal"
                files_count: 3
                total_size_in_bytes: 1048576
                total_size_human: "1 MB"
                doi: "10.1234/example.doi"
                created_at: "2025-07-27T12:34:56Z"
      404:
        description: Dataset not found
    """
    dataset = dataset_service.get_by_id(dataset_id)
    if not _readable(dataset):
        return jsonify({"error": "Dataset not found"}), 404

    return jsonify(
        {
            "id": dataset.id,
            "title": dataset.name(),
            "description": dataset.description(),
            "publication_type": dataset.get_cleaned_publication_type(),
            "files_count": dataset.get_files_count(),
            "total_size_in_bytes": dataset.get_file_total_size(),
            "total_size_human": dataset.get_file_total_size_for_human(),
            "doi": dataset.ds_meta_data.dataset_doi,
            "created_at": dataset.created_at.isoformat(),
        }
    )


@require_token("read_dataset")
def api_list_files(dataset_id):
    """
    List files in a dataset
    ---
    tags:
      - Datasets
    security:
      - ApiKeyAuth: []
    parameters:
      - name: dataset_id
        in: path
        type: integer
        required: true
        description: ID of the dataset
      - name: page
        in: query
        type: integer
        required: false
        description: Page number for pagination
        default: 1
    responses:
      200:
        description: Paginated list of files in the dataset
        content:
          application/json:
            schema:
              type: object
              properties:
                page:
                  type: integer
                per_page:
                  type: integer
                total:
                  type: integer
                pages:
                  type: integer
                files:
                  type: array
                  items:
                    type: object
              example:
                page: 1
                per_page: 5
                total: 12
                pages: 3
                files:
                  - id: 101
                    name: "model.uvl"
                    size: 1234
                    checksum: "abcd1234"
                    feature_model_id: 1
                  - id: 102
                    name: "config.uvl"
                    size: 5678
                    checksum: "efgh5678"
                    feature_model_id: 1
      404:
        description: Dataset not found
    """
    dataset = dataset_service.get_by_id(dataset_id)
    if not _readable(dataset):
        return jsonify({"error": "Dataset not found"}), 404

    all_files = dataset.files()
    page = request.args.get("page", 1, type=int)
    per_page = 5

    total = len(all_files)
    start = (page - 1) * per_page
    end = start + per_page
    files_page = all_files[start:end]

    return jsonify(
        {
            "page": page,
            "per_page": per_page,
            "total": total,
            "pages": (total + per_page - 1) // per_page,
            "files": [file.to_dict() for file in files_page],
        }
    )


@require_token("read_dataset")
def api_file_detail(file_id):
    """
    Get file details
    ---
    tags:
      - Files
    security:
      - ApiKeyAuth: []
    parameters:
      - name: file_id
        in: path
        type: integer
        required: true
        description: ID of the file to retrieve
    responses:
      200:
        description: File details
        content:
          application/json:
            schema:
              type: object
              properties:
                id:
                  type: integer
                name:
                  type: string
                size:
                  type: integer
                checksum:
                  type: string
                feature_model_id:
                  type: integer
              example:
                id: 42
                name: "example.uvl"
                size: 10240
                checksum: "a1b2c3d4"
                feature_model_id: 7
      404:
        description: File not found
    """
    file = required("HubfileService").get_by_id(file_id)
    if not file or not _readable(file.dataset):
        return jsonify({"error": "File not found"}), 404

    return jsonify(file.to_dict())


@require_token("read_dataset")
def api_file_raw(file_id):
    """
    Get raw file content
    ---
    tags:
      - Files
    security:
      - ApiKeyAuth: []
    parameters:
      - name: file_id
        in: path
        type: integer
        required: true
        description: ID of the file to retrieve
    responses:
      200:
        description: Raw content of the file
        content:
          text/plain:
            schema:
              type: string
              example: |
                uvl
                root MyFeature
                features
                    MyFeature;
      404:
        description: File not found
      500:
        description: Error reading file from disk
    """
    file = required("HubfileService").get_by_id(file_id)
    if not file or not _readable(file.dataset):
        return jsonify({"error": "File not found"}), 404

    try:
        content = required("StorageService").read_text(file)
        return content, 200, {"Content-Type": "text/plain; charset=utf-8"}
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@require_token("read_dataset")
def api_file_metadata(file_id):
    """
    Get metadata of the file's feature model
    ---
    tags:
      - Files
    security:
      - ApiKeyAuth: []
    parameters:
      - name: file_id
        in: path
        type: integer
        required: true
        description: ID of the file whose metadata should be returned
    responses:
      200:
        description: Metadata of the file's feature model
        content:
          application/json:
            schema:
              type: object
              properties:
                title:
                  type: string
                description:
                  type: string
                tags:
                  type: array
                  items:
                    type: string
                publication_type:
                  type: string
                uvl_version:
                  type: string
                publication_doi:
                  type: string
                  nullable: true
                authors:
                  type: array
                  items:
                    type: object
                    properties:
                      name:
                        type: string
                      affiliation:
                        type: string
                      orcid:
                        type: string
              example:
                title: "My Feature Model"
                description: "This model represents the configuration options..."
                tags: ["security", "IoT"]
                publication_type: "Conference"
                uvl_version: "1.0"
                publication_doi: "10.5555/example.doi"
                authors:
                  - name: "Alice Smith"
                    affiliation: "University of Sevilla"
                    orcid: "0000-0002-1825-0097"
      404:
        description: File not found or metadata not available
    """
    file = required("HubfileService").get_by_id(file_id)
    if not file or not _readable(file.dataset):
        return jsonify({"error": "File not found"}), 404

    # A feature model may have no metadata of its own (fm_meta_data), and then
    # this endpoint gives the 404 it documents rather than a 500.
    fm = getattr(file, "feature_model", None)
    meta = getattr(fm, "fm_meta_data", None)
    if not meta:
        return jsonify({"error": "Metadata not available"}), 404

    return jsonify(
        {
            "title": meta.title,
            "description": meta.description,
            "tags": meta.tags.split(",") if meta.tags else [],
            "publication_type": meta.publication_type.name,
            "uvl_version": meta.uvl_version,
            "publication_doi": meta.publication_doi,
            "authors": [a.to_dict() for a in meta.authors],
        }
    )


#: The rules of API v1, as dataset_bp served them up to 0.10.0: their
#: endpoints stay dataset.<view>.
ROUTES = (
    ("/api/v1/datasets/upload", api_upload_dataset, ["POST"]),
    ("/api/v1/datasets/<int:dataset_id>/publish", api_publish_dataset, ["POST"]),
    (
        "/api/v1/datasets/<int:dataset_id>/new-version",
        api_new_dataset_version,
        ["POST"],
    ),
    (
        "/api/v1/datasets/<int:dataset_id>/transfer",
        api_transfer_dataset_ownership,
        ["POST"],
    ),
    ("/api/v1/datasets/transfers", api_list_dataset_transfers, ["GET"]),
    (
        "/api/v1/datasets/transfers/<int:transfer_id>/accept",
        api_accept_dataset_transfer,
        ["POST"],
    ),
    (
        "/api/v1/datasets/transfers/<int:transfer_id>/decline",
        api_decline_dataset_transfer,
        ["POST"],
    ),
    (
        "/api/v1/datasets/transfers/<int:transfer_id>/cancel",
        api_cancel_dataset_transfer,
        ["POST"],
    ),
    ("/api/v1/datasets/<int:dataset_id>", api_delete_dataset, ["DELETE"]),
    ("/api/v1/datasets/doi/<path:doi>", api_dataset_by_doi, ["GET"]),
    ("/api/v1/datasets/<int:dataset_id>/versions", api_dataset_versions, ["GET"]),
    (
        "/api/v1/datasets/concept-doi/<path:concept_doi>",
        api_dataset_lineage_by_concept_doi,
        ["GET"],
    ),
    ("/api/v1/datasets", api_list_datasets, ["GET"]),
    ("/api/v1/me/datasets", api_my_datasets, ["GET"]),
    ("/api/v1/datasets/<int:dataset_id>", api_dataset_detail, ["GET"]),
    ("/api/v1/datasets/<int:dataset_id>/summary", api_dataset_summary, ["GET"]),
    ("/api/v1/datasets/<int:dataset_id>/files", api_list_files, ["GET"]),
    ("/api/v1/files/<int:file_id>", api_file_detail, ["GET"]),
    ("/api/v1/files/<int:file_id>/raw", api_file_raw, ["GET"]),
    ("/api/v1/files/<int:file_id>/metadata", api_file_metadata, ["GET"]),
)


def register(state) -> None:
    """Add ROUTES to dataset_bp as an app registers it (``state`` is
    Flask's BlueprintSetupState): __init__.serve_api_v1."""
    for rule, view, methods in ROUTES:
        state.add_url_rule(rule, view_func=view, methods=methods)
