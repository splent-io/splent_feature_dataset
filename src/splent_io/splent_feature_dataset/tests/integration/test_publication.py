"""Publishing through a provider (F5-2, PB-1, PB-3, PB-4): the interface,
how a provider is chosen, the one orchestrator, what it undoes when it
fails, and the reconciliation.

The provider is the test's (providers.FakeProvider), registered as "fake".
"""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import pytz
from click.testing import CliRunner
from splent_framework.db import db

from splent_io.splent_feature_dataset.errors import (
    DatasetMetadataValidationError,
    DatasetStateError,
)
from splent_io.splent_feature_dataset.models import DataSet, DatasetStatus
from splent_io.splent_feature_dataset.publication import (
    EXTENSION,
    DepositionProvider,
    ProviderAuthError,
    ProviderRateLimited,
    ProviderUnavailable,
    ProviderValidationError,
    PublicationFailed,
    PublicationUnavailable,
    Record,
    choose_provider,
    provider_names,
    register_deposition_provider,
)
from splent_io.splent_feature_dataset.publishing import (
    PUBLISHED,
    PUBLISHING,
    PublicationThrottled,
    PublishDataset,
)
from splent_io.splent_feature_dataset.services import DataSetService
from splent_io.splent_feature_dataset.tests.providers import FakeProvider


@pytest.fixture
def draft(test_app, clean_database, make_user, make_dataset, store_file, provider):
    """A draft with a file, to publish through the fake."""
    with test_app.app_context():
        dataset = make_dataset(make_user(), doi=None, title="To publish")
        store_file(dataset)
        yield dataset


def _folder(dataset) -> str:
    """The folder of the archive the dataset's file goes in: its type's
    (hubfile's artifacts), uvl on a hub of UVL models."""
    from importlib import import_module

    artifacts = import_module("splent_io.splent_feature_hubfile.artifacts")
    return artifacts.archive_folder(artifacts.type_of(dataset.files()[0]))


def _fresh(dataset_id) -> DataSet:
    db.session.rollback()
    return db.session.get(DataSet, dataset_id)


# ── The interface (N6) ───────────────────────────────────────────────────────


class Unfinished(DepositionProvider):
    name = "unfinished"
    pid_scheme = "doi"


class Nameless(FakeProvider):
    name = "Not A Name"


class Twin(FakeProvider):
    """Another class that calls itself fake."""


@pytest.mark.parametrize(
    "candidate, message",
    [
        (object, "subclass"),
        (Unfinished, "does not implement"),
        (Nameless, "valid name"),
    ],
)
def test_a_class_that_is_no_provider_is_refused(test_app, provider, candidate, message):
    with pytest.raises(TypeError, match=message):
        register_deposition_provider(test_app, candidate)


def test_two_providers_never_share_a_name(test_app, provider):
    register_deposition_provider(test_app, FakeProvider)  # the same, again

    with pytest.raises(RuntimeError, match="Two publication providers"):
        register_deposition_provider(test_app, Twin)


def test_the_provider_is_the_one_asked_for_else_the_default_else_the_only_one(
    test_app, provider, monkeypatch
):
    class Other(FakeProvider):
        name = "other"

    with test_app.app_context():
        assert isinstance(choose_provider(), FakeProvider)
        register_deposition_provider(test_app, Other)
        assert provider_names()[-2:] == ["fake", "other"]
        assert isinstance(choose_provider("other"), Other)
        with pytest.raises(PublicationUnavailable, match="not installed"):
            choose_provider("absent")
        # Several, and the product says none: the request has to.
        monkeypatch.setitem(test_app.config, "DATASET_PUBLICATION_PROVIDER", "")
        monkeypatch.setitem(test_app.extensions, EXTENSION, {"fake": "FakeProvider"})
        assert isinstance(choose_provider(), FakeProvider)
        register_deposition_provider(test_app, Other)
        with pytest.raises(PublicationUnavailable, match="say which one"):
            choose_provider()


def test_without_a_provider_nothing_publishes(test_app, monkeypatch):
    with test_app.app_context():
        monkeypatch.setitem(test_app.extensions, EXTENSION, {})
        monkeypatch.setitem(test_app.config, "DATASET_PUBLICATION_PROVIDER", "")
        with pytest.raises(PublicationUnavailable, match="no publication provider"):
            choose_provider()


# ── A publication (PB-1) ─────────────────────────────────────────────────────


def test_a_draft_is_published_with_what_its_provider_minted(draft, provider):
    from splent_io.splent_feature_dataset.signals import dataset_published

    published = []

    def _heard(sender, dataset):
        published.append(dataset.id)

    with dataset_published.connected_to(_heard):
        pid = DataSetService().publish(draft)

    [record_id] = provider.records
    dataset = _fresh(draft.id)
    assert pid == provider.pid_of(record_id)
    assert dataset.status == DatasetStatus.PUBLISHED.value
    assert (dataset.pid, dataset.pid_scheme, dataset.provider) == (pid, "doi", "fake")
    assert dataset.publisher_record_id == record_id
    assert dataset.ds_meta_data.dataset_doi == pid
    assert dataset.ds_meta_data.deposition_id == int(record_id)
    assert (
        dataset.ds_meta_data.dataset_concept_doi == f"10.5072/fake.concept.{record_id}"
    )
    assert dataset.published_at is not None
    assert dataset.publication_error is None
    assert provider.names() == ["create", "upload", "publish"]
    # The record is a dataset, with the dataset's files, from the rows.
    deposit = provider.calls[0][1]
    assert (deposit.title, deposit.resource_type) == ("To publish", "dataset")
    # In the folder of its type (uvl/ on a hub of UVL models), and what the product
    # derives from it when it does.
    files = provider.records[record_id]["files"]
    assert [name for name in files if name.endswith("/m.uvl")] == [
        f"{_folder(draft)}/m.uvl"
    ]
    assert published.count(draft.id) == 1


def test_a_failure_before_the_publish_step_deletes_the_draft_it_opened(draft, provider):
    """PB-3: nothing was minted, so the provider is left with nothing."""
    provider.fail["upload"] = ProviderUnavailable("the upload broke")

    with pytest.raises(PublicationFailed) as failure:
        DataSetService().publish(draft)

    dataset = _fresh(draft.id)
    assert provider.names() == ["create", "upload", "delete_unpublished"]
    assert provider.records == {}
    assert dataset.status == DatasetStatus.FAILED.value
    assert dataset.publisher_record_id is None
    assert dataset.publication_error["code"] == "provider_unavailable"
    assert dataset.publication_error["minted"] is False
    assert failure.value.http_status == 503


@pytest.mark.parametrize(
    "error, status, code",
    [
        (ProviderValidationError("title: required"), 422, "provider_validation"),
        (ProviderAuthError("token revoked"), 502, "provider_auth"),
        (
            ProviderRateLimited("slow down", retry_after=30),
            503,
            "provider_rate_limited",
        ),
    ],
)
def test_each_refusal_keeps_its_status_and_message(
    draft, provider, error, status, code
):
    """PB-4: what the provider raises says what a route answers."""
    provider.fail["create"] = error

    with pytest.raises(PublicationFailed) as failure:
        DataSetService().publish(draft)

    assert (failure.value.http_status, failure.value.code) == (status, code)
    assert failure.value.user_message == error.user_message
    assert failure.value.retry_after == error.retry_after
    assert _fresh(draft.id).publication_error["minted"] is False


def test_a_publish_step_that_does_not_answer_leaves_the_record_named(draft, provider):
    """It may have minted: the record stays the dataset's, nothing is deleted,
    and nobody may read it as "nothing happened"."""
    provider.fail["publish"] = ProviderUnavailable("connection reset")

    with pytest.raises(PublicationFailed) as failure:
        DataSetService().publish(draft)

    [record_id] = provider.records
    dataset = _fresh(draft.id)
    assert "delete_unpublished" not in provider.names()
    assert dataset.status == DatasetStatus.FAILED.value
    assert dataset.publisher_record_id == record_id
    assert dataset.publication_error["minted"] is None
    assert failure.value.http_status == 503


def test_a_retry_finds_the_record_minted_meanwhile_and_mints_no_other(draft, provider):
    provider.fail["publish"] = ProviderUnavailable("connection reset")
    with pytest.raises(PublicationFailed):
        DataSetService().publish(draft)
    [record_id] = provider.records
    # The publish went through after all.
    provider.records[record_id]["published"] = True

    pid = DataSetService().publish(_fresh(draft.id))

    assert pid == provider.pid_of(record_id)
    assert provider.names().count("create") == 1
    assert _fresh(draft.id).status == DatasetStatus.PUBLISHED.value


def test_a_retry_lets_go_of_a_draft_that_never_went_public(draft, provider):
    provider.fail["publish"] = ProviderUnavailable("connection reset")
    with pytest.raises(PublicationFailed):
        DataSetService().publish(draft)
    [first] = provider.records

    DataSetService().publish(_fresh(draft.id))

    assert first not in provider.records
    [second] = provider.records
    assert provider.names()[-5:] == [
        "fetch_record",
        "delete_unpublished",
        "create",
        "upload",
        "publish",
    ]
    assert _fresh(draft.id).publisher_record_id == second


def test_a_dataset_with_no_files_is_not_sent(
    test_app, clean_database, make_user, make_dataset, provider
):
    """Refused before anything is asked of anyone (DL-4): it stays a draft."""
    with test_app.app_context():
        empty = make_dataset(make_user(), doi=None)
        with pytest.raises(DatasetMetadataValidationError, match="no files"):
            DataSetService().publish(empty)
        assert empty.status == DatasetStatus.DRAFT.value

    assert provider.calls == []


def test_a_dataset_that_names_nobody_is_not_sent(draft, provider):
    """It went out as "Anonymous" when nobody chose that (A11-08)."""
    draft.ds_meta_data.authors.clear()
    db.session.commit()

    with pytest.raises(DatasetMetadataValidationError, match="Add an author"):
        PublishDataset().request(draft)

    assert provider.calls == []
    assert _fresh(draft.id).status == DatasetStatus.DRAFT.value


def test_two_requests_cannot_both_claim_a_draft(draft, provider):
    """PB-1: the claim is one UPDATE that a second one cannot also win."""
    stale = SimpleNamespace(id=draft.id, get_status=lambda: DatasetStatus.DRAFT)
    from splent_io.splent_feature_dataset.lifecycle import DatasetLifecycle

    DatasetLifecycle().claim_publication(draft, db.session, "fake")
    with patch.object(db.session, "refresh"):
        with pytest.raises(DatasetStateError, match="claimed it first"):
            DatasetLifecycle().claim_publication(stale, db.session, "fake")

    assert _fresh(draft.id).status == DatasetStatus.PUBLISHING.value


def test_a_dataset_under_way_is_not_claimed_again(draft, provider):
    from splent_io.splent_feature_dataset.lifecycle import DatasetLifecycle

    DatasetLifecycle().claim_publication(draft, db.session, "fake")

    outcome = PublishDataset().request(_fresh(draft.id))

    assert outcome.state == PUBLISHING
    assert provider.calls == []


def test_a_provider_that_is_not_set_up_changes_nothing(draft, provider):
    provider.configured = False

    with pytest.raises(ProviderAuthError) as refused:
        PublishDataset().request(draft)

    assert "not set up" in refused.value.user_message
    assert _fresh(draft.id).status == DatasetStatus.DRAFT.value
    assert provider.calls == []


def test_too_many_publications_of_one_account_wait(
    draft, provider, test_app, monkeypatch, make_dataset
):
    from splent_io.splent_feature_dataset.lifecycle import DatasetLifecycle

    monkeypatch.setitem(test_app.config, "DATASET_PUBLISH_MAX_IN_FLIGHT", 1)
    other = make_dataset(draft.user, doi=None, title="Under way")
    DatasetLifecycle().claim_publication(other, db.session, "fake")

    with pytest.raises(PublicationThrottled):
        PublishDataset().request(_fresh(draft.id))

    assert _fresh(draft.id).status == DatasetStatus.DRAFT.value


class _NotRun:
    id = "not-run"
    ended = False


def test_the_wait_is_bounded(draft, provider, monkeypatch):
    """D5 (a): the request waits at most DATASET_PUBLISH_WAIT for a run that
    has not ended, and answers that it is under way."""
    import time

    monkeypatch.setattr(
        "splent_io.splent_feature_dataset.publishing.enqueue",
        lambda *args, **kwargs: _NotRun(),
    )
    monkeypatch.setattr(
        "splent_io.splent_feature_dataset.publishing.get_run",
        lambda run_id: _NotRun(),
    )
    started = time.monotonic()

    outcome = PublishDataset().request(draft, wait=0.5)

    assert outcome.state == PUBLISHING
    assert 0.5 <= time.monotonic() - started < 5
    assert PublishDataset().request(_fresh(draft.id), asynchronous=True).state == (
        PUBLISHING
    )


def test_a_publication_that_cannot_be_queued_is_not_left_publishing(
    draft, provider, monkeypatch
):
    def _refuse(*args, **kwargs):
        raise RuntimeError("no Redis")

    monkeypatch.setattr("splent_io.splent_feature_dataset.publishing.enqueue", _refuse)

    with pytest.raises(ProviderUnavailable):
        PublishDataset().request(draft)

    assert _fresh(draft.id).status == DatasetStatus.FAILED.value


# ── The files (PB-7) ─────────────────────────────────────────────────────────


def test_the_deposit_holds_the_files_the_rows_name(draft, provider, store):
    # A file a crash left in the dataset's folder is no file of it.
    folder = store / "datasets" / str(draft.id) / "src"
    (folder / "999").write_text("left behind")

    package = PublishDataset().package(draft)
    try:
        import zipfile

        with zipfile.ZipFile(package.path) as archive:
            names = archive.namelist()
        # The file, and what the product derives from it when it does.
        assert [name for name in names if name.endswith("/m.uvl")] == [
            f"{_folder(draft)}/m.uvl"
        ]
        assert not any("999" in name for name in names)
        assert package.name == f"dataset_{draft.id}.zip"
        assert len(package.sha256) == 64
    finally:
        import shutil
        import os

        shutil.rmtree(os.path.dirname(package.path), ignore_errors=True)


def test_the_same_files_make_the_same_deposit(draft, provider, test_app, monkeypatch):
    import os
    import shutil

    from splent_framework.services.service_locator import service_proxy

    if not hasattr(service_proxy("StorageService"), "manifest"):
        pytest.skip("this hubfile has no manifest (0.7.0 and later)")
    # The files alone, whatever the product deposits (a product may add
    # what uvl derives from them).
    monkeypatch.setitem(test_app.config, "DATASET_DEPOSIT_CONTENT", "sources")
    first, second = PublishDataset().package(draft), PublishDataset().package(draft)
    try:
        assert first.sha256 == second.sha256
        assert [entry.path for entry in first.entries] == [f"{_folder(draft)}/m.uvl"]
    finally:
        for package in (first, second):
            shutil.rmtree(os.path.dirname(package.path), ignore_errors=True)


# ── Reconciliation (PB-3) ────────────────────────────────────────────────────


def _left(dataset_id, status, record_id=None, minutes=60):
    db.session.execute(
        DataSet.__table__.update()
        .where(DataSet.id == dataset_id)
        .values(
            status=status,
            provider="fake",
            publisher_record_id=record_id,
            updated_at=datetime.now(pytz.utc).replace(tzinfo=None)
            - timedelta(minutes=minutes),
        )
    )
    db.session.commit()


def test_the_reconciliation_completes_a_record_minted_without_the_hub_learning_it(
    draft, provider
):
    provider.records["500"] = {"published": True, "version_of": None}
    _left(draft.id, DatasetStatus.FAILED.value, "500")

    report = PublishDataset().reconcile()

    dataset = _fresh(draft.id)
    assert [entry["dataset_id"] for entry in report["completed"]] == [draft.id]
    assert dataset.status == DatasetStatus.PUBLISHED.value
    assert dataset.ds_meta_data.dataset_doi == provider.pid_of("500")
    assert dataset.ds_meta_data.dataset_concept_doi == "10.5072/fake.concept.500"


def test_the_reconciliation_lets_go_of_a_stalled_draft(draft, provider):
    provider.records["501"] = {"published": False, "version_of": None}
    _left(draft.id, DatasetStatus.PUBLISHING.value, "501")

    report = PublishDataset().reconcile()

    dataset = _fresh(draft.id)
    assert [entry["dataset_id"] for entry in report["released"]] == [draft.id]
    assert "501" not in provider.records
    assert dataset.status == DatasetStatus.FAILED.value
    assert dataset.publisher_record_id is None


def test_the_reconciliation_leaves_alone_what_is_under_way(draft, provider):
    _left(draft.id, DatasetStatus.PUBLISHING.value, "502", minutes=1)

    report = PublishDataset().reconcile()

    assert report == {key: [] for key in report}
    assert provider.calls == []


def test_the_reconciliation_sends_the_metadata_that_waited_and_the_concept(
    test_app, clean_database, make_user, make_dataset, provider
):
    from splent_io.splent_feature_dataset.lifecycle import DatasetLifecycle

    with test_app.app_context():
        user = make_user()
        waiting = make_dataset(user, doi="10.5072/fake.42", provider="fake")
        DatasetLifecycle().metadata_out_of_sync(waiting)
        waiting.ds_meta_data.dataset_concept_doi = "10.5072/fake.concept.0"
        db.session.commit()
        provider.records["43"] = {"published": True, "version_of": None}
        without_concept = make_dataset(
            user, doi="10.5072/fake.43", provider="fake", deposition_id=43
        )

        report = PublishDataset().reconcile()

        assert [entry["dataset_id"] for entry in report["synced"]] == [waiting.id]
        assert [entry["dataset_id"] for entry in report["concept"]] == [
            without_concept.id
        ]
        assert _fresh(waiting.id).status == DatasetStatus.PUBLISHED.value
        assert (
            _fresh(without_concept.id).ds_meta_data.dataset_concept_doi
            == "10.5072/fake.concept.43"
        )


def test_the_reconciliation_lists_what_it_cannot_settle_and_a_dry_run_changes_nothing(
    draft, provider, test_app
):
    from splent_io.splent_feature_dataset.commands import publication_reconcile

    provider.records["503"] = {"published": True, "version_of": None}
    _left(draft.id, DatasetStatus.FAILED.value, "503")

    dry = PublishDataset().reconcile(dry_run=True)
    assert [entry["dataset_id"] for entry in dry["completed"]] == [draft.id]
    assert _fresh(draft.id).status == DatasetStatus.FAILED.value

    provider.fail["fetch_record"] = ProviderUnavailable("down")
    provider.sticky.add("fetch_record")
    result = CliRunner().invoke(publication_reconcile, [], obj=None)

    assert result.exit_code == 1
    assert f"stuck: dataset {draft.id}" in result.output
    assert _fresh(draft.id).status == DatasetStatus.FAILED.value


def test_a_record_the_provider_no_longer_answers_for_is_let_go_of_on_request(
    draft, provider, test_app
):
    """A draft of an account whose token the site does not hold any more:
    reconcile lists it as stuck on every run, until an operator lets the
    dataset go of it, and then it has nothing left to settle."""
    from splent_io.splent_feature_dataset.commands import publication_forget

    _left(draft.id, DatasetStatus.FAILED.value, "505")
    provider.fail["fetch_record"] = ProviderAuthError("Permission denied")
    provider.sticky.add("fetch_record")
    assert PublishDataset().reconcile()["stuck"]

    result = CliRunner().invoke(publication_forget, [str(draft.id), "--yes"])

    assert result.exit_code == 0, result.output
    assert "let go of record 505 (Permission denied)" in result.output
    dataset = _fresh(draft.id)
    assert dataset.status == DatasetStatus.FAILED.value
    assert dataset.publisher_record_id is None
    assert dataset.ds_meta_data.deposition_id is None
    assert PublishDataset().reconcile()["stuck"] == []


def test_a_record_the_provider_answers_for_is_not_let_go_of(draft, provider):
    from splent_io.splent_feature_dataset.commands import publication_forget

    provider.records["506"] = {"published": True, "version_of": None}
    _left(draft.id, DatasetStatus.FAILED.value, "506")

    result = CliRunner().invoke(publication_forget, [str(draft.id), "--yes"])

    assert result.exit_code == 1
    assert "publication-reconcile settles it" in result.output
    assert _fresh(draft.id).publisher_record_id == "506"


def test_a_provider_that_cannot_be_reached_now_may_answer_later(draft, provider):
    _left(draft.id, DatasetStatus.FAILED.value, "507")
    provider.fail["fetch_record"] = ProviderUnavailable("down")

    with pytest.raises(DatasetStateError, match="try again later"):
        PublishDataset().forget(_fresh(draft.id))

    assert _fresh(draft.id).publisher_record_id == "507"


def test_only_a_failed_dataset_with_a_record_is_let_go_of_it(draft, provider):
    with pytest.raises(DatasetStateError, match="without a record"):
        PublishDataset().forget(_fresh(draft.id))

    _left(draft.id, DatasetStatus.PUBLISHING.value, "508", minutes=1)
    with pytest.raises(DatasetStateError, match="is publishing"):
        PublishDataset().forget(_fresh(draft.id))
    assert provider.names() == []


def test_a_record_the_provider_answers_for_is_settled_on_request(draft, provider):
    """A dataset left publishing (its run stopped): a request asks its
    provider, and keeps the identifier when it was minted."""
    provider.records["504"] = {"published": True, "version_of": None}
    _left(draft.id, DatasetStatus.PUBLISHING.value, "504", minutes=1)

    outcome = PublishDataset().request(_fresh(draft.id))

    assert outcome.state == PUBLISHED
    assert outcome.dataset.ds_meta_data.dataset_doi == provider.pid_of("504")


def test_a_record_is_published_once_however_many_learn_it(draft, provider):
    from splent_io.splent_feature_dataset.signals import dataset_published

    seen = []

    def _heard(sender, dataset):
        seen.append(dataset.id)

    _left(draft.id, DatasetStatus.PUBLISHING.value, "505", minutes=1)
    record = Record("505", True, provider.pid_of("505"), "doi")

    with dataset_published.connected_to(_heard):
        PublishDataset().ended(_fresh(draft.id), provider(), record)
        PublishDataset().ended(_fresh(draft.id), provider(), record)

    assert seen.count(draft.id) == 1
