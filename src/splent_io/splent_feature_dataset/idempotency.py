"""The Idempotency-Key of API v1 (PB-2).

Optional in v1: a client that does not know whether a call went through (a
timeout, a dropped connection) sends it again with the same key, and gets
the first answer back instead of a second draft or a second DOI. The upload,
the publication and the new version take it (routes_api.py).

- No key: the call runs as it always did.
- A key not seen before: the call runs, and its answer is kept a day
  (RETENTION), under the account and the key.
- The same key and the same call: the kept answer, with
  ``Idempotent-Replayed: true``, and nothing runs again.
- The same key with another call (another method, address, field or file):
  422, and nothing runs.
- The same key while the first call still runs: 409, with Retry-After.
- An answer that does not settle the call (a 5xx, the 202 of a publication
  under way, the 423 of one the hub's policy holds or sent to review) is
  kept as pending: the same key runs the call again, and a publication then
  finds where the first one got to (``resumed``). A 409 or a 429 keeps
  nothing, so the call can simply be sent again.

The key is the client's: two accounts never share one, and its value is
never shown to anyone else.
"""

import hashlib
import json
import logging
from datetime import datetime, timedelta

import pytz
from flask import jsonify, make_response, request
from splent_framework.db import db
from sqlalchemy.exc import IntegrityError

from splent_io.splent_feature_dataset.models import IdempotencyKey

logger = logging.getLogger(__name__)

HEADER = "Idempotency-Key"
REPLAYED = "Idempotent-Replayed"
MAX_LENGTH = 255

#: How long an answer is kept for its key.
RETENTION = timedelta(days=1)
#: A call still running after this lost its process: its key runs again.
ABANDONED = timedelta(minutes=30)

IN_PROGRESS = "in_progress"
PENDING = "pending"
DONE = "done"


def _now():
    return datetime.now(pytz.utc).replace(tzinfo=None)


def fingerprint() -> str:
    """What the call is: its method, address, fields and files (by their
    content), so the same key with another call is told apart."""
    digest = hashlib.sha256()
    digest.update(f"{request.method} {request.path}\n".encode())
    if request.is_json:
        body = request.get_json(silent=True)
        digest.update(json.dumps(body, sort_keys=True, default=str).encode())
    for name, value in sorted(request.form.items(multi=True)):
        digest.update(f"{name}={value}\n".encode())
    for name, upload in sorted(request.files.items(multi=True)):
        content = upload.stream.read()
        upload.stream.seek(0)
        digest.update(f"{name}:{upload.filename}:".encode())
        digest.update(hashlib.sha256(content).digest())
    return digest.hexdigest()


def _error(message: str, code: str, status: int, retry_after=None):
    response = make_response(jsonify({"error": message, "code": code}), status)
    if retry_after:
        response.headers["Retry-After"] = str(retry_after)
    return response


def _replay(row: IdempotencyKey):
    response = make_response(row.response_body or "{}", row.response_status)
    response.headers["Content-Type"] = "application/json"
    response.headers[REPLAYED] = "true"
    return response


def _claim(user, key: str, print_: str):
    """The row of ``key``: a new one, in progress, or the one already there.
    Answers it, and whether it is new."""
    session = db.session
    session.query(IdempotencyKey).filter(
        IdempotencyKey.user_id == user.id,
        IdempotencyKey.created_at < _now() - RETENTION,
    ).delete(synchronize_session=False)
    row = IdempotencyKey(
        user_id=user.id,
        key=key,
        fingerprint=print_,
        status=IN_PROGRESS,
        created_at=_now(),
    )
    session.add(row)
    try:
        session.commit()
        return row, True
    except IntegrityError:
        # The same key, sent before (or right now, by another request).
        session.rollback()
    existing = (
        session.query(IdempotencyKey)
        .filter_by(user_id=user.id, key=key)
        .populate_existing()
        .one()
    )
    return existing, False


def _settle(row: IdempotencyKey, response) -> None:
    status = response.status_code
    session = db.session
    try:
        session.rollback()
        row = session.get(IdempotencyKey, row.id)
        if row is None:
            return
        if status in (409, 429):
            session.delete(row)
        elif status in (202, 423) or status >= 500:
            row.status = PENDING
        else:
            row.status = DONE
            row.response_status = status
            row.response_body = response.get_data(as_text=True)
        session.commit()
    except Exception as exc:  # noqa: BLE001 - the answer is already made
        session.rollback()
        logger.error("Could not keep the answer of Idempotency-Key %s: %s", row.id, exc)


def _release(row: IdempotencyKey) -> None:
    session = db.session
    try:
        session.rollback()
        row = session.get(IdempotencyKey, row.id)
        if row is not None:
            session.delete(row)
            session.commit()
    except Exception as exc:  # noqa: BLE001 - the original failure matters more
        session.rollback()
        logger.error("Could not let go of Idempotency-Key %s: %s", row.id, exc)


def answer_once(user, call):
    """The answer of ``call``, or the one kept for the request's
    Idempotency-Key (see the module doc). ``call(resumed)`` makes the
    answer; ``resumed`` is True when a call with the same key ran before
    without settling, so the call can look for what it left."""
    key = request.headers.get(HEADER)
    if key is None:
        return call(False)
    key = key.strip()
    if not key or len(key) > MAX_LENGTH or not key.isprintable():
        return _error(
            f"{HEADER} must be 1 to {MAX_LENGTH} printable characters.",
            "idempotency_key_invalid",
            400,
        )
    print_ = fingerprint()
    row, new = _claim(user, key, print_)
    if not new:
        if row.fingerprint != print_:
            return _error(
                f"This {HEADER} was sent with another request.",
                "idempotency_key_reused",
                422,
            )
        if row.status == DONE:
            return _replay(row)
        running = row.status == IN_PROGRESS and row.created_at > _now() - ABANDONED
        if running:
            return _error(
                f"A request with this {HEADER} is still being processed.",
                "idempotency_key_in_progress",
                409,
                retry_after=5,
            )
        row.status = IN_PROGRESS
        db.session.commit()
    try:
        response = make_response(call(not new))
    except Exception:
        _release(row)
        raise
    _settle(row, response)
    return response
