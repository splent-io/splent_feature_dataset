"""What assets/css/dataset.css must hold for the feature's pages to draw.

- AdminKit slides every open .dropdown-menu in with a transform animation
  that fills forwards, which beats the inline transform Popper places a menu
  with. The format menus Popper places swap it for one that moves nothing,
  or they open at the corner of their containing block.
"""

import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2]
CSS = (PACKAGE / "assets" / "css" / "dataset.css").read_text(encoding="utf-8")


def _rules():
    """(selector, body) of each plain rule, comments left out."""
    text = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    text = re.sub(r"@keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", text)
    return [(s.strip(), b) for s, b in re.findall(r"([^{}]+)\{([^{}]*)\}", text)]


def _keyframes(name):
    match = re.search(
        rf"@keyframes\s+{re.escape(name)}\s*\{{((?:[^{{}}]*\{{[^{{}}]*\}})*[^{{}}]*)\}}",
        CSS,
    )
    assert match, f"no @keyframes {name}"
    return match.group(1)


def test_the_format_menus_popper_places_move_nothing_as_they_open():
    placed = [
        body
        for selector, body in _rules()
        if ".dataset-format-menu" in selector
        and ".show" in selector
        and "[data-popper-placement]" in selector
    ]

    assert placed, "no rule for the format menus Popper places"
    animation = re.search(r"animation-name:\s*([\w-]+)", placed[0])
    assert animation, "the rule keeps AdminKit's animation"
    assert "transform" not in _keyframes(animation.group(1))
