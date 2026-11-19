"""The QR dialog of the DOI pills is on no page until a QR button asks.

The layout.scripts hook used to add the dialog to every page of the
product, the admin panel's too, where its <h2> broke the heading hierarchy
theme keeps there: one page heading, and section headings a size below it.
assets/js/layout.js now builds the dialog the first time a QR button is
pressed, in the words the hook puts on its script tag, and opens the same
one for the next buttons. A browser without <dialog> gets none, and the
button, a link to the PNG, shows the code instead.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

DOI_PAGE = "/doi/10.1234/test1/"
LAYOUT_JS = Path(__file__).resolve().parents[2] / "assets" / "js" / "layout.js"
LAYOUT_JS_URL = "/dataset/js/layout.js"
WORDS = {
    "data-qr-title": "Dataset QR",
    "data-qr-close": "Close",
    "data-qr-image-alt": "QR code of the dataset DOI",
    "data-qr-download-as": "Download as",
}


def _setup(test_client, make_user, make_dataset):
    with test_client.application.app_context():
        return make_dataset(make_user()).id


@pytest.fixture
def spanish(test_client, monkeypatch):
    """The test client, reading the pages in Spanish."""
    app = test_client.application
    supported = list(app.config.get("BABEL_SUPPORTED_LOCALES") or ["en"])
    monkeypatch.setitem(app.config, "BABEL_SUPPORTED_LOCALES", [*supported, "es"])
    with test_client.session_transaction() as session:
        session["locale"] = "es"
    return test_client


# ── The pages ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "page", ["/", DOI_PAGE, "/datasets/list", "/datasets/upload", "/login"]
)
def test_no_page_carries_the_qr_dialog(
    test_client, make_user, make_dataset, login, page
):
    # The home and the dataset page draw QR buttons, the others none.
    _setup(test_client, make_user, make_dataset)
    if page != "/login":
        login()

    response = test_client.get(page)
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert 'id="datasetQrModal"' not in body
    assert "dataset-qr-dialog" not in body


@pytest.mark.dois
@pytest.mark.parametrize("page", ["/", DOI_PAGE])
def test_the_pages_with_a_qr_button_load_the_script_that_builds_it(
    test_client, make_user, make_dataset, page, provider
):
    # The provider mints DOIs, so the dialog names the DOI (DATASET_QR's
    # words name the identifier on a hub of identifiers of its own).
    dataset_id = _setup(test_client, make_user, make_dataset)

    body = test_client.get(page).get_data(as_text=True)

    assert f'data-dataset-id="{dataset_id}"' in body
    assert "dataset-qr-trigger" in body
    assert f'<script src="{LAYOUT_JS_URL}' in body
    for attribute, word in WORDS.items():
        assert f'{attribute}="{word}"' in body


@pytest.mark.dois
def test_the_dialog_speaks_the_language_of_the_page(
    spanish, make_user, make_dataset, provider
):
    _setup(spanish, make_user, make_dataset)

    body = spanish.get(DOI_PAGE).get_data(as_text=True)

    assert 'data-qr-title="QR del dataset"' in body
    assert 'data-qr-close="Cerrar"' in body
    assert 'data-qr-image-alt="Código QR del DOI del dataset"' in body
    assert 'data-qr-download-as="Descargar como"' in body


def test_the_dialog_is_a_native_one_in_any_shell(test_client):
    # A Bootstrap modal shows as plain markup under the footer of a shell
    # without Bootstrap. A <dialog> stays hidden until it is opened.
    script = test_client.get(LAYOUT_JS_URL).get_data(as_text=True)

    assert "element('dialog'" in script
    assert "dialog.showModal()" in script
    assert "bootstrap.Modal" not in script
    assert "innerHTML" not in script


# ── The script, in a stand-in page ──────────────────────────────────────────

# Runs layout.js in a page that answers what the script asks of the DOM,
# clicks the QR buttons the scenario names, and prints what the page held
# before the first click and what each click left: whether it kept the
# browser from following the link, how many dialogs the page holds, and the
# dialog as a tree.
_QR_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const scenario = JSON.parse(process.argv[3]);

class Element {
    constructor(tagName, namespaceURI) {
        this.tagName = tagName;
        this.namespaceURI = namespaceURI || null;
        this.attributes = {};
        this.children = [];
    }
    setAttribute(name, value) { this.attributes[name] = String(value); }
    append(...nodes) {
        nodes.forEach((node) => this.children.push(typeof node === "string" ? { text: node } : node));
    }
    set textContent(text) { this.children = [{ text: String(text) }]; }
    find(id) {
        if (this.attributes.id === id) return this;
        for (const child of this.children) {
            const found = child instanceof Element ? child.find(id) : null;
            if (found) return found;
        }
        return null;
    }
}

const listeners = {};
const body = new Element("body");
const document = {
    readyState: "complete",
    body,
    currentScript: scenario.words ? { dataset: scenario.words } : null,
    addEventListener: (type, fn) => (listeners[type] = listeners[type] || []).push(fn),
    querySelectorAll: () => [],
    querySelector: () => null,
    getElementById: (id) => body.find(id),
    createElement: (tagName) => {
        const element = new Element(tagName);
        if (tagName === "dialog" && scenario.dialogs) {
            element.open = false;
            element.opened = 0;
            element.showModal = function () { this.open = true; this.opened += 1; };
        }
        return element;
    },
    createElementNS: (namespaceURI, tagName) => new Element(tagName, namespaceURI),
};
const window = { addEventListener() {}, location: { origin: "http://localhost" } };
if (scenario.dialogs) window.HTMLDialogElement = function HTMLDialogElement() {};

const context = vm.createContext({ document, window, navigator: {}, setTimeout, URL });
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), context);

const tree = (node) => node instanceof Element
    ? {
        tag: node.tagName,
        ns: node.namespaceURI,
        attributes: node.attributes,
        src: node.src || null,
        href: node.href || null,
        open: node.open || false,
        opened: node.opened || 0,
        children: node.children.map(tree),
    }
    : node.text;

const before = body.children.length;
const clicks = scenario.clicks.map(({ id, doi }) => {
    const button = { dataset: { datasetId: String(id), doiUrl: doi } };
    button.closest = (selector) => (selector === ".dataset-qr-trigger" ? button : null);
    let followed = true;
    (listeners.click || []).forEach((fn) => fn({ target: button, preventDefault: () => (followed = false) }));
    const dialog = document.getElementById("datasetQrModal");
    const left = {
        followed,
        dialogs: body.children.filter((node) => node.tagName === "dialog").length,
        dialog: dialog ? tree(dialog) : null,
    };
    // The reader closes it before the next button.
    if (dialog) dialog.open = false;
    return left;
});
process.stdout.write(JSON.stringify({ before, clicks }));
"""


def _node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    return node


def _press(tmp_path, clicks, words=None, dialogs=True):
    """What a page where layout.js runs holds before the first press of a QR
    button ("before", its number of nodes), and what each press leaves."""
    harness = tmp_path / "qr_harness.js"
    harness.write_text(_QR_HARNESS)
    scenario = {"clicks": clicks, "words": words, "dialogs": dialogs}

    result = subprocess.run(
        [_node(), str(harness), str(LAYOUT_JS), json.dumps(scenario)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "NODE_OPTIONS": ""},
    )

    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _find(node, id_):
    if isinstance(node, str):
        return None
    if node["attributes"].get("id") == id_:
        return node
    for child in node["children"]:
        found = _find(child, id_)
        if found:
            return found
    return None


def _text(node):
    if isinstance(node, str):
        return node
    return "".join(_text(child) for child in node["children"])


def _elements(node, tag):
    if isinstance(node, str):
        return []
    found = [node] if node["tag"] == tag else []
    for child in node["children"]:
        found += _elements(child, tag)
    return found


SPANISH = {
    "qrTitle": "QR del dataset",
    "qrClose": "Cerrar",
    "qrImageAlt": "Código QR del DOI del dataset",
    "qrDownloadAs": "Descargar como",
}


def test_a_qr_button_builds_the_dialog_and_opens_it(tmp_path):
    doi = "https://doi.org/10.1234/test1"

    pressed = _press(tmp_path, [{"id": 7, "doi": doi}], words=SPANISH)
    (press,) = pressed["clicks"]

    assert pressed["before"] == 0
    assert press["followed"] is False
    assert press["dialogs"] == 1
    dialog = press["dialog"]
    assert dialog["open"] is True
    assert dialog["attributes"]["class"] == "dataset-qr-dialog"
    assert dialog["attributes"]["aria-labelledby"] == "datasetQrModalLabel"
    title = _find(dialog, "datasetQrModalLabel")
    assert title["tag"] == "h2"
    assert _text(title) == "QR del dataset"
    (close,) = _elements(dialog, "button")
    assert close["attributes"]["aria-label"] == "Cerrar"
    assert close["attributes"]["type"] == "submit"
    assert _elements(dialog, "form")[0]["attributes"]["method"] == "dialog"
    (icon,) = _elements(close, "svg")
    assert icon["ns"] == "http://www.w3.org/2000/svg"
    assert icon["attributes"]["aria-hidden"] == "true"
    assert len(_elements(icon, "line")) == 2
    image = _find(dialog, "datasetQrModalImage")
    assert image["attributes"]["alt"] == "Código QR del DOI del dataset"
    assert image["src"].startswith("/datasets/7/qr?format=png")
    url = _find(dialog, "datasetQrModalUrl")
    assert (_text(url), url["href"]) == (doi, doi)
    assert "Descargar como" in _text(dialog)
    for format_ in ("png", "svg", "jpg"):
        link = _find(dialog, f"datasetQrDownload{format_.capitalize()}")
        assert link["href"] == f"/datasets/7/qr?format={format_}&download=1"
        assert _text(link) == format_.upper()


def test_the_next_qr_button_opens_the_same_dialog(tmp_path):
    first, second = _press(
        tmp_path,
        [{"id": 7, "doi": "https://doi.org/a"}, {"id": 9, "doi": "https://doi.org/b"}],
        words=SPANISH,
    )["clicks"]

    assert first["dialogs"] == second["dialogs"] == 1
    assert second["followed"] is False
    assert second["dialog"]["opened"] == 2
    assert _find(second["dialog"], "datasetQrModalImage")["src"].startswith(
        "/datasets/9/qr?format=png"
    )
    assert _text(_find(second["dialog"], "datasetQrModalUrl")) == "https://doi.org/b"


def test_a_page_whose_script_tag_carries_no_words_gets_them_in_english(tmp_path):
    (press,) = _press(tmp_path, [{"id": 7, "doi": "https://doi.org/a"}])["clicks"]

    dialog = press["dialog"]
    assert _text(_find(dialog, "datasetQrModalLabel")) == "Dataset QR"
    assert _elements(dialog, "button")[0]["attributes"]["aria-label"] == "Close"
    image = _find(dialog, "datasetQrModalImage")
    assert image["attributes"]["alt"] == "QR code of the dataset DOI"
    assert "Download as" in _text(dialog)


def test_without_dialogs_a_qr_button_follows_its_link_to_the_png(tmp_path):
    (press,) = _press(
        tmp_path, [{"id": 7, "doi": "https://doi.org/a"}], words=SPANISH, dialogs=False
    )["clicks"]

    assert press == {"followed": True, "dialogs": 0, "dialog": None}
