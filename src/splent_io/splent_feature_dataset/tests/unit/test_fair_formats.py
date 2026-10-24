"""What the FAIR metadata says of a dataset's files and license: the formats
the file types register (fair_metadata.register_format; uvl registers the
UVL model's), and DATASET_LICENSE."""

from types import SimpleNamespace

import pytest

from splent_io.splent_feature_dataset import fair_metadata


@pytest.fixture
def formats(monkeypatch):
    monkeypatch.setattr(fair_metadata, "_formats", {})
    return fair_metadata


def _dataset(*types):
    files = [
        SimpleNamespace(name=f"f{n}", size=1, artifact_type=kind)
        for n, kind in enumerate(types)
    ]
    return SimpleNamespace(files=lambda: files)


def test_a_file_of_a_type_nobody_registered_is_octet_stream(formats):
    assert formats.file_format(SimpleNamespace(artifact_type="bpmn")) == (
        "application/octet-stream",
        None,
    )


def test_the_formats_of_a_dataset_are_its_types_once_each(formats):
    formats.register_format("uvl", "text/plain", "https://uvl.example/")
    formats.register_format("csv", "text/csv")

    found = formats.dataset_formats(_dataset("uvl", "csv", "uvl"))

    assert found == [("text/plain", "https://uvl.example/"), ("text/csv", None)]
    assert formats._specifications(_dataset("uvl", "csv")) == ["https://uvl.example/"]


def test_the_license_is_the_configurations(test_app, monkeypatch):
    with test_app.app_context():
        assert fair_metadata.dataset_license().spdx == "CC-BY-4.0"
        monkeypatch.setitem(test_app.config, "DATASET_LICENSE", "CC0-1.0")
        license = fair_metadata.dataset_license()

    assert license.url == "https://creativecommons.org/publicdomain/zero/1.0/"
