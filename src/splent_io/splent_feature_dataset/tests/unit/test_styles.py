"""What assets/css/dataset.css must hold for the feature's pages to draw.

- The skeleton placeholders of the loading states (the dataset card explore
  draws while its results load, and the workbench of features that require
  dataset) come from this file, not from the product's styles.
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


def test_every_skeleton_class_the_templates_draw_is_defined_here():
    drawn = set()
    for path in (PACKAGE / "templates").rglob("*.html"):
        for classes in re.findall(r'class="([^"]*)"', path.read_text(encoding="utf-8")):
            drawn |= {c for c in classes.split() if c.startswith("skeleton")}
    defined = {
        c
        for selector, _ in _rules()
        for c in re.findall(r"\.(skeleton[\w-]*)", selector)
    }

    assert {"skeleton", "skeleton-line"} <= drawn
    assert drawn <= defined, f"drawn but not styled: {sorted(drawn - defined)}"
    assert {"sm", "lg", "xl"} <= {
        size
        for selector, _ in _rules()
        for size in re.findall(r"\.skeleton-line\.(\w+)", selector)
    }
    _keyframes("skeleton-shimmer")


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
