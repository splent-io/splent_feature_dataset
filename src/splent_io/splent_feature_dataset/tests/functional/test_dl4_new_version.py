"""DL-4 and UV-2 (F0 patches): a new version never reaches its provider empty.

The new-version route accepted a Model.UVL (it lowered the name first) and
featuremodel then skipped it (it did not), so the version was deposited at
Zenodo with no file and a DOI nobody could take back. A version's file is
staged as every file that comes in is, its type asked of hubfile's registry
whatever the case of its extension, and a version that ends up with no file
stops before Zenodo is called, its clone discarded. is_uvl, one
case-insensitive answer, is the REST API's until it leaves with it (H7).
"""

import zipfile
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
from werkzeug.datastructures import FileStorage

from splent_io.splent_feature_dataset.uvl import is_uvl


@pytest.mark.parametrize(
    "name", ["model.uvl", "Model.UVL", "deep/path/m.Uvl", "/abs/x.uVL"]
)
def test_is_uvl_whatever_the_case(name):
    assert is_uvl(name) is True


@pytest.mark.parametrize("name", ["model.uvl.txt", "model.json", "uvl", "", None, 3])
def test_is_uvl_refuses_the_rest(name):
    assert is_uvl(name) is False


def _upload(name="Model.UVL"):
    return FileStorage(stream=BytesIO(b"features\n    Root"), filename=name)


def test_a_new_version_with_no_file_stops_before_its_provider(
    test_client, make_user, make_dataset, provider
):
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.services import (
        DatasetMetadataValidationError,
        DataSetService,
    )

    with test_client.application.app_context():
        published = make_dataset(make_user(), provider="fake")
        service = DataSetService()
        # The model could not be stored: nothing is attached.
        with (
            patch.object(DataSetService, "_attach_uvl_file"),
            pytest.raises(DatasetMetadataValidationError, match="no file"),
        ):
            service.create_new_version(published, _upload(), published.user)

        assert provider.calls == []
        # The clone went with it: the lineage has the published version alone.
        assert DataSet.query.filter_by(dataset_origin_id=published.id).count() == 0


def test_a_new_version_takes_an_upper_case_extension(
    test_client, make_user, make_dataset, provider, tmp_path
):
    from splent_io.splent_feature_dataset.publication import DepositPackage
    from splent_io.splent_feature_dataset.publishing import PublishDataset
    from splent_io.splent_feature_dataset.services import DataSetService

    archive = tmp_path / "deposit" / "dataset.zip"
    archive.parent.mkdir()
    with zipfile.ZipFile(archive, "w") as zipf:
        zipf.writestr("uvl/Model.UVL", "features\n    Root")
    package = DepositPackage(str(archive), "dataset.zip", (), 1, "0" * 64)
    with test_client.application.app_context():
        published = make_dataset(make_user(), provider="fake")
        hubfile = MagicMock()
        with (
            patch.object(DataSetService, "_attach_uvl_file") as attach,
            patch("splent_io.splent_feature_dataset.models.DataSet.files") as files,
            patch.object(PublishDataset, "package", return_value=package),
        ):
            files.return_value = [hubfile]
            version = DataSetService().create_new_version(
                published, _upload("Model.UVL"), published.user
            )

        attach.assert_called_once()
        [draft] = provider.records
        assert provider.names() == ["new_version", "upload", "publish"]
        assert provider.calls[0][1] == "42"
        assert version.status == "published"
        assert version.ds_meta_data.dataset_doi == provider.pid_of(draft)
        assert version.publisher_record_id == draft
