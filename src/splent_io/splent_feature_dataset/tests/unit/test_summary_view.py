"""The summary step of the upload and edit forms shows its values as text.

On the edit page the summary shows what the dataset holds, and a dataset
can come from another account through an ownership transfer, so a title,
a description, a tag or an author name there may be markup somebody else
wrote. assets/js/summary_view.js builds the summary from elements and
text. The suite has no browser, so it runs in node against a stand-in for
the page that records every string given to innerHTML.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SUMMARY_VIEW_JS = (
    Path(__file__).resolve().parents[2] / "assets" / "js" / "summary_view.js"
)

HOSTILE = "<img src=x onerror=alert(1)><script>alert(2)</script>"

_HARNESS = r"""
import { readFileSync } from "fs";
import { pathToFileURL } from "url";
const markup = [];

class FakeElement {
    constructor(tag) {
        this.tagName = String(tag).toUpperCase();
        this.className = "";
        this.childNodes = [];
    }
    append(...nodes) {
        for (const node of nodes) this.childNodes.push(typeof node === "string" ? { text: node } : node);
    }
    get textContent() {
        return this.childNodes.map((node) => (node.text !== undefined ? node.text : node.textContent)).join("");
    }
    set textContent(value) { this.childNodes = [{ text: String(value) }]; }
    get innerHTML() { return this.html || ""; }
    set innerHTML(value) { markup.push(String(value)); this.html = String(value); this.childNodes = []; }
    insertAdjacentHTML(position, value) { markup.push(String(value)); }
    toJSON() { return { tag: this.tagName.toLowerCase(), class: this.className, children: this.childNodes }; }
}

const doc = { createElement: (tag) => new FakeElement(tag) };
const { buildSummary } = await import(pathToFileURL(process.argv[2]).href);
const summary = JSON.parse(readFileSync(process.argv[3], "utf8"));
process.stdout.write(JSON.stringify({ markup, nodes: buildSummary(doc, summary) }));
"""


def _node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    return node


def _summary(tmp_path, **values):
    summary = {
        "datasetType": "Draft",
        "isAnonymousUpload": False,
        "title": "A title",
        "description": "A description",
        "publicationType": "Book",
        "publicationDoi": "10.1000/xyz",
        "tags": ["uvl"],
        "authors": [
            {"name": "Ada Lovelace", "affiliation": "Engine", "orcid": "No ORCID"}
        ],
        **values,
    }
    harness = tmp_path / "harness.mjs"
    harness.write_text(_HARNESS)
    data = tmp_path / "summary.json"
    data.write_text(json.dumps(summary))
    result = subprocess.run(
        [_node(), str(harness), str(SUMMARY_VIEW_JS), str(data)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "NODE_OPTIONS": ""},
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _walk(node):
    yield node
    for child in node.get("children", []):
        yield from _walk(child)


def _text(node):
    if "text" in node:
        return node["text"]
    return "".join(_text(child) for child in node.get("children", []))


def test_stored_values_show_as_text(tmp_path):
    drawn = _summary(
        tmp_path,
        title=f"Title {HOSTILE}",
        description=f"Description {HOSTILE}",
        publicationDoi=f"javascript:{HOSTILE}",
        tags=[f"tag {HOSTILE}"],
        authors=[{"name": f"Ada {HOSTILE}", "affiliation": HOSTILE, "orcid": HOSTILE}],
    )

    assert drawn["markup"] == []
    lines = [_text(node) for node in drawn["nodes"]]
    assert f"Title: Title {HOSTILE}" in lines
    assert f"Description:Description {HOSTILE}" in lines
    assert f"Publication DOI: javascript:{HOSTILE}" in lines
    assert f"Tags: tag {HOSTILE}" in lines
    assert f"Name: Ada {HOSTILE}" in _text(drawn["nodes"][-1])
    tags = {
        node.get("tag")
        for top in drawn["nodes"]
        for node in _walk(top)
        if "tag" in node
    }
    assert not tags & {"img", "script", "a"}


def test_the_summary_keeps_its_layout(tmp_path):
    drawn = _summary(tmp_path)

    assert [node["tag"] for node in drawn["nodes"]] == [
        "h3",
        "p",
        "p",
        "div",
        "p",
        "p",
        "p",
        "h4",
        "ul",
    ]
    assert _text(drawn["nodes"][1]) == "Dataset Type:Draft"
    badges = [
        node
        for node in _walk(drawn["nodes"][6])
        if node.get("class") == "badge bg-primary me-1"
    ]
    assert [_text(badge) for badge in badges] == ["uvl"]


def test_the_description_has_a_place_for_its_preview(tmp_path):
    """The stepper draws the description as the dataset page will
    (editor.drawDescription) into the element that holds its text."""
    drawn = _summary(tmp_path, description="**Bold** and\n\n- a list")

    places = [
        node
        for top in drawn["nodes"]
        for node in _walk(top)
        if "dataset-summary-description" in node.get("class", "").split()
    ]
    assert [_text(place) for place in places] == ["**Bold** and\n\n- a list"]


def test_an_anonymous_upload_hides_its_authors(tmp_path):
    drawn = _summary(tmp_path, isAnonymousUpload=True)

    lines = [_text(node) for node in drawn["nodes"]]
    assert "Anonymous upload: enabled." in lines
    assert (
        lines[-1] == "Anonymous: Enabled. Author details will be hidden in publication."
    )
    assert "Ada Lovelace" not in "".join(lines)
