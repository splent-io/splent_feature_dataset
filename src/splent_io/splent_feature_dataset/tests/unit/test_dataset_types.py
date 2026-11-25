"""What a dataset_type may be (DS-4): draft, anonymous and published, and
version 2.12's zenodo and zenodo_anonymous taken as theirs."""

import pytest

from splent_io.splent_feature_dataset.creation import read_dataset_type
from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError


@pytest.mark.parametrize(
    "sent, read",
    [
        ("draft", "draft"),
        ("anonymous", "anonymous"),
        ("published", "published"),
        ("zenodo", "published"),
        ("zenodo_anonymous", "anonymous"),
        (None, "draft"),
        ("", "draft"),
    ],
)
def test_each_type_and_its_version_2_12_names(sent, read):
    assert read_dataset_type(sent) == read


def test_the_default_is_the_callers():
    assert read_dataset_type(None, default="published") == "published"


def test_another_type_is_refused_with_the_allowed_ones():
    with pytest.raises(DatasetMetadataValidationError) as refused:
        read_dataset_type("figshare")

    assert "draft, anonymous, published" in str(refused.value)
