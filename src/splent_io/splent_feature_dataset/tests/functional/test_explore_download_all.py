"""The ZIP of every dataset, as explore offers it (explore.aside) and the header
links to it (layout.navbar.items)."""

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


def test_the_header_links_to_the_zip_once_there_is_one(test_client):
    """Before there is one the address answers 503 to whoever clicks, so the
    header offers nothing yet."""
    from splent_io.splent_feature_dataset import dump
    from splent_io.splent_feature_dataset.hooks import navbar_download_all

    original = dump.info
    try:
        with test_client.application.test_request_context("/"):
            dump.info = lambda: None
            assert navbar_download_all() == ""
            dump.info = lambda: {"url": "/files/dataset/dump/all_datasets.zip"}
            link = str(navbar_download_all())
    finally:
        dump.info = original

    assert 'id="download-all-button"' in link
    assert 'href="/datasets/download/all"' in link
    assert "Download all" in link
