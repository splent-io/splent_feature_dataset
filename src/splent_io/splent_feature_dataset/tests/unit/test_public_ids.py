"""The public id of a dataset: a ULID (CO-5)."""

from datetime import datetime, timezone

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
