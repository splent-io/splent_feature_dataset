"""Mustache, SortableJS and Tagify are npm dependencies the feature's
bundles ship (SD-01), and nothing of them is vendored.

They were copies in assets/vendor/npm, which the legacy webpack.config.js
resolved first. Bootstrap is the shell's, a peer, and the scripts the pages
ran inline are the bundles' now: the templates hold none.
"""

import json
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2]
ROOT = PACKAGE.parents[2]
FRONTEND = json.loads((ROOT / "frontend" / "package.json").read_text())

# A <script> the browser runs: one without src that is no data block (the
# settings' JSON, the authors' Mustache template).
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\b(?:src|type)=)[^>]*>")


def test_the_libraries_are_dependencies_of_frontend():
    assert FRONTEND["dependencies"] == {
        "@github/markdown-toolbar-element": "2.2.3",
        "@yaireo/tagify": "4.38.0",
        "mustache": "4.2.0",
        "sortablejs": "1.15.6",
    }
    assert FRONTEND["splent"]["entries"] == {
        "dataset": "./js/scripts.js",
        "landing": "./js/landing.js",
        "my_datasets": "./js/my_datasets.js",
    }
    assert not (PACKAGE / "assets" / "vendor" / "npm").exists()
    assert not (PACKAGE / "assets" / "js" / "webpack.config.js").exists()


def test_bootstrap_is_the_shells():
    assert FRONTEND["peerDependencies"] == {"bootstrap": "^5.2.0"}
    assert FRONTEND["splent"]["shell"] == {"bootstrap-css": "^5.2.0"}
    for name in ("landing.js", "my_datasets.js"):
        source = (PACKAGE / "assets" / "js" / name).read_text()
        assert "from 'bootstrap';" in source, name
        assert "bootstrap." not in source, name


def test_the_templates_run_no_inline_script():
    found = [
        f"{path.relative_to(PACKAGE)}: {match.group()}"
        for path in sorted((PACKAGE / "templates").rglob("*.html"))
        for match in INLINE_SCRIPT.finditer(path.read_text())
    ]

    assert not found, "inline scripts left:\n" + "\n".join(found)
