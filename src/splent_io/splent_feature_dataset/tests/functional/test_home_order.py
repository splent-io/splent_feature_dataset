"""The datasets the home page puts first: DATASET_HOME_ORDER (home.py)."""

from datetime import datetime, timedelta

import pytest

from splent_io.splent_feature_dataset import home


def _datasets(test_client, make_user, make_dataset):
    """Three public datasets: the oldest holds the most items."""
    from splent_framework.db import db

    with test_client.application.app_context():
        user = make_user()
        names = {}
        now = datetime(2026, 10, 1)
        for n, (title, items) in enumerate((("old", 9), ("mid", 1), ("new", 0))):
            dataset = make_dataset(user, doi=f"10.1234/{title}", title=title)
            dataset.created_at = now + timedelta(days=n)
            dataset.feature_model_count = items
            names[dataset.id] = title
        db.session.commit()
        return names


def _home(test_client, names):
    with test_client.application.app_context():
        return [names[d.id] for d in home.home_datasets()]


@pytest.fixture
def order(test_client, monkeypatch):
    def _set(value):
        monkeypatch.setitem(test_client.application.config, "DATASET_HOME_ORDER", value)

    return _set


def test_the_newest_first_by_default(test_client, make_user, make_dataset, order):
    names = _datasets(test_client, make_user, make_dataset)
    order("newest")

    assert _home(test_client, names) == ["new", "mid", "old"]


def test_those_with_the_most_items_first(test_client, make_user, make_dataset, order):
    names = _datasets(test_client, make_user, make_dataset)
    order("items")

    assert _home(test_client, names) == ["old", "mid", "new"]


def test_an_order_another_feature_provides(
    test_client, make_user, make_dataset, order, monkeypatch
):
    """rating registers "rating"; here a stand-in does."""
    names = _datasets(test_client, make_user, make_dataset)
    monkeypatch.setattr(home, "_orders", dict(home._orders))
    home.register_home_order("rating", lambda limit: home._newest(limit)[::-1])
    order("rating")

    assert _home(test_client, names) == ["old", "mid", "new"]


def test_an_order_nobody_provides_shows_the_newest(
    test_client, make_user, make_dataset, order, monkeypatch, caplog
):
    names = _datasets(test_client, make_user, make_dataset)
    monkeypatch.setattr(home, "_orders", {})
    order("rating")

    assert _home(test_client, names) == ["new", "mid", "old"]
    assert "DATASET_HOME_ORDER" in caplog.text


def test_the_home_section_follows_the_order(
    test_client, make_user, make_dataset, order
):
    from splent_io.splent_feature_dataset.hooks import home_datasets

    _datasets(test_client, make_user, make_dataset)
    order("items")
    with test_client.application.test_request_context("/"):
        section = str(home_datasets())

    assert section.index(">old<") < section.index(">mid<") < section.index(">new<")
