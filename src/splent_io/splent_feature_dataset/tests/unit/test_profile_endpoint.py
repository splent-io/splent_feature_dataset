"""The "Add myself" button reads the signed-in user from the profile feature.

It called /api/me, an endpoint only a product specific refinement ever
served, so in any other product the button answered with an error dialog.
The profile feature serves /api/v1/profile/me; a product without it answers
404, which the script treats as "nothing to fill in" rather than an error.
"""

from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2]
SOURCES = (
    PACKAGE / "assets" / "js" / "authors.js",
    PACKAGE / "templates" / "dataset" / "create_and_edit_dataset.html",
)


def test_the_author_form_asks_the_profile_feature():
    for source in SOURCES:
        text = source.read_text()
        assert "/api/v1/profile/me" in text, source.name
        assert "'/api/me'" not in text, source.name


def test_a_missing_profile_endpoint_is_not_an_error():
    script = SOURCES[0].read_text()
    assert "res.status !== 404" in script
