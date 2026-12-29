"""DL-3: a dataset is created in one go, or not at all.

Regression tests for DL-3, with HF-4 and HF-5.
The upload committed the dataset and then unpacked the files, so a ZIP the
limits refused, or one without a model, left a draft with no files behind.
The files are checked as they are staged now (hubfile's uploads), the form
names the ones the dataset takes, and the metadata, the dataset, its
authors and its files are made in one transaction, with the same checks
for the web, the API and the import.
"""

import io
import zipfile
from unittest.mock import patch

import pytest
from splent_framework.db import db
from splent_framework.services.service_locator import service_proxy

from splent_io.splent_feature_dataset.models import DataSet, DSMetaData

INVALID_UVL = "this is not a model {{{\n"


def _form(upload_id, parts, **fields):
    data = {
        "dataset_type": "draft",
        "title": "A dataset",
        "description": "<p>About it</p>",
        "publication_type": "",
        "publication_doi": "",
        "authors[0][name]": "Ada Lovelace",
        "authors[0][affiliation]": "Analytical Engine",
        "authors[0][orcid]": "",
        # The depositor's own credit ("Add myself").
        "authors[0][myself]": "1",
        "upload_id": upload_id,
        "upload_parts[]": parts,
    }
    data.update(fields)
    return data


@pytest.fixture
def signed_in(test_client, make_user, login, storage):
    with test_client.application.app_context():
        user = make_user()
        user_id = user.id
    login()
    return user_id


def _user(user_id):
    from splent_io.splent_feature_auth.models import User

    return db.session.get(User, user_id)


def _nothing_created():
    return DataSet.query.count() == 0 and DSMetaData.query.count() == 0


def test_the_dataset_takes_the_files_its_form_names_and_nothing_else(
    test_client, signed_in, stage
):
    with test_client.application.app_context():
        upload_id, parts = stage(
            _user(signed_in), {"kept.uvl": _valid(), "dropped.uvl": _valid()}
        )

    response = test_client.post("/datasets/upload", data=_form(upload_id, parts[:1]))

    assert response.status_code == 200, response.get_json()
    with test_client.application.app_context():
        dataset = db.session.get(DataSet, response.get_json()["dataset_id"])
        assert [hubfile.name for hubfile in dataset.files()] == ["kept.uvl"]
        assert dataset.status == "draft"
        assert [author.name for author in dataset.ds_meta_data.authors] == [
            "Ada Lovelace"
        ]


@pytest.mark.uvl_layer
def test_a_refused_zip_leaves_no_draft_behind(test_client, signed_in, storage):
    """The ZIP is refused as it is staged, so the form has nothing to name,
    and the dataset is not made: it used to be committed before the ZIP was
    unpacked."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("README.md", "no model in here")
    buffer.seek(0)
    upload_id = "a" * 32

    staged = test_client.post(
        "/hubfile/upload",
        data={"upload_id": upload_id, "uuid": "z1", "file": (buffer, "docs.zip")},
        content_type="multipart/form-data",
    )
    created = test_client.post("/datasets/upload", data=_form(upload_id, ["z1"]))

    assert staged.status_code == 400
    assert "holds no file this hub takes" in staged.get_json()["message"]
    assert created.status_code == 400
    with test_client.application.app_context():
        assert _nothing_created()


@pytest.mark.uvl_layer
def test_a_model_that_does_not_parse_is_refused_as_it_comes_in(
    test_client, signed_in, storage
):
    response = test_client.post(
        "/hubfile/upload",
        data={
            "upload_id": "b" * 32,
            "uuid": "p1",
            "file": (io.BytesIO(INVALID_UVL.encode()), "bad.uvl"),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    assert response.get_json()["message"].startswith("bad.uvl: ")


def test_a_form_without_files_creates_nothing(test_client, signed_in, storage):
    response = test_client.post("/datasets/upload", data=_form("", []))

    assert response.status_code == 400
    assert "Upload at least one file" in response.get_json()["error"]
    with test_client.application.app_context():
        assert _nothing_created()


@pytest.mark.parametrize(
    "field, value, message",
    [
        ("title", "t" * 121, "The title is longer than the 120 characters"),
        ("title", "   ", "Title is required."),
        ("tags", ",".join(["tag"] * 40), "The tags are longer than the 120"),
        (
            "publication_doi",
            "10.1234/" + "x" * 120,
            "The publication DOI is longer than the 120",
        ),
        ("authors[0][name]", "A" * 121, "Author name is too long"),
        ("authors[0][orcid]", "0000-0002-1825-0098", "Invalid ORCID"),
        ("publication_type", "magazine", "Unknown publication type"),
    ],
)
def test_a_field_that_does_not_fit_its_column_creates_nothing(
    test_client, signed_in, stage, field, value, message
):
    with test_client.application.app_context():
        upload_id, parts = stage(_user(signed_in))

    response = test_client.post(
        "/datasets/upload", data=_form(upload_id, parts, **{field: value})
    )

    assert response.status_code == 400
    assert message in response.get_json()["error"]
    with test_client.application.app_context():
        assert _nothing_created()
        # The upload is as it was: the form can be sent again.
        upload = service_proxy("UploadSessionService").owned(
            _user(signed_in), upload_id
        )
        assert [file.part for file in upload.files] == parts


def test_a_failure_in_the_transaction_leaves_no_dataset_and_the_upload_whole(
    test_client, signed_in, stage, store
):
    """The files reach the dataset's keys inside the transaction; if it rolls
    back after that, they leave them again, and the upload keeps its own."""
    with test_client.application.app_context():
        upload_id, parts = stage(_user(signed_in))
        uploads = type(service_proxy("UploadSessionService")._get_current_object())
    ingest = uploads.ingest

    def ingest_then_fail(self, *args, **kwargs):
        ingest(self, *args, **kwargs)
        raise RuntimeError("the database went away")

    with patch.object(uploads, "ingest", ingest_then_fail):
        response = test_client.post("/datasets/upload", data=_form(upload_id, parts))

    # A failure of the hub's, in words for the depositor: the exception's
    # own text stays in the log.
    assert response.status_code == 500
    assert "went away" not in response.get_json()["error"]
    with test_client.application.app_context():
        assert _nothing_created()
        upload = service_proxy("UploadSessionService").owned(
            _user(signed_in), upload_id
        )
        assert (store / upload.files[0].storage_key).exists()
    assert not [path for path in (store / "datasets").rglob("*") if path.is_file()]


def test_the_upload_page_deletes_nothing(test_client, signed_in, stage, store):
    with test_client.application.app_context():
        upload_id, _ = stage(_user(signed_in))

    assert test_client.get("/datasets/upload").status_code == 200

    assert (store / "uploads" / upload_id).is_dir()
    assert list((store / "uploads" / upload_id).iterdir())


@pytest.mark.api_v1
@pytest.mark.uvl_layer
def test_the_api_checks_the_draft_as_the_form_does(test_client, signed_in, storage):
    """The same schema: a title that does not fit its column is a 400 that
    says so, and leaves nothing; it was a database error."""
    response = test_client.post(
        "/api/v1/datasets/upload",
        json={"title": "t" * 121, "uvl_content": _valid(), "filename": "m.uvl"},
    )

    assert response.status_code == 400
    assert "The title is longer than the 120" in response.get_json()["error"]
    with test_client.application.app_context():
        assert _nothing_created()


@pytest.mark.api_v1
def test_the_ide_cannot_save_a_model_that_does_not_parse(
    test_client, signed_in, storage
):
    """The session upload of flamapyIDE went unchecked, and saved anything
    as a draft. A model comes in checked whatever the way in (HF-5)."""
    response = test_client.post(
        "/api/v1/datasets/upload",
        json={"title": "From the IDE", "uvl_content": INVALID_UVL},
    )

    assert response.status_code == 400
    with test_client.application.app_context():
        assert _nothing_created()


@pytest.mark.api_v1
@pytest.mark.uvl_layer
def test_the_api_creates_a_draft_with_its_file_in_one_go(
    test_client, signed_in, storage
):
    response = test_client.post(
        "/api/v1/datasets/upload",
        json={"title": "From the API", "uvl_content": _valid(), "filename": "m.uvl"},
    )

    assert response.status_code == 201, response.get_json()
    payload = response.get_json()
    with test_client.application.app_context():
        dataset = db.session.get(DataSet, payload["dataset_id"])
        assert [hubfile.name for hubfile in dataset.files()] == ["m.uvl"]
        assert payload["feature_models_created"] == len(
            getattr(dataset, "feature_models", [])
        )


def _valid():
    return "features\n    Pizza\n        optional\n            Cheese\n"


def test_the_form_names_its_files_in_one_json_file(test_client, signed_in, stage):
    # RU-02: one field per part took a dataset of thousands of files past
    # Flask's MAX_FORM_PARTS and MAX_FORM_MEMORY_SIZE; the form sends them
    # as one JSON file, which neither limit counts.
    import json

    with test_client.application.app_context():
        upload_id, parts = stage(
            _user(signed_in), {"kept.uvl": _valid(), "dropped.uvl": _valid()}
        )
    data = _form(upload_id, [])
    del data["upload_parts[]"]
    data["upload_parts_file"] = (
        io.BytesIO(json.dumps(parts[:1]).encode()),
        "upload_parts.json",
        "application/json",
    )

    response = test_client.post(
        "/datasets/upload", data=data, content_type="multipart/form-data"
    )

    assert response.status_code == 200, response.get_json()
    with test_client.application.app_context():
        dataset = db.session.get(DataSet, response.get_json()["dataset_id"])
        assert [hubfile.name for hubfile in dataset.files()] == ["kept.uvl"]


def test_thousands_of_parts_fit_in_the_json_file(test_client):
    from flask import request

    from splent_io.splent_feature_dataset.creation import upload_parts_of
    import json

    parts = [f"part-{n:05d}" for n in range(15002)]
    body = io.BytesIO(json.dumps(parts).encode())
    with test_client.application.test_request_context(
        "/datasets/upload",
        method="POST",
        data={"upload_parts_file": (body, "upload_parts.json", "application/json")},
        content_type="multipart/form-data",
    ):
        assert upload_parts_of(request.form, request.files) == parts


def test_a_list_of_parts_that_is_not_one_is_refused(test_client, signed_in, stage):
    with test_client.application.app_context():
        upload_id, parts = stage(_user(signed_in), {"kept.uvl": _valid()})
    data = _form(upload_id, [])
    del data["upload_parts[]"]
    data["upload_parts_file"] = (io.BytesIO(b'{"not": "a list"}'), "upload_parts.json")

    response = test_client.post(
        "/datasets/upload", data=data, content_type="multipart/form-data"
    )

    assert response.status_code == 400
    assert "could not be read" in response.get_json()["error"]
    with test_client.application.app_context():
        assert _nothing_created()


def test_the_form_comes_back_to_an_upload_with_its_files(test_client, signed_in, stage):
    # UXA-52: the form memory asks for the upload its files were staged in.
    with test_client.application.app_context():
        upload_id, _ = stage(_user(signed_in), {"kept.uvl": _valid()})

    page = test_client.get(f"/datasets/upload?upload={upload_id}").data.decode()

    assert f'data-upload-id="{upload_id}"' in page
    assert "kept.uvl" in page and "Uploaded earlier" in page


def test_an_upload_that_is_not_the_accounts_is_not_drawn(test_client, signed_in):
    page = test_client.get("/datasets/upload?upload=not-an-upload").data.decode()

    assert 'data-upload-id="not-an-upload"' not in page
    assert "Uploaded earlier" not in page


# ── Many files: created in the background (RU-02) ──────────────────────


def test_an_upload_of_many_files_is_created_in_the_background(
    test_client, signed_in, stage, monkeypatch
):
    """From DATASET_CREATE_IN_BACKGROUND_FROM files the form gets 202 and the
    address of the creation's progress, which says done, with the dataset,
    once the task has made it in one transaction (the tests run tasks in
    the caller)."""
    monkeypatch.setitem(
        test_client.application.config, "DATASET_CREATE_IN_BACKGROUND_FROM", 2
    )
    with test_client.application.app_context():
        upload_id, parts = stage(
            _user(signed_in), {"one.uvl": _valid(), "two.uvl": _valid()}
        )

    response = test_client.post("/datasets/upload", data=_form(upload_id, parts))

    assert response.status_code == 202, response.get_json()
    started = response.get_json()
    assert started["total"] == 2
    progress = test_client.get(started["progress_url"]).get_json()
    assert progress["state"] == "done"
    assert (progress["done"], progress["total"]) == (2, 2)
    assert progress["list_url"] == "/datasets/list"
    with test_client.application.app_context():
        dataset = db.session.get(DataSet, progress["dataset_id"])
        assert sorted(hubfile.name for hubfile in dataset.files()) == [
            "one.uvl",
            "two.uvl",
        ]


def test_a_background_creation_that_fails_says_why_and_creates_nothing(
    test_client, signed_in, stage, monkeypatch
):
    monkeypatch.setitem(
        test_client.application.config, "DATASET_CREATE_IN_BACKGROUND_FROM", 1
    )
    with test_client.application.app_context():
        upload_id, parts = stage(_user(signed_in))
        uploads = type(service_proxy("UploadSessionService")._get_current_object())

    def ingest_and_fail(self, *args, **kwargs):
        raise RuntimeError("the database went away")

    with patch.object(uploads, "ingest", ingest_and_fail):
        response = test_client.post("/datasets/upload", data=_form(upload_id, parts))

    assert response.status_code == 202
    progress = test_client.get(response.get_json()["progress_url"]).get_json()
    assert progress["state"] == "failed"
    assert "went away" not in progress["error"]
    with test_client.application.app_context():
        assert _nothing_created()


def test_only_its_depositor_follows_a_creation(
    test_client, signed_in, stage, monkeypatch, make_user
):
    monkeypatch.setitem(
        test_client.application.config, "DATASET_CREATE_IN_BACKGROUND_FROM", 1
    )
    with test_client.application.app_context():
        upload_id, parts = stage(_user(signed_in))
    url = test_client.post("/datasets/upload", data=_form(upload_id, parts)).get_json()[
        "progress_url"
    ]

    with test_client.application.app_context():
        other_id = make_user("someone-else@example.com").id
    with test_client.session_transaction() as session:
        session["_user_id"] = str(other_id)
        session["_fresh"] = True

    assert test_client.get(url).status_code == 404
    assert test_client.get("/datasets/creating/not-a-token").status_code == 404
