"""The ZIP of every dataset, as explore offers it (explore.aside)."""

from datetime import datetime, timezone


def test_the_offer_says_when_the_zip_was_brought_up_to_date(test_client):
    """The date went through time_tag called as a function, which it is not:
    explore answered 500 as soon as a ZIP existed."""
    from splent_io.splent_feature_dataset import dump
    from splent_io.splent_feature_dataset.hooks import explore_download_all

    ready = {
        "url": "/files/dataset/dump/all_datasets.zip",
        "size": 2048,
        "updated_at": datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc),
        "datasets": 3,
        "files": 9,
    }
    original = dump.info
    dump.info = lambda: ready
    try:
        with test_client.application.test_request_context("/explore"):
            offered = str(explore_download_all())
    finally:
        dump.info = original

    assert 'href="/files/dataset/dump/all_datasets.zip"' in offered
    assert '<time datetime="2026-10-31T12:00:00Z"' in offered
