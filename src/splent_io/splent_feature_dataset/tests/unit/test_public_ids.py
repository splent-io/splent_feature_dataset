"""The public id of a dataset: a ULID (CO-5)."""

from datetime import datetime, timezone

from flask import Flask

from splent_io.splent_feature_dataset.public_ids import (
    PUBLIC_ID,
    new_public_id,
    normalized,
)


def test_a_public_id_is_a_ulid_of_when_it_was_made():
    made = datetime(2024, 5, 1, 12, 0, 0)

    first = new_public_id(made, randomness=0)
    later = new_public_id(datetime(2024, 5, 1, 12, 0, 1), randomness=0)

    assert PUBLIC_ID.match(first) and len(first) == 26
    assert first.endswith("0" * 16)
    # It sorts by time, and naive time is UTC.
    assert first < later
    assert first == new_public_id(made.replace(tzinfo=timezone.utc), randomness=0)
    # Two made at once differ by their random part.
    assert new_public_id(made) != new_public_id(made)


def test_an_id_in_small_letters_is_the_same_id():
    public_id = new_public_id()

    assert normalized(public_id.lower()) == public_id
    assert normalized(f" {public_id} ") == public_id
    for text in ("", "x" * 26, public_id[:-1], "8" + public_id[1:], None, 7):
        assert normalized(text) is None


def test_an_address_another_feature_answers_too_is_handed_to_it():
    """local_publication registers /records/<pid> after dataset: what
    dataset does not know goes to its view (routes.next_view)."""
    from splent_io.splent_feature_dataset.routes import next_view

    app = Flask(__name__)
    app.add_url_rule("/records/<string:pid>", "dataset.record", lambda pid: "ours")
    app.add_url_rule(
        "/records/<string:pid>", "local_publication.record", lambda pid: "theirs"
    )
    app.add_url_rule("/other/<string:pid>", "other.record", lambda pid: "other")

    with app.test_request_context("/records/X"):
        from flask import request

        assert request.url_rule.endpoint == "dataset.record"
        assert next_view()(pid="X") == "theirs"
    with app.test_request_context("/other/X"):
        assert next_view() is None
