"""The formats a dataset does not have yet are offered disabled."""

from flask import render_template_string

from splent_io.splent_feature_dataset import downloads

MENU = """{% from "dataset/_format_menu.html" import format_menu %}
{{ format_menu("/x", dataset) }}"""


class _Dataset:
    id = 987654


def _boxes(html):
    import re

    return {
        re.search(r'value="([^"]+)"', box).group(1): box
        for box in re.findall(r"<input[^>]*download-format-checkbox[^>]*>", html)
    }


def test_a_format_it_lacks_is_disabled_and_says_so(test_app, monkeypatch):
    monkeypatch.setattr(downloads, "available_formats", lambda: ["uvl", "glencoe"])
    test_app.jinja_env.globals["ready_formats"] = lambda dataset: {"uvl"}
    test_app.jinja_env.globals["download_formats"] = downloads.download_formats
    with test_app.test_request_context("/"):
        html = render_template_string(MENU, dataset=_Dataset())

    boxes = _boxes(html)
    assert "checked" in boxes["uvl"] and "disabled" not in boxes["uvl"]
    assert "disabled" in boxes["glencoe"] and "checked" not in boxes["glencoe"]
    assert html.count("Not generated yet") == 1


def test_without_a_dataset_every_format_is_offered(test_app, monkeypatch):
    monkeypatch.setattr(downloads, "available_formats", lambda: ["uvl", "glencoe"])
    test_app.jinja_env.globals["download_formats"] = downloads.download_formats
    with test_app.test_request_context("/"):
        html = render_template_string(MENU, dataset=None)

    assert all("checked" in box for box in _boxes(html).values())
    assert "Not generated yet" not in html


def test_the_answer_is_kept_for_a_while(test_app, monkeypatch):
    class Files:
        calls = 0

        def formats_of(self, dataset):
            Files.calls += 1
            return {"uvl"}

    monkeypatch.setattr(downloads, "storage", Files)
    stored = {}
    monkeypatch.setattr(
        downloads,
        "_cache",
        type(
            "Cache",
            (),
            {
                "get": staticmethod(stored.get),
                "set": staticmethod(lambda k, v, ttl=None: stored.__setitem__(k, v)),
            },
        ),
    )
    with test_app.app_context():
        assert downloads.ready_formats(_Dataset()) == {"uvl"}
        assert downloads.ready_formats(_Dataset()) == {"uvl"}
    assert Files.calls == 1
