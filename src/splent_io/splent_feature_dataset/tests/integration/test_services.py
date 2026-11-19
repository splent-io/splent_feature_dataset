"""Dataset services against a real database: listings, lineage, DOI
mappings, storage zips, the view/download signals and the metrics made with
the metadata."""

import warnings
import zipfile
from unittest.mock import patch

import pytest
from splent_framework.db import db
from splent_framework.services.service_locator import service_proxy

from splent_io.splent_feature_dataset import downloads
from splent_io.splent_feature_dataset.models import DOIMapping
from splent_io.splent_feature_dataset.repositories import DataSetRepository
from splent_io.splent_feature_dataset.services import (
    DataSetService,
    DOIMappingService,
    DSDownloadRecordService,
    DSViewRecordService,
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


def test_a_version_draft_hides_nothing_until_it_is_published(
    clean_database, make_user, make_dataset
):
    """A version draft (DL-4) is listed with the drafts, and the published
    version it comes from stays with the published until it is published."""
    user = make_user()
    v1 = make_dataset(user, doi="10.1234/v1")
    v2 = make_dataset(user, doi=None, origin=v1)
    service = DataSetService()

    assert service.get_synchronized_datasets_by_user(user.id) == [v1]
    assert service.get_unsynchronized_datasets_by_user(user.id) == [v2]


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

    top = DataSetRepository().most_items(5)
    assert top[:2] == [many, few]


def test_a_superseded_doi_maps_to_its_replacement(clean_database):
    db.session.add(DOIMapping(dataset_doi_old="10.1/old", dataset_doi_new="10.1/new"))
    db.session.commit()

    assert DOIMappingService().get_new_doi("10.1/old") == "10.1/new"
    assert DOIMappingService().get_new_doi("10.1/other") is None


@pytest.mark.uvl_layer
def test_zip_from_storage_takes_the_selected_formats(
    clean_database, make_user, make_dataset, store_file
):
    """The ZIP comes from the dataset's files, hubfile's rows, each in the
    folder of its format, and nothing else lying in the storage."""
    user = make_user()
    dataset = make_dataset(user)
    with patch("splent_io.splent_feature_hubfile.tasks.run_task"):
        hubfile = store_file(dataset, name="model.uvl", directory="sub")
    with service_proxy("StorageService").writing_derived(hubfile, "splot") as path:
        open(path, "w").write("<splot/>")

    zip_path = downloads.zip_of(dataset, formats=["uvl"])
    both = downloads.zip_of(dataset, formats=["uvl", "splot"])

    with zipfile.ZipFile(zip_path) as zf:
        assert zf.namelist() == ["uvl/sub/model.uvl"]
    with zipfile.ZipFile(both) as zf:
        assert zf.namelist() == ["uvl/sub/model.uvl", "splot/sub/model.splx"]
    assert downloads.zip_of(dataset, formats=["dimacs"]) is None


@pytest.mark.uvl_layer
def test_zip_of_all_datasets_skips_unpublished_ones(
    clean_database, make_user, make_dataset, store_file, tmp_path
):
    user = make_user()
    published = make_dataset(user)
    local = make_dataset(user, doi=None)
    with patch("splent_io.splent_feature_hubfile.tasks.run_task"):
        for dataset in (published, local):
            store_file(dataset)

    zip_path = str(tmp_path / "all.zip")
    downloads.zip_all(zip_path)

    with zipfile.ZipFile(zip_path) as zf:
        assert zf.namelist() == [f"dataset_{published.id}/uvl/m.uvl"]


def test_without_hubfile_a_dataset_has_no_files_to_zip(
    clean_database, make_user, make_dataset, tmp_path, monkeypatch
):
    """hubfile keeps the files (its StorageService): a product without it has
    none, and its ZIPs are empty instead of failing."""
    monkeypatch.setattr(downloads, "storage", lambda: None)
    dataset = make_dataset(make_user())

    every = str(tmp_path / "all.zip")
    downloads.zip_all(every)

    assert downloads.zip_of(dataset) is None
    with zipfile.ZipFile(every) as zf:
        assert zf.namelist() == []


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
    """Made with the metadata, so its flush saves them too: they were added
    in the middle of the flush, which SQLAlchemy warned about."""
    from sqlalchemy.exc import SAWarning

    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        dataset = make_dataset(make_user())

    assert dataset.ds_meta_data.ds_metrics is not None
    assert dataset.ds_meta_data.ds_metrics.number_of_models == 0
