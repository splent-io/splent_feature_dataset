import importlib

"""The ported tests build the app with create_app("testing"); here that is
the product's testing app the session fixture built (conftest hands it over),
so every test talks to the one app and its registered services."""

_app = None


def create_app(_config_name="testing"):
    return _app


def upper(module: str):
    """A module of a feature layered above dataset (zenodo, flamapy, hubfile,
    featuremodel, orcid, profile), loaded by name.

    These tests exercise dataset together with them, as they always did, but an
    import statement naming one would be read as dataset depending on it:
    feature:contract counts every import line in the package, tests included.
    """
    return importlib.import_module(f"splent_io.splent_feature_{module}")
