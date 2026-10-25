import io
import re
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest
from flask import Response
from werkzeug.exceptions import NotFound

from splent_io.splent_feature_dataset.tests.integration.uvlhub._compat import create_app
from splent_io.splent_feature_dataset import routes as dataset_routes
from splent_io.splent_feature_dataset import routes_citation
from splent_io.splent_feature_dataset import downloads
from splent_io.splent_feature_dataset.editing import DatasetCommands
from splent_io.splent_feature_dataset.errors import DatasetMetadataUpdateError
from splent_io.splent_feature_dataset.lineage import LineageService
from splent_io.splent_feature_dataset.services import DatasetMetadataValidationError
from splent_io.splent_feature_dataset.services import (
    DataSetService,
    DSDownloadRecordService,
)
from splent_io.splent_feature_dataset import routes_edit as dataset_routes_edit

from splent_io.splent_feature_dataset.tests.integration.uvlhub._compat import (
    needs,
    upper,
    uvl_layer,
)


def _flamapy():
    """The UVL layer's FlamapyService, uvl's or flamapy's (uvl_layer)."""
    return uvl_layer("services", "flamapy.services").FlamapyService


pytestmark = pytest.mark.integration


def _mock_dataset_for_qr(dataset_id=1, doi="10.1234/test-doi"):
    dataset = MagicMock()
    dataset.id = dataset_id
    dataset.ds_meta_data = MagicMock()
    dataset.ds_meta_data.dataset_doi = doi
    # The state the access policy reads (DS-2): published with its DOI.
    _state(dataset, "published" if doi else "draft")
    return dataset


def _state(dataset, status="published", visibility="public"):
    """Give a mocked dataset the lifecycle the access policy reads."""
    dataset.status = status
    dataset.visibility = visibility
    dataset.is_withdrawn.return_value = status == "withdrawn"
    return dataset


def _others_published(user_id):
    """A published dataset of another account: readable, so changing it is
    refused with a 403 (another account's draft is a 404, DS-2)."""
    return _state(MagicMock(user_id=user_id))


def _login(test_client):
    test_client.post(
        "/login",
        data=dict(email="test@example.com", password="test1234"),
        follow_redirects=True,
    )


# --- DOI landing page ----------------------------------------------------


@patch("splent_io.splent_feature_dataset.services.DSViewRecordService.create_cookie")
def test_subdomain_index_success(mock_create_cookie, test_client):
    # A dataset of the database, not a mock: the page asks the features that
    # describe it (citation's head) for what a real record holds.
    _seed_lineage("landing@example.com", None, "10.1234/datafset", versions=1)
    mock_create_cookie.return_value = "mock_cookie"

    response = test_client.get("/doi/10.1234/datafset.1/")

    assert response.status_code == 200
    assert "view_cookie=mock_cookie" in response.headers.get("Set-Cookie")


def test_subdomain_index_not_found(test_client):
    assert test_client.get("/doi/10.1234/non_existent_doi/").status_code == 404


# --- QR codes ------------------------------------------------------------
# The deprecated copy of 2.12's QR addresses (routes_citation.py), which a
# product without citation 0.2.0 gets; called as functions, so they are
# tested whoever serves the rules.


def test_dataset_qr_by_id_success():
    pytest.importorskip("qrcode")
    app = create_app("testing")
    with (
        patch(
            "splent_io.splent_feature_dataset.services.DataSetService.get_or_404"
        ) as mock_get_or_404,
        patch(
            "splent_io.splent_feature_dataset.routes_citation._build_dataset_qr_response"
        ) as mock_build_qr,
    ):
        mock_get_or_404.return_value = _mock_dataset_for_qr(
            dataset_id=7, doi="10.1234/dataset7"
        )
        mock_build_qr.return_value = Response(
            b"qr-image", mimetype="image/png", status=200
        )
        with app.test_request_context("/datasets/7/qr"):
            response = routes_citation.dataset_qr_by_id(7)

    assert response.status_code == 200
    assert response.mimetype == "image/png"
    mock_get_or_404.assert_called_once_with(7)


def test_dataset_qr_by_id_without_doi_returns_404():
    pytest.importorskip("qrcode")
    app = create_app("testing")
    with patch(
        "splent_io.splent_feature_dataset.services.DataSetService.get_or_404"
    ) as mock_get_or_404:
        mock_get_or_404.return_value = _mock_dataset_for_qr(dataset_id=8, doi=None)
        with app.test_request_context("/datasets/8/qr"):
            with pytest.raises(NotFound):
                routes_citation.dataset_qr_by_id(8)


def test_dataset_qr_by_doi_success():
    pytest.importorskip("qrcode")
    app = create_app("testing")
    dataset = _mock_dataset_for_qr(dataset_id=9, doi="10.1234/dataset9")
    with (
        patch(
            "splent_io.splent_feature_dataset.services.DataSetService.find_by_doi"
        ) as mock_find_by_doi,
        patch(
            "splent_io.splent_feature_dataset.routes_citation._build_dataset_qr_response"
        ) as mock_build_qr,
    ):
        mock_find_by_doi.return_value = dataset
        mock_build_qr.return_value = Response(
            b"qr-image", mimetype="image/png", status=200
        )
        with app.test_request_context("/doi/10.1234/dataset9/qr"):
            response = routes_citation.dataset_qr_by_doi("10.1234/dataset9")

    assert response.status_code == 200
    mock_build_qr.assert_called_once_with(dataset, fmt="png", download=False)


def test_dataset_qr_by_doi_not_found_returns_404():
    pytest.importorskip("qrcode")
    app = create_app("testing")
    with patch(
        "splent_io.splent_feature_dataset.services.DSMetaDataService.filter_by_doi"
    ) as mock_filter_by_doi:
        mock_filter_by_doi.return_value = None
        with app.test_request_context("/doi/10.1234/non-existent/qr"):
            with pytest.raises(NotFound):
                routes_citation.dataset_qr_by_doi("10.1234/non-existent")


# --- downloads with format selection -------------------------------------


def test_download_dataset_route_passes_selected_formats_to_service():
    app = create_app("testing")
    dataset = _state(MagicMock())
    dataset.id = 5

    with app.test_request_context("/datasets/download/5?formats=uvl&formats=dimacs"):
        with (
            patch.object(DataSetService, "get_or_404", return_value=dataset),
            patch.object(
                downloads,
                "zip_of",
                return_value="C:\\tmp\\dataset_5.zip",
            ) as p_zip,
            patch(
                "splent_io.splent_feature_dataset.routes.os.path.exists",
                return_value=True,
            ),
            patch.object(
                DSDownloadRecordService, "create_cookie", return_value="cookie-1"
            ),
            patch(
                "splent_io.splent_feature_dataset.routes.send_file",
                return_value=Response("ok", status=200),
            ),
        ):
            response = dataset_routes.download_dataset(5)

    assert response.status_code == 200
    p_zip.assert_called_once_with(dataset, formats=["uvl", "dimacs"])


def test_download_all_dataset_route_passes_selected_formats_to_service():
    app = create_app("testing")

    with app.test_request_context("/datasets/download/all?formats=uvl&formats=splot"):
        with (
            patch.object(downloads, "zip_all") as p_zip_all,
            patch(
                "splent_io.splent_feature_dataset.routes.send_file",
                return_value=Response("ok", status=200),
            ),
            patch(
                "splent_io.splent_feature_dataset.routes.os.path.exists",
                return_value=False,
            ),
            patch("splent_io.splent_feature_dataset.routes.shutil.rmtree"),
        ):
            response = dataset_routes.download_all_dataset()

    assert response.status_code == 200
    _, kwargs = p_zip_all.call_args
    assert kwargs["formats"] == ["uvl", "splot"]


# --- flamapyIDE upload API ----------------------------------------------


def test_api_upload_dataset_requires_authentication(test_client):
    test_client.get("/logout", follow_redirects=True)

    response = test_client.post(
        "/api/v1/datasets/upload",
        json={"title": "Imported model", "uvl_content": "features\n    Root"},
    )

    assert response.status_code == 401
    payload = response.get_json()
    assert payload["authenticated"] is False
    assert ("orcid_url" in payload) == ("orcid" in test_client.application.blueprints)


def test_api_upload_dataset_creates_draft_when_authenticated(test_client):
    _login(test_client)
    dataset = MagicMock()
    dataset.id = 77
    dataset.feature_models = [MagicMock()]

    with patch(
        "splent_io.splent_feature_dataset.creation.import_draft",
        return_value=dataset,
    ) as mock_create:
        response = test_client.post(
            "/api/v1/datasets/upload",
            json={
                "title": "Imported model",
                "filename": "editor_model.uvl",
                "description": "Imported from IDE",
                "uvl_content": "features\n    Root",
            },
        )

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["dataset_id"] == 77
    assert payload["feature_models_created"] == 1
    mock_create.assert_called_once()
    test_client.get("/logout", follow_redirects=True)


# --- Edit metadata route -------------------------------------------------


def _test_user_id(test_client):
    with test_client.application.app_context():
        from splent_io.splent_feature_auth.models import User

        return User.query.filter_by(email="test@example.com").first().id


def test_edit_metadata_requires_login(test_client):
    test_client.get("/logout", follow_redirects=True)
    response = test_client.get("/dataset/edit/1")
    assert response.status_code == 302
    assert "/login" in response.headers.get("Location", "")


def test_edit_metadata_forbidden_for_non_owner(test_client):
    _login(test_client)
    with patch.object(
        DataSetService, "get_or_404", return_value=_others_published(999999)
    ):
        response = test_client.get("/dataset/edit/123")
    assert response.status_code == 403
    test_client.get("/logout", follow_redirects=True)


def test_edit_metadata_not_found_returns_404(test_client):
    _login(test_client)
    response = test_client.get("/dataset/edit/999999")
    assert response.status_code == 404
    test_client.get("/logout", follow_redirects=True)


def test_edit_metadata_post_ajax_returns_success(test_client):
    _login(test_client)
    owned = MagicMock(user_id=_test_user_id(test_client))
    with (
        patch.object(DataSetService, "get_or_404", return_value=owned),
        patch.object(
            DatasetCommands,
            "update_metadata",
            return_value={"metadata_synced": True, "sync_deferred": False},
        ),
        patch("splent_io.splent_feature_dataset.routes_edit._announce_update"),
    ):
        response = test_client.post(
            "/dataset/edit/123",
            data={"title": "Edited", "dataset_type": "draft"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
    assert response.status_code == 200
    assert response.get_json()["metadata_synced"] is True
    test_client.get("/logout", follow_redirects=True)


def test_edit_metadata_post_ajax_validation_error_returns_400(test_client):
    _login(test_client)
    owned = MagicMock(user_id=_test_user_id(test_client))
    with (
        patch.object(DataSetService, "get_or_404", return_value=owned),
        patch.object(
            DatasetCommands,
            "update_metadata",
            side_effect=DatasetMetadataValidationError("Invalid ORCID format"),
        ),
    ):
        response = test_client.post(
            "/dataset/edit/123",
            data={"title": "Edited"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
    assert response.status_code == 400
    assert "Invalid ORCID" in response.get_json()["message"]
    test_client.get("/logout", follow_redirects=True)


# --- Replace UVL route ---------------------------------------------------


def test_replace_hubfile_requires_login(test_client):
    test_client.get("/logout", follow_redirects=True)
    response = test_client.post("/dataset/1/hubfile/1/replace")
    assert response.status_code == 302
    assert "/login" in response.headers.get("Location", "")


def test_replace_hubfile_forbidden_for_non_owner(test_client):
    _login(test_client)
    with patch.object(
        DataSetService, "get_or_404", return_value=_others_published(999999)
    ):
        response = test_client.post("/dataset/1/hubfile/1/replace")
    assert response.status_code == 403
    test_client.get("/logout", follow_redirects=True)


def test_replace_hubfile_success(test_client):
    _login(test_client)
    owned = MagicMock(user_id=_test_user_id(test_client))
    with (
        patch.object(DataSetService, "get_or_404", return_value=owned),
        patch.object(
            DatasetCommands, "replace_file", return_value=MagicMock()
        ) as mock_replace,
    ):
        response = test_client.post(
            "/dataset/1/hubfile/9/replace",
            data={"file": (io.BytesIO(b"features\n    Root"), "new.uvl")},
            content_type="multipart/form-data",
        )
    assert response.status_code == 200
    assert "replaced" in response.get_json()["message"].lower()
    mock_replace.assert_called_once()
    test_client.get("/logout", follow_redirects=True)


def test_replace_hubfile_validation_error_returns_400(test_client):
    _login(test_client)
    owned = MagicMock(user_id=_test_user_id(test_client))
    with (
        patch.object(DataSetService, "get_or_404", return_value=owned),
        patch.object(
            DatasetCommands,
            "replace_file",
            side_effect=DatasetMetadataValidationError("A .uvl file is required."),
        ),
    ):
        response = test_client.post(
            "/dataset/1/hubfile/9/replace",
            data={},
            content_type="multipart/form-data",
        )
    assert response.status_code == 400
    assert ".uvl" in response.get_json()["message"]
    test_client.get("/logout", follow_redirects=True)


# --- New version route ---------------------------------------------------


def test_new_version_requires_login(test_client):
    test_client.get("/logout", follow_redirects=True)
    response = test_client.post("/dataset/1/new-version")
    assert response.status_code == 302


def test_new_version_forbidden_for_non_owner(test_client):
    _login(test_client)
    with patch.object(
        DataSetService, "get_or_404", return_value=_others_published(999999)
    ):
        response = test_client.post("/dataset/1/new-version")
    assert response.status_code == 403
    test_client.get("/logout", follow_redirects=True)


def test_new_version_opens_the_version_draft(test_client):
    """It publishes nothing: the version is a draft its owner changes and
    publishes from My datasets (DL-4)."""
    _login(test_client)
    owned = MagicMock(user_id=_test_user_id(test_client), dataset_version=1)
    new_dataset = MagicMock(id=42, dataset_version=2)
    with (
        patch.object(DataSetService, "get_or_404", return_value=owned),
        patch.object(
            LineageService, "open_version", return_value=new_dataset
        ) as opened,
    ):
        response = test_client.post(
            "/dataset/1/new-version", headers={"X-Requested-With": "XMLHttpRequest"}
        )
    assert response.status_code == 200
    body = response.get_json()
    assert body["dataset_id"] == 42
    assert body["version"] == 2
    assert body["edit_url"] == "/dataset/edit/42"
    opened.assert_called_once()
    test_client.get("/logout", follow_redirects=True)


def test_new_version_validation_error_returns_400(test_client):
    _login(test_client)
    owned = MagicMock(user_id=_test_user_id(test_client))
    with (
        patch.object(DataSetService, "get_or_404", return_value=owned),
        patch.object(
            LineageService,
            "open_version",
            side_effect=DatasetMetadataUpdateError(
                "Only published datasets are versioned."
            ),
        ),
    ):
        response = test_client.post(
            "/dataset/1/new-version", headers={"X-Requested-With": "XMLHttpRequest"}
        )
    assert response.status_code == 400
    test_client.get("/logout", follow_redirects=True)


# --- Delete dataset route --------------------------------------------------


def test_delete_dataset_requires_login(test_client):
    test_client.get("/logout", follow_redirects=True)
    response = test_client.post("/dataset/delete/1")
    assert response.status_code == 302
    assert "/login" in response.headers.get("Location", "")


def test_delete_dataset_forbidden_for_non_owner(test_client):
    _login(test_client)
    with patch.object(
        DataSetService, "get_or_404", return_value=_others_published(999999)
    ):
        response = test_client.post("/dataset/delete/123")
    assert response.status_code == 403
    test_client.get("/logout", follow_redirects=True)


def test_delete_dataset_blocked_once_published(test_client):
    # Owner, but the dataset is published: must not touch the service (DL-2).
    _login(test_client)
    owned = MagicMock(user_id=_test_user_id(test_client))
    owned.is_deletable.return_value = False
    with (
        patch.object(DataSetService, "get_or_404", return_value=owned),
        patch.object(DatasetCommands, "delete") as mock_delete,
    ):
        response = test_client.post("/dataset/delete/123", follow_redirects=True)
    mock_delete.assert_not_called()
    assert response.status_code == 200
    assert b"it is published" in response.data
    test_client.get("/logout", follow_redirects=True)


def test_delete_dataset_success_for_a_draft(test_client):
    _login(test_client)
    owned = MagicMock(user_id=_test_user_id(test_client))
    owned.is_deletable.return_value = True
    with (
        patch.object(DataSetService, "get_or_404", return_value=owned),
        patch.object(DatasetCommands, "delete") as mock_delete,
    ):
        response = test_client.post("/dataset/delete/123", follow_redirects=True)
    mock_delete.assert_called_once_with(owned)
    assert response.status_code == 200
    assert b"deleted successfully" in response.data
    test_client.get("/logout", follow_redirects=True)


def test_delete_dataset_handles_service_error(test_client):
    _login(test_client)
    owned = MagicMock(user_id=_test_user_id(test_client))
    owned.is_deletable.return_value = True
    with (
        patch.object(DataSetService, "get_or_404", return_value=owned),
        patch.object(DatasetCommands, "delete", side_effect=Exception("boom")),
    ):
        response = test_client.post("/dataset/delete/123", follow_redirects=True)
    assert response.status_code == 200
    assert b"Error deleting dataset" in response.data
    test_client.get("/logout", follow_redirects=True)


# --- API-key write API ----------------------------------------------------


def _api_token(test_client, scopes, email="test@example.com"):
    """Create a real API key in the database and return its token.

    Runs on the test module's active app context (no nested context): the
    commit ends the shared session's transaction, so the next request sees
    the new key even under MariaDB's REPEATABLE READ isolation.
    """
    from splent_framework.db import db
    from splent_io.splent_feature_apikeys.services import ApiTokenService
    from splent_io.splent_feature_auth.models import User

    user = User.query.filter_by(email=email).first()
    if user is None:
        user = User(email=email, password="test1234")
        db.session.add(user)
        db.session.commit()
    _, token = ApiTokenService().mint(user, "test", scopes)
    return token


def test_api_publish_rejects_missing_api_key(test_client):
    test_client.get("/logout", follow_redirects=True)

    response = test_client.post("/api/v1/datasets/1/publish")

    assert response.status_code == 401


def test_api_publish_rejects_key_without_write_scope(test_client):
    token = _api_token(test_client, ["read_dataset"])

    response = test_client.post(
        "/api/v1/datasets/1/publish", headers={"X-API-Key": token}
    )

    assert response.status_code == 403
    # SPLENT's apikeys words it "Scope not allowed for this token".
    assert "scope" in response.get_json()["error"].lower()


def test_api_publish_forbidden_for_another_users_dataset(test_client):
    token = _api_token(test_client, ["write_dataset"], email="rival@example.com")

    with patch.object(
        DataSetService, "get_by_id", return_value=MagicMock(user_id=424242)
    ):
        response = test_client.post(
            "/api/v1/datasets/1/publish", headers={"X-API-Key": token}
        )

    assert response.status_code == 403
    assert "own" in response.get_json()["error"]


def test_api_publish_not_found_returns_404(test_client):
    token = _api_token(test_client, ["write_dataset"])

    with patch.object(DataSetService, "get_by_id", return_value=None):
        response = test_client.post(
            "/api/v1/datasets/999999/publish", headers={"X-API-Key": token}
        )

    assert response.status_code == 404


def test_api_publish_already_published_returns_400(test_client):
    token = _api_token(test_client, ["write_dataset"])
    owned = MagicMock(user_id=_test_user_id(test_client))
    owned.ds_meta_data.dataset_doi = "10.1234/already"

    with patch.object(DataSetService, "get_by_id", return_value=owned):
        response = test_client.post(
            "/api/v1/datasets/1/publish", headers={"X-API-Key": token}
        )

    assert response.status_code == 400
    assert "already" in response.get_json()["error"].lower()


def test_api_upload_rejects_key_without_write_scope(test_client):
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["read_dataset"])

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        json={"title": "Model", "uvl_content": "features\n    Root"},
    )

    assert response.status_code == 403


def test_api_upload_with_key_rejects_invalid_uvl(test_client):
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        json={"title": "Broken model", "uvl_content": "this is not a uvl model {{{"},
    )

    assert response.status_code == 400
    assert "error" in response.get_json()
    assert response.get_json()["error"]


def test_api_upload_session_path_skips_uvl_validation(test_client):
    # flamapyIDE uploads through the session cookie and must keep its current
    # behaviour: no synchronous flamapy check on that path.
    _login(test_client)
    dataset = MagicMock()
    dataset.id = 88

    dataset.feature_models = [MagicMock()]

    with (
        patch(
            "splent_io.splent_feature_dataset.creation.import_draft",
            return_value=dataset,
        ),
        patch.object(_flamapy(), "check_uvl") as mock_check,
    ):
        response = test_client.post(
            "/api/v1/datasets/upload",
            json={"title": "IDE model", "uvl_content": "this is not a uvl model {{{"},
        )

    assert response.status_code == 201
    mock_check.assert_not_called()
    test_client.get("/logout", follow_redirects=True)


def test_api_upload_multipart_happy_path(test_client):
    # The CLI sends multipart/form-data (title/description fields plus a
    # uvl_file part); this pins that contract end to end: a real draft is
    # created and its stored content matches the uploaded bytes.
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])
    uvl_bytes = b"features\n    Root"

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        data={
            "title": "CLI multipart model",
            "description": "Uploaded through the multipart contract.",
            "uvl_file": (io.BytesIO(uvl_bytes), "cli_model.uvl"),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 201
    dataset_id = response.get_json()["dataset_id"]
    dataset = DataSetService().get_by_id(dataset_id)
    assert dataset.ds_meta_data.title == "CLI multipart model"
    assert (
        dataset.ds_meta_data.description == "Uploaded through the multipart contract."
    )
    hubfiles = dataset.files()
    assert [hubfile.name for hubfile in hubfiles] == ["cli_model.uvl"]
    with open(hubfiles[0].get_full_path(), "rb") as stored:
        assert stored.read() == uvl_bytes


def test_api_upload_multipart_rejects_invalid_uvl(test_client):
    # Same multipart contract, invalid model: proves the synchronous flamapy
    # check also runs on the file-upload path, not only on json uvl_content.
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        data={
            "title": "Broken multipart model",
            "description": "Should be rejected by flamapy.",
            "uvl_file": (io.BytesIO(b"this is not a uvl model {{{"), "broken.uvl"),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    assert response.get_json()["error"]


def test_api_upload_rejects_a_key_whose_account_was_deactivated(test_client):
    # An administrator deactivating an account has to stop its API keys too.
    # write_dataset mints permanent public DOIs, so a key that outlives its
    # account keeps that power with nobody accountable for it.
    from splent_framework.db import db
    from splent_io.splent_feature_auth.models import User

    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"], email="deactivated@example.com")

    user = User.query.filter_by(email="deactivated@example.com").first()
    user.active = False
    db.session.commit()

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        json={
            "title": "Model from a dead account",
            "uvl_content": "features\n    Root",
        },
    )

    assert response.status_code == 403

    user.active = True
    db.session.commit()


@pytest.mark.parametrize("orcid", [12345, 1.5, ["0000-0002-1825-0097"], {"id": "x"}])
def test_api_upload_rejects_a_non_string_orcid_with_400(test_client, orcid):
    # JSON allows any type here. The normalizer assumed a string and raised
    # AttributeError, which the route does not catch, so a malformed author
    # payload surfaced as a 500 instead of the documented 400.
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        json={
            "title": "Model with a bad author",
            "uvl_content": "features\n    Root",
            "authors": [{"name": "A", "orcid": orcid}],
        },
    )

    assert response.status_code == 400
    assert "ORCID" in response.get_json()["error"]


def test_api_upload_rejects_oversized_uvl(test_client):
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])
    oversized = b"a" * (1024 * 1024 + 1)

    with patch.object(_flamapy(), "check_uvl") as mock_check:
        response = test_client.post(
            "/api/v1/datasets/upload",
            headers={"X-API-Key": token},
            data={
                "title": "Huge model",
                "uvl_file": (io.BytesIO(oversized), "huge.uvl"),
            },
            content_type="multipart/form-data",
        )

    assert response.status_code == 413
    assert "too large" in response.get_json()["error"]
    mock_check.assert_not_called()


def test_api_new_version_rejects_key_without_write_scope(test_client):
    token = _api_token(test_client, ["read_dataset"])

    response = test_client.post(
        "/api/v1/datasets/1/new-version", headers={"X-API-Key": token}
    )

    assert response.status_code == 403


def test_api_new_version_forbidden_for_another_users_dataset(test_client):
    token = _api_token(test_client, ["write_dataset"], email="rival@example.com")

    with patch.object(
        DataSetService, "get_by_id", return_value=MagicMock(user_id=424242)
    ):
        response = test_client.post(
            "/api/v1/datasets/1/new-version", headers={"X-API-Key": token}
        )

    assert response.status_code == 403


def test_api_new_version_without_file_returns_400(test_client):
    token = _api_token(test_client, ["write_dataset"])
    owned = MagicMock(user_id=_test_user_id(test_client))

    with patch.object(DataSetService, "get_by_id", return_value=owned):
        response = test_client.post(
            "/api/v1/datasets/1/new-version",
            headers={"X-API-Key": token},
            data={},
            content_type="multipart/form-data",
        )

    assert response.status_code == 400
    assert ".uvl" in response.get_json()["error"]


def test_api_new_version_success_returns_doi_and_files(test_client):
    token = _api_token(test_client, ["write_dataset"])
    owned = MagicMock(user_id=_test_user_id(test_client))
    new_dataset = _published_version(43, "10.5072/zenodo.1000")
    hubfile = MagicMock()
    hubfile.name = "v2.uvl"
    new_dataset.files.return_value = [hubfile]

    with (
        patch.object(DataSetService, "get_by_id", return_value=owned),
        patch.object(LineageService, "new_version", return_value=new_dataset),
    ):
        response = test_client.post(
            "/api/v1/datasets/1/new-version",
            headers={"X-API-Key": token},
            data={"file": (io.BytesIO(b"features\n    Root"), "v2.uvl")},
            content_type="multipart/form-data",
        )

    assert response.status_code == 200
    body = response.get_json()
    assert body["doi"] == "10.5072/zenodo.1000"
    assert body["version"] == 2
    assert body["files"][0]["name"] == "v2.uvl"
    assert body["files"][0]["raw_url"].endswith(
        "/doi/10.5072/zenodo.1000/files/raw/v2.uvl/"
    )


def test_api_new_version_with_key_rejects_invalid_uvl(test_client):
    # Mirror of test_api_upload_with_key_rejects_invalid_uvl: the replacement
    # UVL must go through the synchronous flamapy check before any Zenodo call.
    _flamapy()  # the check is the UVL layer's: skipped without it
    token = _api_token(test_client, ["write_dataset"])
    owned = MagicMock(user_id=_test_user_id(test_client))

    with (
        patch.object(DataSetService, "get_by_id", return_value=owned),
        patch.object(LineageService, "new_version") as mock_create,
    ):
        response = test_client.post(
            "/api/v1/datasets/1/new-version",
            headers={"X-API-Key": token},
            data={"file": (io.BytesIO(b"this is not a uvl model {{{"), "broken.uvl")},
            content_type="multipart/form-data",
        )

    assert response.status_code == 400
    assert response.get_json()["error"]
    mock_create.assert_not_called()


def test_api_new_version_rejects_non_utf8_file(test_client):
    token = _api_token(test_client, ["write_dataset"])
    owned = MagicMock(user_id=_test_user_id(test_client))

    with (
        patch.object(DataSetService, "get_by_id", return_value=owned),
        patch.object(LineageService, "new_version") as mock_create,
    ):
        response = test_client.post(
            "/api/v1/datasets/1/new-version",
            headers={"X-API-Key": token},
            data={"file": (io.BytesIO(b"\xff\xfe\x00garbage"), "binary.uvl")},
            content_type="multipart/form-data",
        )

    assert response.status_code == 400
    assert "UTF-8" in response.get_json()["error"]
    mock_create.assert_not_called()


def test_api_new_version_rejects_oversized_uvl(test_client):
    token = _api_token(test_client, ["write_dataset"])
    owned = MagicMock(user_id=_test_user_id(test_client))
    oversized = b"a" * (1024 * 1024 + 1)

    with (
        patch.object(DataSetService, "get_by_id", return_value=owned),
        patch.object(LineageService, "new_version") as mock_create,
        patch.object(_flamapy(), "check_uvl") as mock_check,
    ):
        response = test_client.post(
            "/api/v1/datasets/1/new-version",
            headers={"X-API-Key": token},
            data={"file": (io.BytesIO(oversized), "huge.uvl")},
            content_type="multipart/form-data",
        )

    assert response.status_code == 413
    assert "too large" in response.get_json()["error"]
    mock_check.assert_not_called()
    mock_create.assert_not_called()


def _published_version(dataset_id, doi, version=2):
    """A new version as create_new_version answers it once published."""
    new_dataset = MagicMock(id=dataset_id, dataset_version=version)
    new_dataset.ds_meta_data.dataset_doi = doi
    new_dataset.ds_meta_data.dataset_concept_doi = "10.5072/zenodo.999"
    new_dataset.is_published.return_value = True
    new_dataset.get_pid.return_value = doi
    new_dataset.has_doi.return_value = True
    new_dataset.pid_scheme = "doi"
    new_dataset.provider = "zenodo"
    new_dataset.landing_url.return_value = f"http://localhost/doi/{doi}/"
    new_dataset.files.return_value = []
    return new_dataset


def test_api_new_version_still_publishing_is_a_503_never_a_4xx(test_client):
    # D5 (a): past the wait the record may be minted any moment, and a 4xx
    # reads as "nothing was minted, send it again" to the marketplace.
    token = _api_token(test_client, ["write_dataset"])
    owned = MagicMock(user_id=_test_user_id(test_client))
    new_dataset = _published_version(44, None, version=3)
    new_dataset.is_published.return_value = False

    with (
        patch.object(DataSetService, "get_by_id", return_value=owned),
        patch.object(LineageService, "new_version", return_value=new_dataset),
    ):
        response = test_client.post(
            "/api/v1/datasets/1/new-version",
            headers={"X-API-Key": token},
            data={"file": (io.BytesIO(b"features\n    Root"), "v3.uvl")},
            content_type="multipart/form-data",
        )

    assert response.status_code == 503
    assert response.get_json()["code"] == "publication_pending"
    assert response.get_json()["dataset_id"] == 44
    assert response.headers["Retry-After"]


# --- API delete dataset ----------------------------------------------------


@contextmanager
def _looked_up(dataset):
    """``dataset`` for every lookup of the API's delete: dataset's own looks
    it up with get_or_404, dataset_api's with get_by_id."""
    with (
        patch.object(DataSetService, "get_or_404", return_value=dataset),
        patch.object(DataSetService, "get_by_id", return_value=dataset),
    ):
        yield


def test_api_delete_dataset_rejects_missing_api_key(test_client):
    test_client.get("/logout", follow_redirects=True)

    response = test_client.delete("/api/v1/datasets/1")

    assert response.status_code == 401


def test_api_delete_dataset_forbidden_for_another_users_dataset(test_client):
    token = _api_token(test_client, ["write_dataset"], email="rival-delete@example.com")

    with _looked_up(_others_published(424242)):
        response = test_client.delete(
            "/api/v1/datasets/1", headers={"X-API-Key": token}
        )

    assert response.status_code == 403
    assert "own" in response.get_json()["error"]


def test_api_delete_dataset_blocked_once_published(test_client):
    # Owner, but the dataset is published: must not touch the service (DL-2).
    token = _api_token(test_client, ["write_dataset"])
    owned = MagicMock(user_id=_test_user_id(test_client))
    owned.is_deletable.return_value = False

    with (
        _looked_up(owned),
        patch.object(DatasetCommands, "delete") as mock_delete,
    ):
        response = test_client.delete(
            "/api/v1/datasets/1", headers={"X-API-Key": token}
        )

    mock_delete.assert_not_called()
    assert response.status_code == 403
    assert "published" in response.get_json()["error"]


def test_api_delete_dataset_success_for_a_draft(test_client):
    token = _api_token(test_client, ["write_dataset"])
    owned = MagicMock(user_id=_test_user_id(test_client))
    owned.is_deletable.return_value = True

    with (
        _looked_up(owned),
        patch.object(DatasetCommands, "delete") as mock_delete,
    ):
        response = test_client.delete(
            "/api/v1/datasets/1", headers={"X-API-Key": token}
        )

    mock_delete.assert_called_once_with(owned)
    assert response.status_code == 200
    assert "deleted" in response.get_json()["message"].lower()


def test_api_delete_dataset_handles_service_error(test_client):
    token = _api_token(test_client, ["write_dataset"])
    owned = MagicMock(user_id=_test_user_id(test_client))
    owned.is_deletable.return_value = True

    with (
        _looked_up(owned),
        patch.object(DatasetCommands, "delete", side_effect=Exception("boom")),
    ):
        response = test_client.delete(
            "/api/v1/datasets/1", headers={"X-API-Key": token}
        )

    assert response.status_code == 500
    assert "boom" in response.get_json()["error"]


def test_api_dataset_by_doi_requires_read_scope(test_client):
    token = _api_token(test_client, ["write_dataset"])

    response = test_client.get(
        "/api/v1/datasets/doi/10.1234/whatever", headers={"X-API-Key": token}
    )

    assert response.status_code == 403


def test_api_dataset_by_doi_not_found_returns_404(test_client):
    token = _api_token(test_client, ["read_dataset"])

    response = test_client.get(
        "/api/v1/datasets/doi/10.9999/does-not-exist", headers={"X-API-Key": token}
    )

    assert response.status_code == 404


def test_api_upload_publish_lookup_happy_path(test_client, provider):
    # Full API-key flow with the provider in memory (tests/providers.py): a
    # real draft is created on disk and in the DB, published through the
    # real orchestration (publishing.py), then looked up by DOI.
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["read_dataset", "write_dataset"])

    upload = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        json={
            "title": "API model",
            "filename": "api_model.uvl",
            "uvl_content": "features\n    Root",
        },
    )
    assert upload.status_code == 201
    dataset_id = upload.get_json()["dataset_id"]

    publish = test_client.post(
        f"/api/v1/datasets/{dataset_id}/publish", headers={"X-API-Key": token}
    )

    assert publish.status_code == 200
    body = publish.get_json()
    [record_id] = provider.records
    doi = provider.pid_of(record_id)
    concept = f"10.5072/fake.concept.{record_id}"
    assert body["doi"] == doi
    assert body["concept_doi"] == concept
    assert body["deposition_id"] == int(record_id)
    assert body["files"][0]["name"] == "api_model.uvl"
    assert body["files"][0]["raw_url"].endswith(f"/doi/{doi}/files/raw/api_model.uvl/")

    lookup = test_client.get(
        f"/api/v1/datasets/doi/{doi}", headers={"X-API-Key": token}
    )
    assert lookup.status_code == 200
    found = lookup.get_json()
    assert found["dataset_id"] == dataset_id
    assert found["title"] == "API model"
    assert found["files"][0]["name"] == "api_model.uvl"
    assert found["files"][0]["raw_url"].endswith(f"/doi/{doi}/files/raw/api_model.uvl/")
    # Lineage discovery: a single published dataset is its own latest version.
    assert found["concept_doi"] == concept
    assert found["version"] == 1
    assert found["is_latest"] is True
    assert found["latest"] == {"dataset_id": dataset_id, "version": 1, "doi": doi}


# --- Compiled asset serving (nested paths) -------------------------------
# dist/ holds webpack build artifacts (git-ignored, not built in CI), so these
# probe the route with a temporary nested tree instead of a real build.


def test_dist_asset_borrows_a_missing_bundle_from_the_working_copy(
    test_client, tmp_path, monkeypatch
):
    # A pinned feature is a clone of its tag, which has no bundle (git ignores
    # it), and the dev product serves the working copy's, as the blueprint's
    # asset route does for hubfile's.
    from splent_io.splent_feature_dataset import dataset_bp

    pinned = tmp_path / "pinned" / "splent_io" / "splent_feature_dataset"
    (pinned / "assets" / "dist").mkdir(parents=True)
    working = tmp_path / "workspace" / "splent_feature_dataset" / "src" / "splent_io"
    dist = working / "splent_feature_dataset" / "assets" / "dist"
    dist.mkdir(parents=True)
    (dist / "dataset.bundle.js").write_text("// the working copy's")
    monkeypatch.setattr(
        dataset_routes_edit, "_DATASET_ASSETS_DIR", str(pinned / "assets")
    )
    monkeypatch.setattr(dataset_bp, "feature_code_path", str(pinned))
    monkeypatch.setenv("WORKING_DIR", str(tmp_path / "workspace"))

    response = test_client.get("/dataset/dist/dataset.bundle.js")

    assert response.status_code == 200
    assert response.get_data(as_text=True) == "// the working copy's"
    assert "javascript" in response.headers["Content-Type"]


def test_dist_asset_keeps_the_source_maps_back(test_client, tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "dataset.bundle.js.map").write_text("{}")
    monkeypatch.setattr(dataset_routes_edit, "_DATASET_ASSETS_DIR", str(tmp_path))

    response = test_client.get("/dataset/dist/dataset.bundle.js.map")

    assert response.status_code == 404


def test_dist_asset_serves_nested_js(test_client, tmp_path, monkeypatch):
    # BaseBlueprint's single-segment asset route 404s on nested paths; dist_asset
    # serves them, a chunk webpack writes in a folder of its own included.
    nested = tmp_path / "dist" / "models" / "dom"
    nested.mkdir(parents=True)
    (nested / "model.js").write_text("// probe")
    monkeypatch.setattr(dataset_routes_edit, "_DATASET_ASSETS_DIR", str(tmp_path))

    response = test_client.get("/dataset/dist/models/dom/model.js")

    assert response.status_code == 200
    assert "javascript" in response.headers["Content-Type"]


def test_dist_asset_pins_css_mimetype(test_client, tmp_path, monkeypatch):
    nested = tmp_path / "dist" / "styles"
    nested.mkdir(parents=True)
    (nested / "form.css").write_text("body{}")
    monkeypatch.setattr(dataset_routes_edit, "_DATASET_ASSETS_DIR", str(tmp_path))

    response = test_client.get("/dataset/dist/styles/form.css")

    assert response.status_code == 200
    assert "text/css" in response.headers["Content-Type"]


# --- Version lineage API --------------------------------------------------


def _seed_lineage(email, concept_doi, doi_prefix, versions=2, user_id=None):
    """Create a real published lineage in the database, oldest first."""
    from splent_io.splent_feature_auth.models import User
    from splent_io.splent_feature_auth.repositories import UserRepository
    from splent_io.splent_feature_dataset.models import PublicationType
    from splent_io.splent_feature_dataset.repositories import (
        DataSetRepository,
        DSMetaDataRepository,
    )

    if user_id is None:
        user = User.query.filter_by(email=email).first()
        if user is None:
            user = UserRepository().create(email=email, password="pw-123456")
        user_id = user.id

    created = []
    origin_id = None
    for version in range(1, versions + 1):
        meta = DSMetaDataRepository().create(
            title=f"Lineage v{version}",
            description="d",
            publication_type=PublicationType.BOOK,
            dataset_doi=f"{doi_prefix}.{version}",
            dataset_concept_doi=concept_doi,
            deposition_id=version,
            tags="",
        )
        dataset = DataSetRepository().create(
            user_id=user_id,
            ds_meta_data_id=meta.id,
            dataset_version=version,
            dataset_origin_id=origin_id,
        )
        created.append(dataset)
        origin_id = dataset.id
    return created


def test_unsynchronized_view_exposes_the_folder_of_each_file(test_client):
    from splent_io.splent_feature_dataset.models import PublicationType
    from splent_io.splent_feature_dataset.repositories import (
        DataSetRepository,
        DSMetaDataRepository,
    )

    FeatureModelRepository = uvl_layer(
        "repositories", "featuremodel.repositories"
    ).FeatureModelRepository
    HubfileRepository = upper("hubfile.repositories").HubfileRepository

    _login(test_client)
    user_id = _test_user_id(test_client)

    meta = DSMetaDataRepository().create(
        title="Folders draft",
        description="d",
        publication_type=PublicationType.BOOK,
        tags="",
    )
    dataset = DataSetRepository().create(user_id=user_id, ds_meta_data_id=meta.id)
    fm = FeatureModelRepository().create(dataset_id=dataset.id)
    HubfileRepository().create(
        feature_model_id=fm.id,
        dataset_id=dataset.id,
        name="top.uvl",
        directory_path="",
        size=1,
        checksum="a",
    )
    HubfileRepository().create(
        feature_model_id=fm.id,
        dataset_id=dataset.id,
        name="login.uvl",
        directory_path="subsystems/auth",
        size=1,
        checksum="b",
    )

    response = test_client.get(f"/datasets/unsynchronized/{dataset.id}/")

    assert response.status_code == 200
    body = response.data.decode()
    # the file-tree container and its data are on the page
    assert 'id="file-tree"' in body
    assert "renderFileTree" in body
    assert '"subsystems/auth"' in body  # directoryPath on the model object
    assert "subsystems/auth/login.uvl" in body  # relativePath
    test_client.get("/logout", follow_redirects=True)


def test_api_dataset_versions_returns_the_whole_lineage(test_client):
    token = _api_token(test_client, ["read_dataset"])
    v1, v2 = _seed_lineage(
        "versions@example.com", "10.5072/zenodo.7000", "10.5072/zenodo.700"
    )

    response = test_client.get(
        f"/api/v1/datasets/{v1.id}/versions", headers={"X-API-Key": token}
    )

    assert response.status_code == 200
    body = response.get_json()
    assert body["dataset_id"] == v1.id
    assert body["concept_doi"] == "10.5072/zenodo.7000"
    assert body["total_versions"] == 2
    assert body["latest"] == {
        "dataset_id": v2.id,
        "version": 2,
        "doi": "10.5072/zenodo.700.2",
    }
    assert [entry["dataset_id"] for entry in body["versions"]] == [v1.id, v2.id]
    assert [entry["version"] for entry in body["versions"]] == [1, 2]
    assert [entry["is_latest"] for entry in body["versions"]] == [False, True]
    assert all(entry["publication_date"] for entry in body["versions"])


def test_api_dataset_versions_requires_read_scope(test_client):
    token = _api_token(test_client, ["write_dataset"])

    response = test_client.get(
        "/api/v1/datasets/1/versions", headers={"X-API-Key": token}
    )

    assert response.status_code == 403


def test_api_dataset_versions_requires_an_api_key(test_client):
    """While this feature serves v1. dataset_api answers a caller without a
    token what anyone may read (AP-4): no dataset 1, a 404."""
    from splent_io.splent_feature_dataset import serves_api_v1

    test_client.get("/logout", follow_redirects=True)

    with test_client.application.app_context():
        expected = 401 if serves_api_v1() else 404
    assert test_client.get("/api/v1/datasets/1/versions").status_code == expected


def test_api_dataset_versions_not_found_returns_404(test_client):
    token = _api_token(test_client, ["read_dataset"])

    response = test_client.get(
        "/api/v1/datasets/999999/versions", headers={"X-API-Key": token}
    )

    assert response.status_code == 404
    assert response.get_json()["error"] == "Dataset not found"


def test_api_lineage_by_concept_doi_resolves_the_latest_version(test_client):
    token = _api_token(test_client, ["read_dataset"])
    v1, v2 = _seed_lineage(
        "concept-api@example.com", "10.5072/zenodo.7100", "10.5072/zenodo.710"
    )

    response = test_client.get(
        "/api/v1/datasets/concept-doi/10.5072/zenodo.7100", headers={"X-API-Key": token}
    )

    assert response.status_code == 200
    body = response.get_json()
    assert body["concept_doi"] == "10.5072/zenodo.7100"
    assert body["latest"]["dataset_id"] == v2.id
    assert [entry["dataset_id"] for entry in body["versions"]] == [v1.id, v2.id]


def test_api_lineage_by_concept_doi_not_found_returns_404(test_client):
    token = _api_token(test_client, ["read_dataset"])

    response = test_client.get(
        "/api/v1/datasets/concept-doi/10.5072/zenodo.404", headers={"X-API-Key": token}
    )

    assert response.status_code == 404


def test_api_lineage_by_concept_doi_requires_read_scope(test_client):
    token = _api_token(test_client, ["write_dataset"])

    response = test_client.get(
        "/api/v1/datasets/concept-doi/10.5072/zenodo.1", headers={"X-API-Key": token}
    )

    assert response.status_code == 403


def test_api_dataset_by_doi_exposes_the_newer_version(test_client):
    # A client holding an old DOI must be able to discover the newest version.
    token = _api_token(test_client, ["read_dataset"])
    v1, v2 = _seed_lineage(
        "old-doi@example.com", "10.5072/zenodo.7200", "10.5072/zenodo.720"
    )

    response = test_client.get(
        "/api/v1/datasets/doi/10.5072/zenodo.720.1", headers={"X-API-Key": token}
    )

    assert response.status_code == 200
    body = response.get_json()
    # Existing keys keep working.
    assert body["dataset_id"] == v1.id
    assert body["doi"] == "10.5072/zenodo.720.1"
    assert body["title"] == "Lineage v1"
    assert "files" in body
    # Lineage discovery.
    assert body["concept_doi"] == "10.5072/zenodo.7200"
    assert body["version"] == 1
    assert body["total_versions"] == 2
    assert body["is_latest"] is False
    assert body["latest"] == {
        "dataset_id": v2.id,
        "version": 2,
        "doi": "10.5072/zenodo.720.2",
    }
    assert body["versions_url"].endswith(f"/api/v1/datasets/{v1.id}/versions")


# --- Ownership transfer ---------------------------------------------------


def test_api_transfer_requires_an_api_key(test_client):
    test_client.get("/logout", follow_redirects=True)

    assert test_client.post("/api/v1/datasets/1/transfer").status_code == 401


def test_api_transfer_requires_write_scope(test_client):
    token = _api_token(test_client, ["read_dataset"])

    response = test_client.post(
        "/api/v1/datasets/1/transfer", headers={"X-API-Key": token}
    )

    assert response.status_code == 403


def test_api_transfer_not_found_returns_404(test_client):
    token = _api_token(test_client, ["write_dataset"])

    with patch.object(DataSetService, "get_by_id", return_value=None):
        response = test_client.post(
            "/api/v1/datasets/999999/transfer", headers={"X-API-Key": token}
        )

    assert response.status_code == 404


def test_api_transfer_forbidden_for_another_users_dataset(test_client):
    token = _api_token(test_client, ["write_dataset"], email="rival@example.com")

    with patch.object(
        DataSetService, "get_by_id", return_value=MagicMock(user_id=424242)
    ):
        response = test_client.post(
            "/api/v1/datasets/1/transfer",
            headers={"X-API-Key": token},
            json={"user_id": 1},
        )

    assert response.status_code == 403
    assert "own" in response.get_json()["error"]


def test_api_transfer_without_target_returns_400(test_client):
    token = _api_token(test_client, ["write_dataset"])
    owned = MagicMock(user_id=_test_user_id(test_client))

    with patch.object(DataSetService, "get_by_id", return_value=owned):
        response = test_client.post(
            "/api/v1/datasets/1/transfer", headers={"X-API-Key": token}, json={}
        )

    assert response.status_code == 400
    assert "target account is required" in response.get_json()["error"]


def test_api_transfer_unknown_target_returns_404(test_client):
    token = _api_token(test_client, ["write_dataset"])
    owned = MagicMock(user_id=_test_user_id(test_client))

    with patch.object(DataSetService, "get_by_id", return_value=owned):
        response = test_client.post(
            "/api/v1/datasets/1/transfer",
            headers={"X-API-Key": token},
            json={"email": "nobody@example.com"},
        )

    assert response.status_code == 404
    assert response.get_json()["error"] == "Target account not found"


def test_api_transfer_to_the_current_owner_returns_400(test_client):
    token = _api_token(test_client, ["write_dataset"])
    owner_id = _test_user_id(test_client)
    (dataset,) = _seed_lineage(
        "transfer-noop@example.com",
        "10.5072/zenodo.7300",
        "10.5072/zenodo.730",
        versions=1,
        user_id=owner_id,
    )

    response = test_client.post(
        f"/api/v1/datasets/{dataset.id}/transfer",
        headers={"X-API-Key": token},
        json={"user_id": owner_id},
    )

    assert response.status_code == 400
    assert "already belongs" in response.get_json()["error"]


def test_api_transfer_offers_the_lineage_and_moves_it_only_once_accepted(
    test_client, tmp_path, monkeypatch
):
    # Nothing moves on the sender's word alone: a published dataset carries a
    # permanent DOI and shows up in its owner's public listings, so the
    # receiving account has to say yes. Once it does, the whole lineage travels
    # together; a half-moved lineage would be unversionable by both accounts.
    from splent_io.splent_feature_auth.repositories import UserRepository

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    token = _api_token(test_client, ["write_dataset"])
    owner_id = _test_user_id(test_client)
    v1, v2 = _seed_lineage(
        "transfer-api@example.com",
        "10.5072/zenodo.7400",
        "10.5072/zenodo.740",
        user_id=owner_id,
    )
    service_account = UserRepository().create(
        email="service-account@example.com", password="pw-123456"
    )

    with patch("splent_io.splent_feature_mail.services.MailService.send"):
        response = test_client.post(
            f"/api/v1/datasets/{v1.id}/transfer",
            headers={"X-API-Key": token},
            json={"email": "service-account@example.com"},
        )

    assert response.status_code == 202
    body = response.get_json()
    assert body["status"] == "pending"
    assert body["to_user_id"] == service_account.id
    assert body["lineage_dataset_ids"] == [v1.id, v2.id]
    # Still the sender's until the offer is answered.
    assert v1.user_id == owner_id
    assert v2.user_id == owner_id

    # The sender cannot accept on the recipient's behalf.
    refused = test_client.post(
        f"/api/v1/datasets/transfers/{body['transfer_id']}/accept",
        headers={"X-API-Key": token},
    )
    assert refused.status_code == 403
    assert v1.user_id == owner_id

    recipient_token = _api_token(
        test_client, ["write_dataset"], email="service-account@example.com"
    )
    with patch("splent_io.splent_feature_mail.services.MailService.send"):
        accepted = test_client.post(
            f"/api/v1/datasets/transfers/{body['transfer_id']}/accept",
            headers={"X-API-Key": recipient_token},
        )

    assert accepted.status_code == 200
    accepted_body = accepted.get_json()
    assert accepted_body["status"] == "accepted"
    assert accepted_body["previous_owner_id"] == owner_id
    assert accepted_body["new_owner_id"] == service_account.id
    assert accepted_body["transferred_dataset_ids"] == [v1.id, v2.id]
    assert v1.user_id == service_account.id
    assert v2.user_id == service_account.id

    # The previous owner can no longer version it; the new owner is in charge.
    denied = test_client.post(
        f"/api/v1/datasets/{v2.id}/new-version",
        headers={"X-API-Key": token},
        data={"file": (io.BytesIO(b"features\n    Root"), "v3.uvl")},
        content_type="multipart/form-data",
    )
    assert denied.status_code == 403


def test_api_transfer_can_be_declined_and_the_dataset_stays_put(
    test_client, tmp_path, monkeypatch
):
    from splent_io.splent_feature_auth.repositories import UserRepository

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    token = _api_token(test_client, ["write_dataset"])
    owner_id = _test_user_id(test_client)
    (dataset,) = _seed_lineage(
        "transfer-declined@example.com",
        "10.5072/zenodo.7600",
        "10.5072/zenodo.760",
        versions=1,
        user_id=owner_id,
    )
    UserRepository().create(email="declining-account@example.com", password="pw-123456")

    with patch("splent_io.splent_feature_mail.services.MailService.send"):
        offer = test_client.post(
            f"/api/v1/datasets/{dataset.id}/transfer",
            headers={"X-API-Key": token},
            json={"email": "declining-account@example.com"},
        )
        transfer_id = offer.get_json()["transfer_id"]
        recipient_token = _api_token(
            test_client, ["write_dataset"], email="declining-account@example.com"
        )
        declined = test_client.post(
            f"/api/v1/datasets/transfers/{transfer_id}/decline",
            headers={"X-API-Key": recipient_token},
        )

    assert declined.status_code == 200
    assert declined.get_json()["status"] == "declined"
    assert dataset.user_id == owner_id

    read_token = _api_token(test_client, ["read_dataset"])
    listed = test_client.get(
        "/api/v1/datasets/transfers", headers={"X-API-Key": read_token}
    )
    assert listed.status_code == 200
    outgoing = {
        entry["transfer_id"]: entry["status"] for entry in listed.get_json()["outgoing"]
    }
    assert outgoing[transfer_id] == "declined"


@pytest.mark.parametrize("bad_user_id", [True, 1.9])
def test_api_transfer_rejects_a_user_id_that_is_not_a_whole_number(
    test_client, bad_user_id
):
    # int(True) is 1 and int(1.9) is 1, so a permissive cast would offer the
    # dataset to whichever account holds id 1.
    token = _api_token(test_client, ["write_dataset"])
    owner_id = _test_user_id(test_client)
    (dataset,) = _seed_lineage(
        f"transfer-coerce-{str(bad_user_id).lower()}@example.com",
        "10.5072/zenodo.7700",
        f"10.5072/zenodo.77{int(bad_user_id)}",
        versions=1,
        user_id=owner_id,
    )

    response = test_client.post(
        f"/api/v1/datasets/{dataset.id}/transfer",
        headers={"X-API-Key": token},
        json={"user_id": bad_user_id},
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "user_id must be an integer."
    assert dataset.user_id == owner_id


def test_api_versions_reports_every_branch_of_a_split_lineage(test_client):
    # Legacy rows can hold two children of the same node. A client asking for
    # the newest version must not be handed a sibling while a published
    # version is missing from the listing entirely.
    from splent_io.splent_feature_dataset.models import PublicationType
    from splent_io.splent_feature_dataset.repositories import (
        DataSetRepository,
        DSMetaDataRepository,
    )

    token = _api_token(test_client, ["read_dataset"])
    owner_id = _test_user_id(test_client)
    (v1,) = _seed_lineage(
        "branched-api@example.com",
        "10.5072/zenodo.7800",
        "10.5072/zenodo.780",
        versions=1,
        user_id=owner_id,
    )

    def branch(doi):
        meta = DSMetaDataRepository().create(
            title="branch",
            description="d",
            publication_type=PublicationType.BOOK,
            dataset_doi=doi,
            dataset_concept_doi="10.5072/zenodo.7800",
            deposition_id=2,
            tags="",
        )
        return DataSetRepository().create(
            user_id=owner_id,
            ds_meta_data_id=meta.id,
            dataset_version=2,
            dataset_origin_id=v1.id,
        )

    branch_a = branch("10.5072/zenodo.780.2a")
    branch_b = branch("10.5072/zenodo.780.2b")

    response = test_client.get(
        f"/api/v1/datasets/{branch_b.id}/versions", headers={"X-API-Key": token}
    )

    assert response.status_code == 200
    body = response.get_json()
    assert body["total_versions"] == 3
    assert [entry["dataset_id"] for entry in body["versions"]] == [
        v1.id,
        branch_a.id,
        branch_b.id,
    ]
    assert body["latest"]["dataset_id"] == branch_b.id

    # And the DOI of the newest branch resolves to itself, not to a sibling.
    by_doi = test_client.get(
        "/api/v1/datasets/doi/10.5072/zenodo.780.2b", headers={"X-API-Key": token}
    )
    assert by_doi.status_code == 200
    assert by_doi.get_json()["is_latest"] is True


# --- Optional authors on the upload API -----------------------------------


def _link_orcid(orcid_id, email):
    """Register an ORCID as belonging to an account of this hub.

    Mirrors what the ORCID sign-in leaves behind once a researcher has signed
    in here at least once: since orcid 0.2 the iD is the account's ORCID
    identity in identities' external_identity, and orcid keeps no table.
    """
    from splent_framework.db import db
    from splent_io.splent_feature_auth.models import User

    needs("identities")
    ExternalIdentity = upper("identities.models").ExternalIdentity
    UserProfile = upper("profile.models").UserProfile

    user = User.query.filter_by(email=email).first()
    if user is None:
        user = User(email=email, password="test1234")
        db.session.add(user)
        db.session.commit()
    profile = UserProfile.query.filter_by(user_id=user.id).first()
    if profile is None:
        profile = UserProfile(user_id=user.id, name="Ada", surname="Lovelace")
        db.session.add(profile)
        db.session.commit()
    linked = ExternalIdentity.query.filter_by(
        provider="orcid", provider_id=orcid_id
    ).first()
    if linked is None:
        db.session.add(
            ExternalIdentity(user_id=user.id, provider="orcid", provider_id=orcid_id)
        )
        db.session.commit()
    return user


def test_api_upload_credits_the_authors_it_is_given(test_client):
    # The marketplace publishes with its own key while crediting the developer.
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])
    _link_orcid("0000-0002-1825-0097", "ada@example.com")

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        json={
            "title": "Credited model",
            "filename": "credited.uvl",
            "uvl_content": "features\n    Root",
            "authors": [
                {
                    "name": "Lovelace, Ada",
                    "affiliation": "Analytical Engine",
                    "orcid": "0000-0002-1825-0097",
                },
                {"name": "Hopper, Grace"},
            ],
        },
    )

    assert response.status_code == 201
    body = response.get_json()
    assert [author["name"] for author in body["authors"]] == [
        "Lovelace, Ada",
        "Hopper, Grace",
    ]

    dataset = DataSetService().get_by_id(body["dataset_id"])
    stored = [
        (author.name, author.affiliation, author.orcid)
        for author in dataset.ds_meta_data.authors
    ]
    assert stored == [
        ("Lovelace, Ada", "Analytical Engine", "0000-0002-1825-0097"),
        ("Hopper, Grace", "", ""),
    ]

    # And they reach the record a provider deposits, not only the local
    # database (fair_metadata.deposit_for, what zenodo sends).
    from splent_io.splent_feature_dataset.fair_metadata import deposit_for
    from splent_io.splent_feature_dataset.publication import Creator

    assert deposit_for(dataset).creators == (
        Creator("Lovelace, Ada", "Analytical Engine", "0000-0002-1825-0097"),
        Creator("Hopper, Grace"),
    )
    # Credit given to someone else stays traceable to the account that claimed
    # it, on the permanent record itself.
    assert dataset.ds_meta_data.api_publisher_user_id == _test_user_id(test_client)
    assert f"account {_test_user_id(test_client)}" in deposit_for(dataset).notes


def test_api_upload_credits_an_orcid_that_belongs_to_nobody_here(
    test_client, monkeypatch
):
    """D18 (a): a co-author without an account is published with name,
    affiliation and ORCID, on the depositor's declaration, which the request
    that sends the authors makes, and kept by the account of the key. The
    upload refused it, which also told anyone which iDs had signed in here
    (A08-10)."""
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        json={
            "title": "A co-author without an account",
            "uvl_content": "features\n    Root",
            "authors": [{"name": "Carberry, Josiah", "orcid": "0000-0003-1419-2405"}],
        },
    )

    assert response.status_code == 201, response.get_json()
    dataset = DataSetService().get_by_id(response.get_json()["dataset_id"])
    [author] = dataset.ds_meta_data.authors
    assert (author.name, author.orcid, author.user_id) == (
        "Carberry, Josiah",
        "0000-0003-1419-2405",
        None,
    )
    assert (author.given_name, author.family_name) == ("Josiah", "Carberry")
    meta = dataset.ds_meta_data
    assert meta.authors_declared_at is not None
    assert meta.authors_declared_by_id == _test_user_id(test_client)


def test_api_upload_sanitizes_the_description_it_stores(test_client):
    # The HTML a client of 2.12 sends is kept as inherited HTML (D21),
    # cleaned with the list the pages draw it with, so an API key stores no
    # script.
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        json={
            "title": "Scripted description",
            "filename": "scripted.uvl",
            "uvl_content": "features\n    Root",
            "description": '<img src=x onerror="alert(1)"><b>bold</b><script>alert(2)</script>',
        },
    )

    assert response.status_code == 201
    dataset = DataSetService().get_by_id(response.get_json()["dataset_id"])
    description = dataset.ds_meta_data.description
    assert "onerror" not in description
    assert "<script>" not in description
    # The script goes with its text, and the image stays without its handler,
    # as the platform's one list keeps images.
    assert "alert(2)" not in description
    # No image by default (DATASET_DESCRIPTION_ALLOWED_TAGS).
    assert "<img" not in description
    # The formatting the web upload has always allowed survives.
    assert "<b>bold</b>" in description
    assert dataset.ds_meta_data.description_format == "html_legacy"


def test_api_upload_strips_control_characters_from_the_author_name(test_client):
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        json={
            "title": "Spoofed author",
            "filename": "spoofed.uvl",
            "uvl_content": "features\n    Root",
            "authors": [{"name": "Bad‮Name\nwith newline\tand tab"}],
        },
    )

    assert response.status_code == 201
    dataset = DataSetService().get_by_id(response.get_json()["dataset_id"])
    assert [author.name for author in dataset.ds_meta_data.authors] == [
        "BadName with newline and tab"
    ]


def test_api_upload_accepts_authors_as_a_multipart_json_field(test_client):
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        data={
            "title": "Multipart credited model",
            "authors": '[{"name": "Hopper, Grace", "affiliation": "US Navy"}]',
            "uvl_file": (io.BytesIO(b"features\n    Root"), "credited_multipart.uvl"),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 201
    dataset = DataSetService().get_by_id(response.get_json()["dataset_id"])
    assert [author.name for author in dataset.ds_meta_data.authors] == ["Hopper, Grace"]
    assert dataset.ds_meta_data.authors[0].affiliation == "US Navy"


def test_api_upload_without_authors_keeps_crediting_the_key_owner(test_client):
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        json={
            "title": "Uncredited model",
            "filename": "uncredited.uvl",
            "uvl_content": "features\n    Root",
        },
    )

    assert response.status_code == 201
    dataset = DataSetService().get_by_id(response.get_json()["dataset_id"])
    assert [author.name for author in dataset.ds_meta_data.authors] == ["User, Test"]


def test_api_upload_rejects_invalid_author_data(test_client):
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])

    with patch(
        "splent_io.splent_feature_dataset.creation.CreateDataset.from_content"
    ) as mock_create:
        response = test_client.post(
            "/api/v1/datasets/upload",
            headers={"X-API-Key": token},
            json={
                "title": "Bad author model",
                "uvl_content": "features\n    Root",
                "authors": [{"name": "Ada", "orcid": "0000-0002-1825-0096"}],
            },
        )

    assert response.status_code == 400
    assert "ORCID" in response.get_json()["error"]
    mock_create.assert_not_called()


def test_api_upload_rejects_an_author_without_a_name(test_client):
    test_client.get("/logout", follow_redirects=True)
    token = _api_token(test_client, ["write_dataset"])

    response = test_client.post(
        "/api/v1/datasets/upload",
        headers={"X-API-Key": token},
        json={
            "title": "Nameless author model",
            "uvl_content": "features\n    Root",
            "authors": [{"affiliation": "Uni"}],
        },
    )

    assert response.status_code == 400
    assert "name" in response.get_json()["error"]


def test_api_transfer_to_an_inactive_account_returns_400(test_client):
    from splent_io.splent_feature_auth.repositories import UserRepository

    token = _api_token(test_client, ["write_dataset"])
    owner_id = _test_user_id(test_client)
    (dataset,) = _seed_lineage(
        "transfer-inactive@example.com",
        "10.5072/zenodo.7500",
        "10.5072/zenodo.750",
        versions=1,
        user_id=owner_id,
    )
    inactive = UserRepository().create(
        email="inactive-account@example.com", password="pw-123456"
    )
    inactive.active = False
    UserRepository().session.commit()

    response = test_client.post(
        f"/api/v1/datasets/{dataset.id}/transfer",
        headers={"X-API-Key": token},
        json={"email": "inactive-account@example.com"},
    )

    assert response.status_code == 400
    assert "not active" in response.get_json()["error"]


# --- BibTeX export ---------------------------------------------------------


@pytest.mark.parametrize("anonymous", [False, True])
def test_bibtex_export_hides_the_authors_of_an_anonymous_dataset(
    test_client, anonymous
):
    from splent_io.splent_feature_auth.repositories import UserRepository
    from splent_io.splent_feature_dataset.models import PublicationType
    from splent_io.splent_feature_dataset.repositories import (
        AuthorRepository,
        DataSetRepository,
        DSMetaDataRepository,
    )

    user = UserRepository().create(
        email=f"bibtex-{anonymous}@example.com", password="pw-123456"
    )
    meta = DSMetaDataRepository().create(
        title="Cited dataset",
        description="d",
        publication_type=PublicationType.BOOK,
        dataset_doi="10.5281/zenodo.2468",
        dataset_anonymous=anonymous,
    )
    AuthorRepository().create(name="Ada Lovelace", ds_meta_data_id=meta.id)
    dataset = DataSetRepository().create(user_id=user.id, ds_meta_data_id=meta.id)

    content = test_client.get(
        f"/datasets/export-bibtex-content/{dataset.id}"
    ).get_json()["content"]
    download = test_client.get(f"/datasets/export-bibtex/{dataset.id}").get_data(
        as_text=True
    )

    for bibtex in (content, download):
        # dataset's BibTeX, or citation's, which braces the title (CT-1).
        assert "Cited dataset" in bibtex
        # dataset's "Ada Lovelace", or citation's "Lovelace, Ada" (CT-1); an
        # anonymous dataset names nobody, or citation's {Anonymous}.
        assert ("Lovelace" in bibtex) is not anonymous
        if anonymous:
            assert re.findall(r"author = \{(.*)\},", bibtex) in ([], ["{Anonymous}"])
