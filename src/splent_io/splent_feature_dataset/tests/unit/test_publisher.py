"""Who the datasets name as their publisher, and the site the texts about
them name: DATASET_PUBLISHER_NAME and DATASET_CATALOG_URL, with their
defaults."""

from flask import Flask

from splent_io.splent_feature_dataset.fair_metadata import Publisher, site_publisher


def _app(**config):
    app = Flask(__name__)
    app.config.update(config)
    return app


def test_the_settings_name_the_publisher_and_its_catalog():
    app = _app(
        DATASET_PUBLISHER_NAME=" Model Archive ",
        DATASET_CATALOG_URL="https://models.example.org/",
        SITE_NAME="Another name",
    )

    with app.test_request_context("/", base_url="http://hub.test"):
        assert site_publisher() == Publisher(
            "Model Archive", "https://models.example.org"
        )


def test_by_default_the_publisher_is_the_site_at_the_address_requested():
    app = _app(SITE_NAME="Model Archive")

    with app.test_request_context("/", base_url="http://hub.test"):
        assert site_publisher() == Publisher("Model Archive", "http://hub.test")
        assert site_publisher("https://given.test/") == Publisher(
            "Model Archive", "https://given.test"
        )


def test_without_any_name_the_publisher_is_the_catalog_host():
    with _app().test_request_context("/", base_url="http://hub.test:5000"):
        assert site_publisher() == Publisher("hub.test:5000", "http://hub.test:5000")


def test_outside_a_request_the_catalog_is_the_configured_server(monkeypatch):
    monkeypatch.setenv("SERVER_NAME", "hub.example.org")
    monkeypatch.setenv("PREFERRED_URL_SCHEME", "https")

    with _app(SITE_NAME="Model Archive").app_context():
        assert site_publisher() == Publisher("Model Archive", "https://hub.example.org")
