"""API v1 left this feature for dataset_api (H7). This feature serves it
itself, deprecated, only in a product with apikeys and without dataset_api,
so a product that pins it alone keeps its API for one minor, and one with
dataset_api never serves a rule twice."""

import pytest

from splent_io.splent_feature_dataset import serve_api_v1, serves_api_v1

UPLOAD = "/api/v1/datasets/upload"


def _endpoints(app, rule):
    return [r.endpoint for r in app.url_map.iter_rules() if r.rule == rule]


@pytest.mark.api_v1
def test_whoever_serves_v1_serves_each_rule_once(test_app):
    endpoints = _endpoints(test_app, UPLOAD)

    assert len(endpoints) == 1
    if serves_api_v1():
        assert endpoints == ["dataset.api_upload_dataset"]
    else:
        assert endpoints == ["dataset_api.api_upload_dataset"]


class _Registry:
    def __init__(self, *features):
        self.features = {name: f"splent_io.{name}" for name in features}


@pytest.mark.parametrize(
    "features, serves",
    [
        (("splent_feature_dataset", "splent_feature_apikeys"), True),
        (
            (
                "splent_feature_dataset",
                "splent_feature_apikeys",
                "splent_feature_dataset_api",
            ),
            False,
        ),
        (("splent_feature_dataset",), False),
    ],
)
def test_it_serves_v1_only_with_apikeys_and_without_dataset_api(
    monkeypatch, features, serves
):
    monkeypatch.setattr(
        "splent_io.splent_feature_dataset.get_registry", lambda: _Registry(*features)
    )

    assert serves_api_v1() is serves


def test_the_routes_are_added_as_the_blueprint_registers(monkeypatch):
    """serve_api_v1 is recorded on dataset_bp: it adds the rules of v1 to
    the app that registers it, with the endpoints dataset always gave them,
    or adds nothing."""
    added = []

    class _State:
        def add_url_rule(self, rule, view_func=None, methods=None):
            added.append((rule, view_func.__name__, tuple(methods)))

    monkeypatch.setattr("splent_io.splent_feature_dataset.serves_api_v1", lambda: False)
    serve_api_v1(_State())
    assert added == []

    pytest.importorskip("splent_io.splent_feature_apikeys")
    monkeypatch.setattr("splent_io.splent_feature_dataset.serves_api_v1", lambda: True)
    serve_api_v1(_State())
    assert (UPLOAD, "api_upload_dataset", ("POST",)) in added
    # The 20 rules of 0.10.0 but the five of the transfers, which are
    # dataset_transfer's offers since 0.14.0 (DL-17).
    assert len(added) == 15
    assert not [rule for rule, *_ in added if "transfer" in rule]
