"""Dataset services against a real database: listings, lineage, DOI
mappings, storage zips and the view/download signals."""

import os
import sys
import zipfile

from splent_framework.db import db

from splent_io.splent_feature_dataset.models import DOIMapping
from splent_io.splent_feature_dataset.services import (
    DataSetService,
    DOIMappingService,
    DSDownloadRecordService,
    DSViewRecordService,
    dataset_storage_dir,
)
from splent_io.splent_feature_dataset.signals import (
    dataset_downloaded,
    dataset_viewed,
)


def test_listings_split_published_and_local_datasets(
    clean_database, make_user, make_dataset
):
    user = make_user()
    other = make_user("other@example.com")
    published = make_dataset(user, doi="10.1234/a")
    local = make_dataset(user, doi=None, title="Draft")
    make_dataset(other, doi="10.1234/b")
    service = DataSetService()

    assert service.get_synchronized_datasets_by_user(user.id) == [published]
    assert service.get_unsynchronized_datasets_by_user(user.id) == [local]
    assert service.count_synchronized_datasets() == 2
    assert service.count_unsynchronized_datasets() == 1
    assert service.is_synchronized(published.id)
    assert not service.is_synchronized(local.id)


def test_only_the_latest_version_of_a_lineage_is_listed(
    clean_database, make_user, make_dataset
):
    user = make_user()
    v1 = make_dataset(user, doi="10.1234/v1")
    v2 = make_dataset(user, doi="10.1234/v2", origin=v1)

    assert DataSetService().get_synchronized_datasets_by_user(user.id) == [v2]
    assert v1.all_versions() == [v1, v2]
    assert v1.latest_version() == v2
    assert v1.is_superseded() and not v2.is_superseded()
    assert v2.version_root() == v1


def test_the_latest_version_is_the_newest_published_one(
    clean_database, make_user, make_dataset
):
    user = make_user()
    v1 = make_dataset(user, doi="10.1234/v1")
    make_dataset(user, doi=None, origin=v1)  # a failed, unpublished version

    assert v1.latest_version() == v1


def test_top_datasets_rank_by_feature_model_count(
    clean_database, make_user, make_dataset
):
    user = make_user()
    few = make_dataset(user, doi="10.1234/few")
    many = make_dataset(user, doi="10.1234/many")
    many.feature_model_count = 9
    db.session.commit()

    top = DataSetService().get_top_5_datasets_by_feature_model_count()
    assert top[:2] == [many, few]


def test_a_superseded_doi_maps_to_its_replacement(clean_database):
    db.session.add(DOIMapping(dataset_doi_old="10.1/old", dataset_doi_new="10.1/new"))
    db.session.commit()

    assert DOIMappingService().get_new_doi("10.1/old") == "10.1/new"
    assert DOIMappingService().get_new_doi("10.1/other") is None


def test_zip_from_storage_takes_the_selected_formats(
    clean_database, make_user, make_dataset, tmp_path, monkeypatch
):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    user = make_user()
    dataset = make_dataset(user)
    base = dataset_storage_dir(user.id, dataset.id)
    for fmt, name in [("uvl", "model.uvl"), ("splot", "model.sxfm")]:
        os.makedirs(os.path.join(base, fmt, "sub"), exist_ok=True)
        with open(os.path.join(base, fmt, "sub", name), "w") as f:
            f.write("features")

    zip_path = DataSetService().zip_from_storage(dataset, formats=["uvl"])

    with zipfile.ZipFile(zip_path) as zf:
        assert zf.namelist() == ["uvl/sub/model.uvl"]
    assert DataSetService().zip_from_storage(dataset, formats=["dimacs"]) is None


def test_zip_of_all_datasets_skips_unpublished_ones(
    clean_database, make_user, make_dataset, tmp_path, monkeypatch
):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    user = make_user()
    published = make_dataset(user)
    local = make_dataset(user, doi=None)
    for dataset in (published, local):
        folder = os.path.join(dataset_storage_dir(user.id, dataset.id), "uvl")
        os.makedirs(folder)
        with open(os.path.join(folder, "m.uvl"), "w") as f:
            f.write("features")

    zip_path = str(tmp_path / "all.zip")
    DataSetService().zip_all_datasets_by_formats(zip_path)

    with zipfile.ZipFile(zip_path) as zf:
        assert zf.namelist() == [f"dataset_{published.id}/uvl/m.uvl"]


def test_the_zips_find_the_files_without_hubfile(
    clean_database, make_user, make_dataset, tmp_path, monkeypatch
):
    """The zips read the folders this feature lays out, so they work in a
    product without hubfile. None in sys.modules makes importing it fail."""
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    monkeypatch.setitem(sys.modules, "splent_io.splent_feature_hubfile", None)
    monkeypatch.setitem(sys.modules, "splent_io.splent_feature_hubfile.storage", None)
    user = make_user()
    dataset = make_dataset(user)
    folder = os.path.join(
        str(tmp_path),
        "protected",
        "hubfile",
        f"user_{user.id}",
        f"dataset_{dataset.id}",
        "uvl",
    )
    os.makedirs(folder)
    with open(os.path.join(folder, "m.uvl"), "w") as f:
        f.write("features")

    one = DataSetService().zip_from_storage(dataset, formats=["uvl"])
    every = str(tmp_path / "all.zip")
    DataSetService().zip_all_datasets_by_formats(every, formats=["uvl"])

    with zipfile.ZipFile(one) as zf:
        assert zf.namelist() == ["uvl/m.uvl"]
    with zipfile.ZipFile(every) as zf:
        assert zf.namelist() == [f"dataset_{dataset.id}/uvl/m.uvl"]


def test_a_view_is_announced_once_per_visitor(
    clean_database, make_user, make_dataset, test_app
):
    dataset = make_dataset(make_user())
    seen = []

    def listener(sender, dataset):
        seen.append(dataset.id)

    dataset_viewed.connect(listener)
    try:
        with test_app.test_request_context(headers={"Cookie": "view_cookie=abc"}):
            assert DSViewRecordService().create_cookie(dataset) == "abc"
        with test_app.test_request_context(headers={"Cookie": "view_cookie=abc"}):
            DSViewRecordService().create_cookie(dataset)
        with test_app.test_request_context():
            DSViewRecordService().create_cookie(dataset)  # a new visitor
    finally:
        dataset_viewed.disconnect(listener)

    assert seen == [dataset.id, dataset.id]


def test_a_download_is_announced_once_per_visitor(
    clean_database, make_user, make_dataset, test_app
):
    dataset = make_dataset(make_user())
    seen = []

    def listener(sender, dataset):
        seen.append(dataset.id)

    dataset_downloaded.connect(listener)
    try:
        for _ in range(2):
            with test_app.test_request_context(headers={"Cookie": "download_cookie=x"}):
                DSDownloadRecordService().create_cookie(dataset)
    finally:
        dataset_downloaded.disconnect(listener)

    assert seen == [dataset.id]


def test_metrics_are_created_with_the_metadata(clean_database, make_user, make_dataset):
    dataset = make_dataset(make_user())

    assert dataset.ds_meta_data.ds_metrics is not None
    assert dataset.ds_meta_data.ds_metrics.number_of_models == 0
