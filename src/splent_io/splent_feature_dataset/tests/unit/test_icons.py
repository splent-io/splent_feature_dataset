"""The icons the feature's templates ask for, which the framework's icon()
draws from the set splent_feature_icons registers.

icon() draws a name its set does not have as an empty svg, which shows
nothing and fails no page, so a misspelt icon would go unseen: the
functional test_every_icon_asked_for_is_in_the_set checks each name these
find against the set.
"""

import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2]
TEMPLATES = PACKAGE / "templates"

# icon('name' ...), and the (value, label, icon) rows of the upload form's
# dataset types, which reach icon() through a variable.
ASKED = (
    re.compile(r"""\bicon\(\s*['"]([a-z0-9-]+)['"]"""),
    re.compile(r"""\(\s*'\w+',\s*'[^']+',\s*'([a-z0-9-]+)'\s*\)"""),
)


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


def test_no_template_draws_an_icon_by_hand():
    drawn = [
        path.relative_to(TEMPLATES).as_posix()
        for path in TEMPLATES.rglob("*.html")
        if re.search(r"<svg\b", path.read_text())
    ]

    assert drawn == [], f"draw these with icon(): {drawn}"
