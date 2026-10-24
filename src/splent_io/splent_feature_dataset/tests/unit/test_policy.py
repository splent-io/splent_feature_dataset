"""The publication policy's pieces (PB-8, policy.py): what starts, who may
review, and the moves of review in the lifecycle."""

from types import SimpleNamespace

import pytest

from splent_io.splent_feature_dataset import policy
from splent_io.splent_feature_dataset.errors import DatasetStateError
from splent_io.splent_feature_dataset.lifecycle import DatasetLifecycle
from splent_io.splent_feature_dataset.models import DataSet, DatasetStatus
from splent_io.splent_feature_dataset.policy import (
    PublicationReviewer,
    PublishPolicy,
    check_at_boot,
    register_publication_reviewer,
)

S = DatasetStatus


def _app(value):
    return SimpleNamespace(config={"DATASET_PUBLISH_POLICY": value}, extensions={})


# ── The start ────────────────────────────────────────────────────────────────


def test_a_curated_hub_without_a_reviewer_does_not_start(monkeypatch):
    monkeypatch.setattr(
        policy,
        "get_features_from_pyproject",
        lambda: ["splent-io/splent_feature_dataset@v0.8.0"],
    )

    with pytest.raises(RuntimeError) as refused:
        check_at_boot(_app("curated"))

    message = str(refused.value)
    assert "needs a reviewer" in message
    assert "splent_feature_curation" in message


@pytest.mark.parametrize(
    "entry",
    ["splent-io/splent_feature_curation@v0.1.0", "splent-io/splent_feature_curation"],
)
def test_a_curated_hub_with_curation_starts(monkeypatch, entry):
    monkeypatch.setattr(policy, "get_features_from_pyproject", lambda: [entry])

    check_at_boot(_app("curated"))


@pytest.mark.parametrize("value", ["open", "verified", None])
def test_the_other_policies_need_no_reviewer(monkeypatch, value):
    monkeypatch.setattr(policy, "get_features_from_pyproject", lambda: [])

    check_at_boot(_app(value))


def test_a_policy_it_does_not_know_stops_the_start():
    with pytest.raises(ValueError):
        policy.publish_policy(_app("trusted"))


def test_the_policies_are_the_three_of_d4():
    assert [p.value for p in PublishPolicy] == ["open", "verified", "curated"]


# ── The reviewer ─────────────────────────────────────────────────────────────


class Reviewer(PublicationReviewer):
    name = "test"

    def is_trusted(self, user):
        return True

    def may_review(self, user):
        return False


class Other(Reviewer):
    pass


class HalfDone(PublicationReviewer):
    def is_trusted(self, user):
        return True


@pytest.fixture
def app():
    """An app of its own, so nothing registered here reaches the others."""
    from flask import Flask

    return Flask(__name__)


def test_a_reviewer_registers_once(app):
    register_publication_reviewer(app, Reviewer)
    register_publication_reviewer(app, Reviewer)

    assert app.extensions[policy.EXTENSION] == "Reviewer"


def test_a_hub_has_one_reviewer(app):
    register_publication_reviewer(app, Reviewer)

    with pytest.raises(RuntimeError, match="Two publication reviewers"):
        register_publication_reviewer(app, Other)


@pytest.mark.parametrize("cls", [object, HalfDone])
def test_a_reviewer_implements_the_interface(app, cls):
    with pytest.raises(TypeError):
        register_publication_reviewer(app, cls)


def test_nobody_reviews_outside_an_app():
    assert policy.publication_reviewer() is None
    assert policy.may_review(SimpleNamespace(id=1)) is False


@pytest.mark.parametrize(
    "verified_at, confirmed", [(None, False), ("2026-10-24", True)]
)
def test_a_confirmed_address_is_one_with_its_proof(verified_at, confirmed):
    assert policy.address_confirmed(SimpleNamespace(email_verified_at=verified_at)) is (
        confirmed
    )


# ── The moves of review ──────────────────────────────────────────────────────


def _dataset(status):
    return DataSet(status=status.value)


@pytest.mark.parametrize("start", [S.DRAFT, S.FAILED])
def test_a_draft_or_a_failed_publication_is_sent_to_review(start):
    dataset = _dataset(start)
    dataset.publication_error = {"code": "provider_unavailable"}

    DatasetLifecycle().submit(dataset)

    assert dataset.status == "submitted"
    assert dataset.publication_error is None


@pytest.mark.parametrize(
    "start", [S.SUBMITTED, S.APPROVED, S.PUBLISHING, S.PUBLISHED, S.WITHDRAWN]
)
def test_nothing_else_is_sent_to_review(start):
    with pytest.raises(DatasetStateError):
        DatasetLifecycle().submit(_dataset(start))


def test_only_what_is_submitted_is_approved():
    dataset = _dataset(S.SUBMITTED)
    DatasetLifecycle().approve(dataset)
    assert dataset.status == "approved"

    for start in (S.DRAFT, S.FAILED, S.APPROVED, S.PUBLISHED):
        with pytest.raises(DatasetStateError):
            DatasetLifecycle().approve(_dataset(start))


@pytest.mark.parametrize("start", [S.SUBMITTED, S.APPROVED])
def test_what_is_under_review_goes_back_to_a_draft(start):
    dataset = _dataset(start)

    DatasetLifecycle().back_to_draft(dataset)

    assert dataset.status == "draft"


@pytest.mark.parametrize("start", [S.DRAFT, S.PUBLISHING, S.PUBLISHED])
def test_nothing_else_goes_back_to_a_draft(start):
    with pytest.raises(DatasetStateError):
        DatasetLifecycle().back_to_draft(_dataset(start))


def test_an_approved_dataset_publishes_and_a_submitted_one_waits():
    assert DatasetLifecycle.can_transition(S.APPROVED, S.PUBLISHING)
    assert not DatasetLifecycle.can_transition(S.SUBMITTED, S.PUBLISHING)
