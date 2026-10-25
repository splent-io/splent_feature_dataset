"""API v1's upload on a hub without the UVL layer (filehub, H11): any file
the hub takes, through hubfile's ingest, its bytes and its name as they
came. On a hub with it the upload takes a UVL model, as uvlhub's always did
(the tests in integration/uvlhub)."""

import io

import pytest

UPLOAD_URL = "/api/v1/datasets/upload"


@pytest.fixture
def no_uvl(test_client, monkeypatch):
    """This feature's API v1, on a hub where nothing checks UVL models
    (no uvl's FlamapyService)."""
    from splent_io.splent_feature_dataset import routes_api

    if "dataset.api_upload_dataset" not in test_client.application.view_functions:
        pytest.skip("dataset_api serves API v1 here, and tests its upload itself")
    real = routes_api.optional
    monkeypatch.setattr(
        routes_api,
        "optional",
        lambda name: None if name == "FlamapyService" else real(name),
    )


def test_any_file_the_hub_takes_comes_in_as_it_is(
    test_client, make_user, login, storage, takes_any_file, no_uvl
):
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        make_user()
    login()

    response = test_client.post(
        UPLOAD_URL,
        data={"file": (io.BytesIO(b"\x89PNG\x00\xff"), "readings.png")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 201, response.get_json()
    body = response.get_json()
    assert (body["files_created"], body["feature_models_created"]) == (1, 0)
    with test_client.application.app_context():
        dataset = DataSet.query.get(body["dataset_id"])
        assert dataset.ds_meta_data.title == "readings"
        [file] = dataset.files()
        assert (file.name, file.size) == ("readings.png", 6)


def test_the_text_of_a_file_comes_in_under_its_name(
    test_client, make_user, login, storage, takes_any_file, no_uvl
):
    with test_client.application.app_context():
        make_user()
    login()

    unnamed = test_client.post(UPLOAD_URL, json={"content": "t,v\n1,2\n"})
    named = test_client.post(
        UPLOAD_URL, json={"content": "t,v\n1,2\n", "filename": "readings.csv"}
    )
    model = test_client.post(UPLOAD_URL, json={"uvl_content": "features\n    A\n"})

    assert unnamed.status_code == 400
    assert named.status_code == 201 and named.get_json()["files_created"] == 1
    assert model.status_code == 400
    assert "takes no UVL model" in model.get_json()["error"]


def test_a_file_the_hub_does_not_take_is_refused_as_its_ingest_says(
    test_client, make_user, login, storage, takes_any_file, no_uvl, monkeypatch
):
    monkeypatch.setitem(test_client.application.config, "HUBFILE_FILE_MAX_SIZE", 4)
    with test_client.application.app_context():
        make_user()
    login()

    response = test_client.post(
        UPLOAD_URL,
        data={"file": (io.BytesIO(b"too many bytes"), "readings.csv")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 413
    assert "readings.csv" in response.get_json()["error"]
