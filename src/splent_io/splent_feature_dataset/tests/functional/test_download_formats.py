"""The formats a dataset does not have yet are offered disabled."""

import re

import pytest
from flask import render_template_string

from splent_io.splent_feature_dataset import downloads

MENU = """{% from "dataset/_format_menu.html" import format_menu %}
{{ format_menu("/x", dataset) }}"""


class _Dataset:
    id = 987654


class _Files:
    """A store that holds the UVL of the dataset, and nothing derived yet."""

    calls = 0

    @staticmethod
    def archive_formats():
        return ["uvl", "glencoe"]

    def formats_of(self, dataset):
        _Files.calls += 1
        return {"uvl"}


class _Cache:
    def __init__(self):
        self.stored = {}

    def get(self, key):
        return self.stored.get(key)

    def set(self, key, value, ttl=None):
        self.stored[key] = value


@pytest.fixture
def store(monkeypatch):
    _Files.calls = 0
    monkeypatch.setattr(downloads, "storage", _Files)
    monkeypatch.setattr(downloads, "_cache", _Cache())


def _boxes(html):
    return {
        re.search(r'value="([^"]+)"', box).group(1): box
        for box in re.findall(r"<input[^>]*download-format-checkbox[^>]*>", html)
    }


def test_a_format_it_lacks_is_disabled_and_says_so(test_app, store):
    with test_app.test_request_context("/"):
        html = render_template_string(MENU, dataset=_Dataset())

    boxes = _boxes(html)
    assert "checked" in boxes["uvl"] and "disabled" not in boxes["uvl"]
    assert "disabled" in boxes["glencoe"] and "checked" not in boxes["glencoe"]
    assert html.count("Not generated yet") == 1


def test_without_a_dataset_every_format_is_offered(test_app, store):
    with test_app.test_request_context("/"):
        html = render_template_string(MENU, dataset=None)

    boxes = _boxes(html)
    assert set(boxes) == {"uvl", "glencoe"}
    assert all("checked" in box for box in boxes.values())
    assert "Not generated yet" not in html


def test_the_answer_is_kept_for_a_while(test_app, store):
    with test_app.app_context():
        assert downloads.ready_formats(_Dataset()) == {"uvl"}
        assert downloads.ready_formats(_Dataset()) == {"uvl"}
    assert _Files.calls == 1
