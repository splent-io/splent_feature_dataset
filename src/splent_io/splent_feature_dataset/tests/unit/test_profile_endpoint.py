"""The "Add myself" button reads the signed-in user from the profile feature.

The profile feature serves /api/v1/profile/me, and the button asks that
endpoint whatever else the product installs. A product without it answers
404, which the script treats as "nothing to fill in" rather than an error.
"""

from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2]
SCRIPT = PACKAGE / "assets" / "js" / "authors.js"
FORM = PACKAGE / "templates" / "dataset" / "create_and_edit_dataset.html"


def test_the_author_form_asks_the_profile_feature():
    text = SCRIPT.read_text()
    assert "/api/v1/profile/me" in text
    assert "'/api/me'" not in text


def test_only_the_author_script_asks():
    # The edit form asked the endpoint a second time from an inline script
    # of its own, to stop a duplicate before authors.js added it. authors.js
    # checks the list itself now, in both forms.
    text = FORM.read_text()
    assert "/api/v1/profile/me" not in text
    assert "'/api/me'" not in text


def test_a_missing_profile_endpoint_is_not_an_error():
    assert "res.status !== 404" in SCRIPT.read_text()
