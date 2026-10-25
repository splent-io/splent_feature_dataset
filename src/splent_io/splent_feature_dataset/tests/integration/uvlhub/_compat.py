import importlib

import pytest

"""The ported tests build the app with create_app("testing"); here that is
the product's testing app the session fixture built (conftest hands it over),
so every test talks to the one app and its registered services."""

_app = None


def create_app(_config_name="testing"):
    return _app


def upper(module: str):
    """A module of a feature layered above dataset (zenodo, uvl, hubfile,
    orcid, profile), loaded by name.

    These tests exercise dataset together with them, as they always did, but an
    import statement naming one would be read as dataset depending on it:
    feature:contract counts every import line in the package, tests included.
    """
    return importlib.import_module(f"splent_io.splent_feature_{module}")


def needs(feature: str) -> None:
    """Skip the test when the app does not load ``feature``: what it checks
    is that feature's part (orcid's sign-in link, identities' ORCID
    accounts, mail's notices), which the app of a product that lacks it,
    or a neutral app, does not have."""
    if _app is None or feature not in _app.blueprints:
        pytest.skip(f"the app has no {feature}")


def uvl_layer(module: str, merged: str):
    """A module of the UVL layer: the uvl feature's when the app loads it,
    else the one of the feature uvl merged (``merged``: flamapy.services,
    featuremodel.repositories), which a product pins until it pins uvl. An
    app with neither has no UVL layer, and the test is skipped."""
    for feature, name in (("uvl", f"uvl.{module}"), (merged.split(".")[0], merged)):
        if _app is not None and feature in _app.blueprints:
            return upper(name)
    pytest.skip("the app has no UVL layer")
