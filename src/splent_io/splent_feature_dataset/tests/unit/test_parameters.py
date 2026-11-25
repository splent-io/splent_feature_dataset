"""dataset's parameters, as product:validate and the framework read them:
the keys a product sets (DATASET_PUBLISHER_NAME, DATASET_CATALOG_URL,
DATASET_QR_LOGO), the ones 01 §5.5 keeps (DATASET_LICENSE,
DATASET_HOME_ORDER) and those of the publication (H6: the provider, the
wait of D5, the publications under way at once, the deposit's content; PB-8:
who publishes, and the pause of a cutover; D21: what a description keeps).
The import by URL went to the uvl feature with its DATASET_IMPORT_* keys,
and DL-2 took the deletion window away."""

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
        "DATASET_PUBLICATION_PROVIDER",
        "DATASET_PUBLISH_WAIT",
        "DATASET_PUBLISH_MAX_IN_FLIGHT",
        "DATASET_DEPOSIT_CONTENT",
        "DATASET_PUBLISH_POLICY",
        "DATASET_PUBLISH_PAUSED",
        "DATASET_PUBLISH_PAUSED_RETRY_AFTER",
        "DATASET_ORCID_CHECK_URL",
        "DATASET_DESCRIPTION_ALLOWED_TAGS",
        "DATASET_CREATE_IN_BACKGROUND_FROM",
    }
    for param in declared.params.values():
        param.convert(param.default)


def test_the_publication_waits_a_bounded_time_that_the_deployment_sets(declared):
    """D5 (a): v1 waits for the record, at most this, and the deployment
    decides it, since it depends on its worker's and proxy's timeouts."""
    wait = declared.get("DATASET_PUBLISH_WAIT")

    assert (wait.type, wait.bind, wait.default) == ("int", "deploy", 100)
    assert wait.convert("0") == 0
    with pytest.raises(ParamError):
        wait.convert("-1")


def test_the_deposit_carries_the_sources_unless_the_product_says(declared):
    content = declared.get("DATASET_DEPOSIT_CONTENT")

    assert content.default == "sources"
    assert set(content.choices) == {"sources", "sources_and_derived"}


def test_a_products_values_pass(declared):
    """The three values a product sets."""
    assert declared.get("DATASET_PUBLISHER_NAME").convert("acmehub") == "acmehub"
    assert declared.get("DATASET_CATALOG_URL").convert("https://www.acmehub.example")
    assert declared.get("DATASET_QR_LOGO").convert("media/logos/acme_logo.png")


@pytest.mark.parametrize(
    "key, value",
    [
        ("DATASET_CATALOG_URL", "www.acmehub.example"),
        ("DATASET_QR_LOGO", "/etc/passwd.png"),
        ("DATASET_QR_LOGO", "media/logo.svg"),
        ("DATASET_LICENSE", "GPL-3.0"),
        ("DATASET_HOME_ORDER", "oldest"),
        ("DATASET_PUBLICATION_PROVIDER", "Zenodo"),
        ("DATASET_PUBLISH_MAX_IN_FLIGHT", "-2"),
        ("DATASET_DEPOSIT_CONTENT", "everything"),
        ("DATASET_PUBLISH_POLICY", "trusted"),
        ("DATASET_PUBLISH_PAUSED", "maybe"),
        ("DATASET_PUBLISH_PAUSED_RETRY_AFTER", "0"),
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


def test_the_policy_selects_a_node_of_the_model_and_is_open_unless_said(declared):
    """PB-8: publish_curated => curation in the model, and a product that
    says nothing publishes as before."""
    publish = declared.get("DATASET_PUBLISH_POLICY")

    assert (publish.type, publish.bind, publish.uvl) == ("enum", "derivation", True)
    assert set(publish.choices) == {"open", "verified", "curated"}
    assert publish.default == "open"


def test_the_pause_is_the_deployments_and_off_unless_said(declared):
    paused = declared.get("DATASET_PUBLISH_PAUSED")
    retry = declared.get("DATASET_PUBLISH_PAUSED_RETRY_AFTER")

    assert (paused.type, paused.bind, paused.default) == ("bool", "deploy", False)
    assert (retry.type, retry.bind, retry.default) == ("int", "deploy", 3600)
    assert paused.convert("true") is True
