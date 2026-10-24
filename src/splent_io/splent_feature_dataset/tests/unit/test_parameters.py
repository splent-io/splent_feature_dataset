"""dataset's parameters, as product:validate and the framework read them:
the keys uvlhub sets (DATASET_PUBLISHER_NAME, DATASET_CATALOG_URL,
DATASET_QR_LOGO) and the ones 01 §5.5 keeps (DATASET_LICENSE,
DATASET_HOME_ORDER). The import by URL went to the uvl feature with its
DATASET_IMPORT_* keys, and DL-2 took the deletion window away."""

import tomllib
from pathlib import Path

import pytest
from splent_framework.params.schema import ParamError, parse_schema

from splent_io import splent_feature_dataset

PYPROJECT = (
    Path(splent_feature_dataset.__file__).resolve().parents[3] / "pyproject.toml"
)


@pytest.fixture(scope="module")
def declared():
    splent = tomllib.loads(PYPROJECT.read_text())["tool"]["splent"]
    assert set(splent["config"]) == set(splent["config_schema"])
    return parse_schema(
        "splent_feature_dataset", splent["config_schema"], splent["config"]
    )


def test_every_key_has_a_schema_that_reads(declared):
    assert declared.errors == []
    assert set(declared.params) == {
        "DATASET_PUBLISHER_NAME",
        "DATASET_CATALOG_URL",
        "DATASET_QR_LOGO",
        "DATASET_LICENSE",
        "DATASET_HOME_ORDER",
    }
    for param in declared.params.values():
        param.convert(param.default)


def test_uvlhubs_values_pass(declared):
    """The three values uvlhub_splent sets."""
    assert declared.get("DATASET_PUBLISHER_NAME").convert("uvlhub") == "uvlhub"
    assert declared.get("DATASET_CATALOG_URL").convert("https://www.uvlhub.io")
    assert declared.get("DATASET_QR_LOGO").convert("media/logos/uvlhub_ball.png")


@pytest.mark.parametrize(
    "key, value",
    [
        ("DATASET_CATALOG_URL", "www.uvlhub.io"),
        ("DATASET_QR_LOGO", "/etc/passwd.png"),
        ("DATASET_QR_LOGO", "media/logo.svg"),
        ("DATASET_LICENSE", "GPL-3.0"),
        ("DATASET_HOME_ORDER", "oldest"),
    ],
)
def test_a_value_the_schema_refuses(declared, key, value):
    with pytest.raises(ParamError):
        declared.get(key).convert(value)


def test_the_home_order_selects_a_node_of_the_model(declared):
    order = declared.get("DATASET_HOME_ORDER")

    assert order.uvl is True
    assert order.type == "enum"
    assert set(order.choices) == {"newest", "items", "rating"}
    assert order.default == "newest"
