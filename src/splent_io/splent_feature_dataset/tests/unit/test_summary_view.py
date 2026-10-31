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
        this.dataset = {};
        this.attributes = {};
    }
    setAttribute(name, value) { this.attributes[name] = String(value); }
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
    toJSON() {
        return {
            tag: this.tagName.toLowerCase(), class: this.className, children: this.childNodes,
            href: this.href, data: this.dataset, attrs: this.attributes,
        };
    }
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
        "steps": {"type": 1, "files": 2, "info": 3, "authors": 4},
        "datasetType": "Draft",
        "isAnonymousUpload": False,
        "files": ["a.uvl", "b.uvl"],
        "filesNoun": "UVL files",
        "filesTitle": "UVL files",
        "title": "A title",
        "description": "A description",
        "publicationType": "Book",
        "publicationDoi": "10.1000/xyz",
        "tags": ["uvl"],
        "license": "Creative Commons Attribution 4.0 International",
        "authors": [
            {
                "name": "Ada Lovelace",
                "affiliation": "Engine",
                "orcid": "0000-0002-1825-0097",
            }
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


def _all(drawn):
    return [node for top in drawn["nodes"] for node in _walk(top)]


def _rows(drawn):
    """{label: value text} of every row of the review."""
    rows = {}
    for node in _all(drawn):
        if node.get("class") == "dataset-review-row":
            term, detail = node["children"]
            rows[_text(term)] = _text(detail)
    return rows


def test_stored_values_show_as_text(tmp_path):
    drawn = _summary(
        tmp_path,
        title=f"Title {HOSTILE}",
        description=f"Description {HOSTILE}",
        publicationDoi=f"javascript:{HOSTILE}",
        tags=[f"tag {HOSTILE}"],
        authors=[{"name": f"Ada {HOSTILE}", "affiliation": HOSTILE, "orcid": ""}],
    )

    assert drawn["markup"] == []
    rows = _rows(drawn)
    assert rows["Title"] == f"Title {HOSTILE}"
    assert rows["Description"] == f"Description {HOSTILE}"
    assert rows["Publication DOI"] == f"javascript:{HOSTILE}"
    assert rows["Tags"] == f"tag {HOSTILE}"
    assert f"Ada {HOSTILE}" in rows["In order"]
    tags = {node.get("tag") for node in _all(drawn) if "tag" in node}
    assert not tags & {"img", "script"}
    # A javascript: DOI is no link.
    assert not [
        n
        for n in _all(drawn)
        if n.get("tag") == "a" and "javascript" in (n.get("href") or "")
    ]


def test_the_review_has_a_block_per_step_with_its_change_button(tmp_path):
    drawn = _summary(tmp_path)

    blocks = [n for n in drawn["nodes"] if n.get("class") == "dataset-review-block"]
    titles = [
        _text(n)
        for block in blocks
        for n in _walk(block)
        if n.get("class") == "dataset-review-title"
    ]
    assert titles == ["Visibility", "UVL files", "Information", "Authors"]
    steps = [
        n["data"].get("reviewStep") for n in _all(drawn) if n.get("tag") == "button"
    ]
    assert steps == ["1", "2", "3", "4"]


def test_the_edit_page_has_no_files_block(tmp_path):
    drawn = _summary(
        tmp_path, steps={"type": 1, "files": None, "info": 3, "authors": 4}
    )

    assert "UVL files" not in [
        _text(n) for n in _all(drawn) if n.get("class") == "dataset-review-title"
    ]


def test_a_doi_links_to_doi_org_and_the_license_is_said(tmp_path):
    drawn = _summary(tmp_path, publicationDoi="https://doi.org/10.1145/3646548.3672589")

    links = [n["href"] for n in _all(drawn) if n.get("tag") == "a"]
    assert "https://doi.org/10.1145/3646548.3672589" in links
    assert "https://orcid.org/0000-0002-1825-0097" in links
    assert _rows(drawn)["License"] == "Creative Commons Attribution 4.0 International"


def test_empty_values_are_said_in_words(tmp_path):
    drawn = _summary(tmp_path, publicationType="", publicationDoi="", tags=[])

    rows = _rows(drawn)
    assert rows["Publication type"] == "Not selected"
    assert rows["Publication DOI"] == "None"
    assert rows["Tags"] == "None"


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

    text = "".join(_text(n) for n in drawn["nodes"])
    assert "Anonymous. The dataset names nobody" in text
    assert "Ada Lovelace" not in text
    assert "Authors" not in [
        _text(n) for n in _all(drawn) if n.get("class") == "dataset-review-title"
    ]
