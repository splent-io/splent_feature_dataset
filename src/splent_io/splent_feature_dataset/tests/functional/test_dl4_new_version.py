"""DL-4 and UV-2 (F0 patches): a new version never reaches Zenodo empty.

The new-version route accepted a Model.UVL (it lowered the name first) and
featuremodel then skipped it (it did not), so the version was deposited at
Zenodo with no file and a DOI nobody could take back. A version's file is
staged as every file that comes in is, its type asked of hubfile's registry
whatever the case of its extension, and a version that ends up with no file
stops before Zenodo is called, its clone discarded. is_uvl, one
case-insensitive answer, is the REST API's until it leaves with it (H7).
"""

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


def test_a_new_version_with_no_file_stops_before_zenodo(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.services import (
        DatasetMetadataValidationError,
        DataSetService,
    )

    zenodo = MagicMock()
    with test_client.application.app_context():
        published = make_dataset(make_user())
        service = DataSetService()
        # The model could not be stored: nothing is attached.
        with (
            patch.object(DataSetService, "_attach_uvl_file"),
            pytest.raises(DatasetMetadataValidationError, match="no file"),
        ):
            service.create_new_version(
                published, _upload(), published.user, zenodo_service=zenodo
            )

        zenodo.create_new_version_draft.assert_not_called()
        zenodo.publish_deposition.assert_not_called()
        # The clone went with it: the lineage has the published version alone.
        assert DataSet.query.filter_by(dataset_origin_id=published.id).count() == 0


def test_a_new_version_takes_an_upper_case_extension(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.services import DataSetService

    zenodo = MagicMock()
    zenodo.create_new_version_draft.return_value = 77
    zenodo.get_doi.return_value = "10.5072/zenodo.77"
    zenodo.get_concept_doi.return_value = None
    with test_client.application.app_context():
        published = make_dataset(make_user())
        hubfile = MagicMock()
        with (
            patch.object(DataSetService, "_attach_uvl_file") as attach,
            patch("splent_io.splent_feature_dataset.models.DataSet.files") as files,
            patch.object(DataSetService, "zip_dataset", return_value=None),
        ):
            files.return_value = [hubfile]
            version = DataSetService().create_new_version(
                published, _upload("Model.UVL"), published.user, zenodo_service=zenodo
            )

        attach.assert_called_once()
        zenodo.publish_deposition.assert_called_once_with(77)
        assert version.status == "published"
        assert version.ds_meta_data.dataset_doi == "10.5072/zenodo.77"
        assert version.publisher_record_id == "77"
