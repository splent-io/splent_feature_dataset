"""The home section's download menus and the script of the layout.

Each menu of the top datasets section is a <details> holding a plain form.
They share one name, so opening one closes the others. A menu sends a
hidden field with its formats, so one sent with no format ticked is refused
with a message instead of downloading every format, which a link without
formats still means. assets/js/layout.js keeps its Download button disabled
while nothing is ticked, and holds the QR dialog and copy handlers that were
inline scripts of the layout.scripts hook.
"""

import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

from splent_io.splent_feature_dataset.services import DataSetService


class _Page(HTMLParser):
    """The elements of some markup and the text of its scripts."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.scripts = []
        self._script = None

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, {name: value or "" for name, value in attrs}))
        if tag == "script":
            self._script = []

    def handle_endtag(self, tag):
        if tag == "script" and self._script is not None:
            self.scripts.append("".join(self._script))
            self._script = None

    def handle_data(self, data):
        if self._script is not None:
            self._script.append(data)


def _read(html):
    page = _Page()
    page.feed(html)
    page.close()
    return page


def _setup(test_client, make_user, make_dataset, **kwargs):
    with test_client.application.app_context():
        user = make_user()
        dataset = make_dataset(user, **kwargs)
        return user.id, dataset.id


def _home_section(test_client):
    from splent_io.splent_feature_dataset.hooks import home_datasets

    with test_client.application.test_request_context("/"):
        return str(home_datasets())


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "uploads"))
    return tmp_path


# ── The home section's download menus ───────────────────────────────────────


def test_the_home_download_menus_open_one_at_a_time(
    test_client, make_user, make_dataset
):
    with test_client.application.app_context():
        user = make_user()
        make_dataset(user)
        make_dataset(user, doi="10.1234/test2", title="Second dataset")

    menus = [
        attributes
        for tag, attributes in _read(_home_section(test_client)).elements
        if tag == "details"
    ]

    assert len(menus) == 2
    names = {menu.get("name") for menu in menus}
    assert len(names) == 1 and names != {None} and names != {""}


def _home_form(test_client):
    html = _home_section(test_client)
    action = re.search(r'<form[^>]*action="([^"]+)"', html).group(1)
    hidden = dict(
        re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', html)
    )
    return action, hidden


def test_a_home_menu_sent_with_no_format_is_refused(
    test_client, make_user, make_dataset, storage
):
    _setup(test_client, make_user, make_dataset)
    action, hidden = _home_form(test_client)

    # What the browser sends for the form with every box unticked.
    response = test_client.get(action, query_string=hidden)

    assert hidden, "the menu says it offered formats"
    assert response.status_code == 400
    assert response.mimetype == "text/plain"
    assert response.get_data(as_text=True) == "Choose at least one format to download."


def test_a_link_without_formats_still_asks_for_every_format(
    test_client, make_user, make_dataset, monkeypatch
):
    _, dataset_id = _setup(test_client, make_user, make_dataset)
    asked = []

    def zip_from_storage(self, dataset, formats=None):
        asked.append(formats)
        return None

    monkeypatch.setattr(DataSetService, "zip_from_storage", zip_from_storage)

    test_client.get(f"/datasets/download/{dataset_id}")

    assert asked == [None]


@pytest.fixture
def spanish(test_client, monkeypatch):
    app = test_client.application
    supported = list(app.config.get("BABEL_SUPPORTED_LOCALES") or ["en"])
    monkeypatch.setitem(app.config, "BABEL_SUPPORTED_LOCALES", [*supported, "es"])
    with test_client.session_transaction() as session:
        session["locale"] = "es"
    return test_client


def test_the_empty_choice_is_refused_in_spanish(spanish, make_user, make_dataset):
    _, dataset_id = _setup(spanish, make_user, make_dataset)

    response = spanish.get(
        f"/datasets/download/{dataset_id}", query_string={"formats_chosen": "1"}
    )

    assert response.status_code == 400
    assert (
        response.get_data(as_text=True) == "Elige al menos un formato para descargar."
    )


# ── The layout's script ─────────────────────────────────────────────────────

LAYOUT_JS = Path(__file__).resolve().parents[2] / "assets" / "js" / "layout.js"
LAYOUT_JS_URL = "/dataset/js/layout.js"


def _layout_scripts(test_client):
    from splent_io.splent_feature_dataset.hooks import dataset_layout_scripts

    with test_client.application.test_request_context("/"):
        return str(dataset_layout_scripts())


def test_the_layout_hook_loads_the_features_script_and_runs_none_inline(
    test_client,
):
    html = _layout_scripts(test_client)
    page = _read(html)

    scripts = [attributes for tag, attributes in page.elements if tag == "script"]
    assert [script["src"].split("?")[0] for script in scripts] == [LAYOUT_JS_URL]
    assert page.scripts == [""]
    assert not any(
        name.startswith("on") for _, attributes in page.elements for name in attributes
    )


def test_the_layout_script_is_served_with_the_dialog_and_copy_handlers(test_client):
    response = test_client.get(LAYOUT_JS_URL)

    assert response.status_code == 200
    script = response.get_data(as_text=True)
    assert "dialog.showModal()" in script
    assert "function copyText(id, button)" in script
    assert "closest('[data-copy-target]')" in script
    # Bootstrap's tooltip only when the shell has it.
    assert "window.bootstrap && bootstrap.Tooltip" in script


# Runs layout.js against a home section form of two format boxes and reports
# whether its Download button is disabled after each change. The page is a
# stand-in that answers the few lookups the script makes.
_HOME_MENU_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const listeners = {};
const submit = { disabled: false };
const form = {};
const boxes = [true, true].map((checked) => ({
    checked,
    closest: (selector) => (selector.includes("datasets-home-download-menu") ? form : null),
}));
form.querySelector = (selector) => (selector.includes("submit") ? submit : null);
form.querySelectorAll = (selector) => (selector.includes("formats") ? boxes : []);
const document = {
    readyState: "complete",
    addEventListener: (type, fn) => (listeners[type] = listeners[type] || []).push(fn),
    querySelectorAll: (selector) =>
        selector.includes("datasets-home-download-menu") ? [form] : [],
    querySelector: () => null,
    getElementById: () => null,
};
const window = { addEventListener() {}, location: { origin: "http://localhost" } };
const context = vm.createContext({ document, window, navigator: {}, setTimeout, URL });
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), context);
const change = (box) => (listeners.change || []).forEach((fn) => fn({ target: box }));
const states = { all: submit.disabled };
boxes.forEach((box) => (box.checked = false));
change(boxes[0]);
states.none = submit.disabled;
boxes[1].checked = true;
change(boxes[1]);
states.one = submit.disabled;
process.stdout.write(JSON.stringify(states));
"""


def _node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    return node


def test_the_home_download_button_waits_for_a_ticked_format(tmp_path):
    harness = tmp_path / "harness.js"
    harness.write_text(_HOME_MENU_HARNESS)

    result = subprocess.run(
        [_node(), str(harness), str(LAYOUT_JS)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "NODE_OPTIONS": ""},
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"all": False, "none": True, "one": False}
