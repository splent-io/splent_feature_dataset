"""Every icon the feature's templates ask for is drawn by dataset/_icons.html.

The macro draws a name it does not know as an empty svg, which shows
nothing and fails no page, so a misspelt or missing icon would go unseen.
"""

import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2]
TEMPLATES = PACKAGE / "templates"

DRAWN = re.compile(r'^\s+"([a-z0-9-]+)":', re.M)
# icon('name' ...), and the (value, label, icon) rows of the upload form's
# dataset types, which reach the macro through a variable.
ASKED = (
    re.compile(r"""\bicon\(\s*['"]([a-z0-9-]+)['"]"""),
    re.compile(r"""\(\s*'\w+',\s*'[^']+',\s*'([a-z0-9-]+)'\s*\)"""),
)


def drawn():
    return set(DRAWN.findall((TEMPLATES / "dataset" / "_icons.html").read_text()))


def asked():
    names = {}
    for path in TEMPLATES.rglob("*.html"):
        text = path.read_text()
        for pattern in ASKED:
            for name in pattern.findall(text):
                names.setdefault(name, path.relative_to(TEMPLATES).as_posix())
    return names


def test_the_check_finds_the_icons_of_the_pages():
    names = asked()

    assert names["trash-2"] == "dataset/list_datasets.html"
    assert names["eye-off"] == "dataset/create_and_edit_dataset.html"
    assert names["wifi-off"] == "dataset/view_dataset.html"


def test_every_icon_asked_for_is_drawn():
    missing = {name: page for name, page in asked().items() if name not in drawn()}

    assert missing == {}


def test_the_macro_draws_no_icon_nobody_asks_for():
    assert drawn() - set(asked()) == set()
