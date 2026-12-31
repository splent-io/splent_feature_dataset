"""A dataset with many files, created in the background (RU-02).

Creating a dataset costs about 19 ms a file, so the 15,002 UVL models of one
upload held the request open for five minutes, with nothing on the page to
say how far it was. The form posts as before. With
DATASET_CREATE_IN_BACKGROUND_FROM files or more, the route answers 202 with
the address of the creation's progress, and a task creates the dataset in
one transaction, as the request does, saying how many files it has added.
The form asks that address every two seconds and opens My datasets when it
is done. Fewer files are created in the request.

The progress is kept with the framework's cache: in the product's Redis when
it has one, so whichever worker answers sees it, and in the process
otherwise. Only the account that started a creation reads it.
"""

import dataclasses
import logging
import uuid

from flask import current_app
from splent_framework.cache import feature_cache
from splent_framework.db import db
from splent_framework.tasks import enqueue, report_progress, task

from splent_io.splent_feature_dataset.creation import CreateDataset, DatasetDraft
from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError
from splent_io.splent_feature_dataset.models import PublicationType
from splent_io.splent_feature_dataset.repositories import AccountRepository

logger = logging.getLogger(__name__)

#: How long a creation's progress is kept after its last change, in seconds.
KEEP = 24 * 3600

QUEUED, RUNNING, DONE, FAILED = "queued", "running", "done", "failed"

#: What the page says when the creation failed for a reason that is not the
#: upload's (the log has the rest).
UNEXPECTED = (
    "The dataset could not be created. Try again, and tell the hub's team if "
    "it happens again."
)

_progress = feature_cache(__name__)


def threshold() -> int:
    """From how many files a dataset is created in the background."""
    return int(current_app.config.get("DATASET_CREATE_IN_BACKGROUND_FROM") or 300)


def draft_state(draft: DatasetDraft) -> dict:
    """The draft as JSON values, for the task's arguments."""
    state = dataclasses.asdict(draft)
    kind = draft.publication_type
    state["publication_type"] = kind.value if kind is not None else None
    return state


def draft_from(state: dict) -> DatasetDraft:
    """The draft draft_state() wrote, checked when it was made."""
    values = dict(state)
    kind = values.get("publication_type")
    values["publication_type"] = PublicationType(kind) if kind else None
    return DatasetDraft(**values)


def _save(token: str, record: dict) -> None:
    _progress.set_json(token, record, ttl=KEEP)


def start(user, draft: DatasetDraft, upload_id: str, parts: list, total: int) -> str:
    """Create the dataset in a task. Answers the token its progress is kept
    under."""
    token = uuid.uuid4().hex
    _save(token, {"user_id": user.id, "state": QUEUED, "done": 0, "total": total})
    # What the request wrote (an expired upload swept) is committed first: a
    # task enqueued after an uncommitted write waits for the commit.
    db.session.commit()
    enqueue(
        create,
        {
            "token": token,
            "user_id": user.id,
            "draft": draft_state(draft),
            "upload_id": upload_id,
            "parts": list(parts),
        },
        key=token,
        after_commit=False,
    )
    return token


@task(timeout=3600)
def create(token, user_id, draft, upload_id, parts):
    """Create the dataset of a form whose upload has many files."""
    record = _progress.get_json(token) or {"user_id": user_id, "done": 0}
    record.update(state=RUNNING)
    _save(token, record)

    def progress(done, total):
        record.update(done=done, total=total)
        _save(token, record)
        report_progress(done, total)

    try:
        user = AccountRepository().get_by_id(user_id)
        if user is None:
            raise DatasetMetadataValidationError("The account is not there any more.")
        dataset = CreateDataset().from_upload(
            user, draft_from(draft), upload_id, parts, progress=progress
        )
    except DatasetMetadataValidationError as error:
        record.update(state=FAILED, error=str(error))
        _save(token, record)
        return None
    except Exception:
        logger.exception("[CREATE DATASET] The background creation %s failed", token)
        record.update(state=FAILED, error=UNEXPECTED)
        _save(token, record)
        return None
    record.update(state=DONE, dataset_id=dataset.id, done=record.get("total", 0))
    _save(token, record)
    return dataset.id


def progress_of(token: str, user) -> dict | None:
    """How far the creation ``token`` is, for the account that started it,
    or None for anyone else and for a token that is not there."""
    record = _progress.get_json(token)
    if not record or record.get("user_id") != getattr(user, "id", None):
        return None
    return {
        key: record[key]
        for key in ("state", "done", "total", "dataset_id", "error")
        if key in record
    }
