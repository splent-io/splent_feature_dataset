from unittest.mock import MagicMock, patch

import pytest
from werkzeug.datastructures import MultiDict

from splent_io.splent_feature_dataset.tests.integration.uvlhub._compat import create_app
from splent_io.splent_feature_dataset.models import DatasetStatus, DatasetVisibility
from splent_io.splent_feature_dataset.services import (
    DatasetMetadataUpdateError,
    DatasetMetadataValidationError,
    DatasetOwnershipError,
    DataSetService,
)

from splent_io.splent_feature_dataset.publication import (
    ProviderUnavailable,
    PublicationFailed,
)
from splent_io.splent_feature_dataset.tests.integration.uvlhub._compat import upper

pytestmark = pytest.mark.service


def _mock_dataset_for_edit():
    dataset = MagicMock()
    # A draft that names its authors, as the lifecycle reads it (DL-1).
    dataset.status = DatasetStatus.DRAFT.value
    dataset.visibility = DatasetVisibility.PUBLIC.value
    dataset.get_status.return_value = DatasetStatus.DRAFT
    dataset.get_visibility.return_value = DatasetVisibility.PUBLIC
    dataset.ds_meta_data = MagicMock()
    dataset.ds_meta_data.id = 1
    dataset.ds_meta_data.authors = []
    dataset.ds_meta_data.dataset_doi = None
    dataset.ds_meta_data.deposition_id = None
    dataset.ds_meta_data.publication_type = None
    dataset.ds_meta_data.dataset_anonymous = False
    dataset.ds_meta_data.metadata_synced = True
    dataset.ds_meta_data.tags = ""
    # Published once it has its identifier: here, its DOI. The provider
    # that holds its record is the test's (providers.py), when it has one.
    dataset.pid = None
    dataset.is_synchronized.side_effect = lambda: bool(dataset.ds_meta_data.dataset_doi)
    dataset.provider = None
    dataset.publisher_record_id = None
    return dataset


def _published_at_the_fake(dataset, record_id="99"):
    dataset.ds_meta_data.dataset_doi = "10.1234/demo"
    dataset.ds_meta_data.deposition_id = int(record_id)
    dataset.provider = "fake"
    dataset.publisher_record_id = record_id
    return dataset


def test_get_uvlhub_doi_builds_the_external_url():
    app = create_app("testing")
    dataset = MagicMock()
    dataset.ds_meta_data.dataset_doi = "10.1234/test_doi"

    with app.app_context():
        # One app serves the whole session here: put SERVER_NAME back, or
        # every later request would be routed for that host only.
        previous = app.config.get("SERVER_NAME")
        app.config["SERVER_NAME"] = "uvlhub.io"
        try:
            result = DataSetService().get_uvlhub_doi(dataset)
        finally:
            app.config["SERVER_NAME"] = previous

    assert result == "http://uvlhub.io/doi/10.1234/test_doi"


def test_update_metadata_from_request_success():
    service = DataSetService()
    service.repository.session = MagicMock()
    service.author_repository.create = MagicMock(side_effect=lambda **kwargs: kwargs)
    service._validate_orcid = MagicMock(side_effect=["0000-0002-1825-0097", ""])
    dataset = _mock_dataset_for_edit()

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("publication_doi", "10.9999/new-doi"),
            ("publication_type", "datamanagementplan"),
            ("dataset_type", "zenodo_anonymous"),
            ("tags[]", "tag1"),
            ("tags[]", "tag2"),
            ("authors[0][name]", "Author One"),
            ("authors[0][affiliation]", "Uni A"),
            ("authors[0][orcid]", "0000-0002-1825-0097"),
            ("authors[1][name]", "Author Two"),
            ("authors[1][affiliation]", "Uni B"),
            ("authors[1][orcid]", ""),
        ]
    )

    with (
        patch.object(service, "zip_dataset", return_value="C:\\tmp\\dataset_1.zip"),
        patch(
            "splent_io.splent_feature_dataset.services.os.path.exists",
            return_value=True,
        ),
        patch("splent_io.splent_feature_dataset.services.shutil.rmtree"),
    ):
        result = service.update_metadata_from_request(dataset, form_data)

    assert dataset.ds_meta_data.title == "Updated dataset"
    assert dataset.ds_meta_data.tags == "tag1,tag2"
    assert dataset.ds_meta_data.dataset_anonymous is True
    assert dataset.visibility == "anonymous"
    assert dataset.ds_meta_data.publication_type.value == "datamanagementplan"
    # An anonymous draft keeps its authors in its private authorship (DS-3).
    assert dataset.ds_meta_data.authors == []
    assert [a["name"] for a in dataset.ds_meta_data.private_authors] == [
        "Author One",
        "Author Two",
    ]
    # An edit never publishes, whatever the type asks (DS-4): the draft
    # becomes anonymous, and publishing is a step of its own.
    assert dataset.ds_meta_data.deposition_id is None
    assert dataset.ds_meta_data.dataset_doi is None
    assert result == {"metadata_synced": True, "sync_deferred": False}
    service.repository.session.commit.assert_called_once()


def test_update_metadata_from_request_duplicate_orcid_raises_validation_error():
    service = DataSetService()
    service.repository.session = MagicMock()
    service.author_repository.create = MagicMock(side_effect=lambda **kwargs: kwargs)
    service._validate_orcid = MagicMock(return_value="0000-0002-1825-0097")
    dataset = _mock_dataset_for_edit()

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("authors[0][name]", "Author One"),
            ("authors[0][orcid]", "0000-0002-1825-0097"),
            ("authors[1][name]", "Author Two"),
            ("authors[1][orcid]", "0000-0002-1825-0097"),
        ]
    )

    with pytest.raises(
        DatasetMetadataValidationError, match="Duplicate author detected: ORCID"
    ):
        service.update_metadata_from_request(dataset, form_data)

    service.repository.session.rollback.assert_called_once()


def test_update_metadata_from_request_wraps_unexpected_errors():
    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _mock_dataset_for_edit()
    form_data = MultiDict(
        [("title", "Updated dataset"), ("description", "Updated description")]
    )

    with patch.object(
        service, "_replace_authors_from_form", side_effect=RuntimeError("boom")
    ):
        with pytest.raises(DatasetMetadataUpdateError, match="boom"):
            service.update_metadata_from_request(dataset, form_data)

    service.repository.session.rollback.assert_called_once()


def test_update_metadata_from_request_duplicate_name_affiliation_without_orcid():
    service = DataSetService()
    service.repository.session = MagicMock()
    service.author_repository.create = MagicMock(side_effect=lambda **kwargs: kwargs)
    service._validate_orcid = MagicMock(return_value="")
    dataset = _mock_dataset_for_edit()

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("authors[0][name]", "Same Author"),
            ("authors[0][affiliation]", "Same Uni"),
            ("authors[0][orcid]", ""),
            ("authors[1][name]", "Same Author"),
            ("authors[1][affiliation]", "Same Uni"),
            ("authors[1][orcid]", ""),
        ]
    )

    with pytest.raises(
        DatasetMetadataValidationError,
        match="Duplicate author detected: same name and affiliation",
    ):
        service.update_metadata_from_request(dataset, form_data)

    service.repository.session.rollback.assert_called_once()


def test_update_metadata_from_request_invalid_publication_type_falls_back_to_other():
    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _mock_dataset_for_edit()

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("publication_type", "not_a_valid_type"),
        ]
    )

    service.update_metadata_from_request(dataset, form_data)

    assert dataset.ds_meta_data.publication_type.name == "OTHER"
    service.repository.session.commit.assert_called_once()


def test_update_metadata_from_request_parses_tags_from_csv_when_tags_array_missing():
    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _mock_dataset_for_edit()

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("tags", "tag1, tag2 ,tag3"),
        ]
    )

    service.update_metadata_from_request(dataset, form_data)

    assert dataset.ds_meta_data.tags == "tag1,tag2,tag3"
    service.repository.session.commit.assert_called_once()


def test_update_metadata_from_request_empty_orcid_is_allowed():
    service = DataSetService()
    service.repository.session = MagicMock()
    service.author_repository.create = MagicMock(side_effect=lambda **kwargs: kwargs)
    service._validate_orcid = MagicMock(return_value="")
    dataset = _mock_dataset_for_edit()

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("authors[0][name]", "Author One"),
            ("authors[0][affiliation]", "Uni A"),
            ("authors[0][orcid]", ""),
        ]
    )

    service.update_metadata_from_request(dataset, form_data)

    assert len(dataset.ds_meta_data.authors) == 1
    assert dataset.ds_meta_data.authors[0]["orcid"] == ""
    service.repository.session.commit.assert_called_once()


def test_update_metadata_from_request_draft_sets_dataset_anonymous_false():
    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _mock_dataset_for_edit()

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("dataset_type", "draft"),
        ]
    )

    service.update_metadata_from_request(dataset, form_data)

    assert dataset.ds_meta_data.dataset_anonymous is False
    service.repository.session.commit.assert_called_once()


def test_update_metadata_from_request_synced_dataset_updates_its_record(provider):
    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _published_at_the_fake(_mock_dataset_for_edit())

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("dataset_type", "zenodo"),
        ]
    )

    with create_app("testing").app_context():
        result = service.update_metadata_from_request(dataset, form_data)

    [(name, record_id, deposit)] = provider.calls
    assert (name, record_id, deposit.title) == (
        "update_metadata",
        "99",
        "Updated dataset",
    )
    assert result == {"metadata_synced": True, "sync_deferred": False}
    service.repository.session.commit.assert_called_once()


def test_update_metadata_from_request_synced_dataset_saves_locally_when_its_provider_is_unavailable(
    provider,
):
    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _published_at_the_fake(_mock_dataset_for_edit())
    dataset.id = 42
    provider.fail["update_metadata"] = ProviderUnavailable("down")

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("dataset_type", "zenodo"),
        ]
    )

    with create_app("testing").app_context():
        result = service.update_metadata_from_request(dataset, form_data)

    assert dataset.ds_meta_data.metadata_synced is False
    assert result == {"metadata_synced": False, "sync_deferred": True}
    service.repository.session.commit.assert_called_once()


def test_update_metadata_from_request_synced_dataset_without_its_record_raises():
    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _mock_dataset_for_edit()
    dataset.ds_meta_data.dataset_doi = "10.1234/demo"
    dataset.ds_meta_data.deposition_id = None

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("dataset_type", "zenodo"),
        ]
    )

    with (
        create_app("testing").app_context(),
        pytest.raises(DatasetMetadataUpdateError, match="holds its record"),
    ):
        service.update_metadata_from_request(dataset, form_data)

    service.repository.session.rollback.assert_called_once()


def test_update_metadata_from_request_refuses_to_turn_a_published_dataset_into_a_draft(
    provider,
):
    # It used to clear the DOI and the deposition of a record that stays at
    # its provider for good (DS-4).
    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _published_at_the_fake(_mock_dataset_for_edit())

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("dataset_type", "draft"),
        ]
    )

    with pytest.raises(DatasetMetadataValidationError, match="cannot go back to draft"):
        service.update_metadata_from_request(dataset, form_data)

    assert dataset.ds_meta_data.dataset_doi == "10.1234/demo"
    assert dataset.ds_meta_data.deposition_id == 99
    assert provider.calls == []
    service.repository.session.commit.assert_not_called()
    service.repository.session.rollback.assert_called_once()


def test_update_metadata_from_request_never_publishes_a_draft(provider):
    # Publishing mints a DOI nobody can take back, so an edit that asks for
    # zenodo leaves the draft a draft (DS-4): publishing is a step of its own.
    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _mock_dataset_for_edit()

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("dataset_type", "zenodo"),
        ]
    )
    service.update_metadata_from_request(dataset, form_data)

    assert provider.calls == []
    assert dataset.ds_meta_data.dataset_doi is None
    service.repository.session.commit.assert_called_once()


def test_update_metadata_from_request_of_a_draft_does_not_need_a_provider():
    # The provider down, or not installed: a draft is edited all the same.
    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _mock_dataset_for_edit()

    form_data = MultiDict(
        [
            ("title", "Updated dataset"),
            ("description", "Updated description"),
            ("dataset_type", "zenodo"),
        ]
    )

    result = service.update_metadata_from_request(dataset, form_data)

    assert result == {"metadata_synced": True, "sync_deferred": False}
    service.repository.session.commit.assert_called_once()


def test_update_metadata_from_request_without_type_preserves_synced_state(provider):
    # A POST that omits dataset_type must default to the dataset's current state,
    # not "draft": editing a synced dataset re-syncs its record and keeps the DOI.
    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _published_at_the_fake(_mock_dataset_for_edit())

    form_data = MultiDict(
        [("title", "Updated dataset"), ("description", "Updated description")]
    )

    with create_app("testing").app_context():
        result = service.update_metadata_from_request(dataset, form_data)

    assert provider.names() == ["update_metadata"]
    assert dataset.ds_meta_data.dataset_doi == "10.1234/demo"
    assert result == {"metadata_synced": True, "sync_deferred": False}


def test_update_metadata_from_request_without_type_keeps_anonymous_synced_state(
    provider,
):
    # Same guard for anonymous datasets: omitting dataset_type keeps them synced.
    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _published_at_the_fake(_mock_dataset_for_edit(), record_id="7")
    dataset.ds_meta_data.dataset_doi = "10.1234/anon"
    dataset.ds_meta_data.dataset_anonymous = True

    form_data = MultiDict([("title", "Anon")])

    with create_app("testing").app_context():
        result = service.update_metadata_from_request(dataset, form_data)

    [(name, record_id, deposit)] = provider.calls
    assert (name, record_id, deposit.title) == ("update_metadata", "7", "Anon")
    assert deposit.anonymous is True
    assert dataset.ds_meta_data.dataset_doi == "10.1234/anon"
    assert result == {"metadata_synced": True, "sync_deferred": False}


def test_replace_hubfile_rejects_published_dataset():
    service = DataSetService()
    dataset = _mock_dataset_for_edit()
    dataset.ds_meta_data.dataset_doi = "10.1234/published"

    with pytest.raises(DatasetMetadataUpdateError, match="versioned"):
        service.replace_hubfile(dataset, 1, MagicMock(filename="a.uvl"))


def test_replace_hubfile_rejects_file_not_in_dataset():
    service = DataSetService()
    dataset = _mock_dataset_for_edit()
    dataset.ds_meta_data.dataset_doi = None
    dataset.feature_models = []

    with pytest.raises(DatasetMetadataValidationError, match="does not belong"):
        service.replace_hubfile(dataset, 999, MagicMock(filename="a.uvl"))


def test_replace_hubfile_requires_a_file():
    """Which file it may be is its type's to say (hubfile's replace_content
    checks the new content as the file's type asks)."""
    service = DataSetService()
    dataset = _mock_dataset_for_edit()
    dataset.ds_meta_data.dataset_doi = None
    hubfile = MagicMock(id=5)
    dataset.files.return_value = [hubfile]  # hubfiles hang off the dataset here

    with pytest.raises(DatasetMetadataValidationError, match="A file is required"):
        service.replace_hubfile(dataset, 5, MagicMock(filename=""))


def test_replace_hubfile_hands_the_new_content_to_hubfile_and_resignals(tmp_path):
    from contextlib import contextmanager

    service = DataSetService()
    service.repository.session = MagicMock()
    dataset = _mock_dataset_for_edit()
    dataset.ds_meta_data.dataset_doi = None
    hubfile = MagicMock(id=5)
    dataset.files.return_value = [hubfile]  # hubfiles hang off the dataset here
    file_storage = MagicMock(filename="new_model.uvl")

    # The hubfile feature is reached through the service locator: its storage
    # lends a temporary folder, and its service checks the new content as the
    # file's type asks, stores it under a key of its own and re-announces the
    # file (hubfile-created) for the fact label and flamapy transforms.
    @contextmanager
    def temporary_dir():
        yield str(tmp_path)

    hubfile_service = MagicMock()
    storage = MagicMock(temporary_dir=temporary_dir)
    located = {"HubfileService": hubfile_service, "StorageService": storage}
    with patch(
        "splent_io.splent_feature_dataset.services._required",
        side_effect=located.__getitem__,
    ):
        result = service.replace_hubfile(dataset, 5, file_storage)

    path = str(tmp_path / "replacement")
    file_storage.save.assert_called_once_with(path)
    hubfile_service.replace_content.assert_called_once_with(hubfile, path)
    service.repository.session.commit.assert_called_once()
    hubfile_service.notify_changed.assert_called_once_with(hubfile)
    assert result is hubfile


def test_create_new_version_rejects_draft():
    service = DataSetService()
    dataset = _mock_dataset_for_edit()
    dataset.ds_meta_data.dataset_doi = None
    dataset.ds_meta_data.deposition_id = None

    with pytest.raises(DatasetMetadataUpdateError, match="Only published"):
        service.create_new_version(dataset, MagicMock(filename="a.uvl"), MagicMock())


def test_create_new_version_requires_a_file():
    """Which file it may be is its type's to say: it is staged as every file
    that comes in is, before its provider is called."""
    service = DataSetService()
    dataset = _published_at_the_fake(_mock_dataset_for_edit(), record_id="111")

    with pytest.raises(DatasetMetadataValidationError, match="A file is required"):
        service.create_new_version(dataset, None, MagicMock())


def _uvl_upload(name="v2.uvl"):
    import io

    from werkzeug.datastructures import FileStorage

    return FileStorage(
        stream=io.BytesIO(b"features\n    Root\n        mandatory\n            A\n"),
        filename=name,
    )


def test_create_new_version_creates_linked_dataset(
    test_app, clean_database, provider, takes_any_file
):
    owner, (old,) = _make_lineage("version@example.com", versions=1)

    new = DataSetService().create_new_version(old, _uvl_upload(), owner)

    [draft] = provider.records
    assert new.id != old.id
    assert new.dataset_version == 2
    assert new.dataset_origin_id == old.id
    assert new.ds_meta_data.dataset_doi == provider.pid_of(draft)
    assert new.ds_meta_data.deposition_id == int(draft)
    assert new.provider == "fake"
    # A version of the record of the version before, at the same provider.
    assert provider.names() == ["new_version", "upload", "publish"]
    assert provider.calls[0][1] == old.publisher_record_id
    assert any(name.endswith("/v2.uvl") for name in provider.records[draft]["files"])


def test_create_new_version_refuses_a_dataset_that_is_already_superseded(
    test_app, clean_database, provider
):
    # Two /new-version calls against the same node (a client retry after a
    # timeout, a duplicated job, a stale dataset id) would create two children
    # claiming the same predecessor. Nothing downstream could then answer
    # "which one is the newest version", and a transfer would move one branch
    # and leave the other behind.
    owner, (v1, v2) = _make_lineage("supersede@example.com")

    with pytest.raises(DatasetMetadataUpdateError, match="already been superseded"):
        DataSetService().create_new_version(v1, _uvl_upload(), owner)

    assert provider.calls == []
    assert [dataset.id for dataset in v1.all_versions()] == [v1.id, v2.id]


def test_create_new_version_removes_the_clone_when_its_provider_fails(
    test_app, clean_database, provider, takes_any_file
):
    # The clone is committed before the provider is called, so a failure has
    # to take it back out. An abandoned clone would sit in the lineage forever
    # with no DOI, and the lineage endpoints would advertise it as the newest
    # version.
    from splent_io.splent_feature_dataset.repositories import DataSetRepository

    owner, (v1,) = _make_lineage("orphan-clone@example.com", versions=1)
    provider.fail["new_version"] = ProviderUnavailable("502 from the provider")

    with pytest.raises(PublicationFailed) as failure:
        DataSetService().create_new_version(v1, _uvl_upload(), owner)

    assert failure.value.error["minted"] is False
    assert failure.value.http_status == 503
    repository = DataSetRepository()
    assert repository.model.query.count() == 1
    surviving = repository.get_by_id(v1.id)
    assert [dataset.id for dataset in surviving.all_versions()] == [v1.id]
    assert surviving.is_latest_version() is True


def test_create_new_version_keeps_the_clone_when_the_doi_read_fails_after_publishing(
    test_app, clean_database, provider, takes_any_file
):
    # The publish step mints a permanent public DOI. Nothing after it may
    # delete the local row: the record holds the user's files and cannot be
    # withdrawn, so erasing the only local pointer to it strands it forever.
    from splent_io.splent_feature_dataset.repositories import DataSetRepository

    owner, (v1,) = _make_lineage("published-orphan@example.com", versions=1)
    provider.publish_answers_pid = False
    provider.fail["fetch_record"] = ProviderUnavailable("read timed out")

    with pytest.raises(PublicationFailed) as failure:
        DataSetService().create_new_version(v1, _uvl_upload(), owner)

    # Nobody knows whether it was minted: never a 4xx, never discarded.
    assert failure.value.error["minted"] is None
    assert failure.value.http_status >= 500
    assert provider.names().count("publish") == 1
    [draft] = provider.records

    repository = DataSetRepository()
    assert repository.model.query.count() == 2
    survivor = [
        dataset for dataset in repository.model.query.all() if dataset.id != v1.id
    ][0]
    # The record id is the handle that makes reconciliation possible.
    assert survivor.publisher_record_id == draft
    assert survivor.ds_meta_data.deposition_id == int(draft)
    assert survivor.ds_meta_data.dataset_doi is None
    assert survivor.status == DatasetStatus.FAILED.value


def test_create_new_version_keeps_the_clone_when_its_provider_returns_no_doi_after_publishing(
    test_app, clean_database, provider, monkeypatch, takes_any_file
):
    # Same point of no return, reached through a record published without an
    # identifier instead of an exception.
    from splent_io.splent_feature_dataset.repositories import DataSetRepository

    owner, (v1,) = _make_lineage("published-nodoi@example.com", versions=1)
    monkeypatch.setattr(provider, "pid_of", staticmethod(lambda record_id: None))

    with pytest.raises(PublicationFailed, match="unavailable"):
        DataSetService().create_new_version(v1, _uvl_upload(), owner)

    assert provider.names().count("publish") == 1
    repository = DataSetRepository()
    assert repository.model.query.count() == 2
    survivor = [
        dataset for dataset in repository.model.query.all() if dataset.id != v1.id
    ][0]
    [draft] = provider.records
    assert survivor.publisher_record_id == draft


def test_create_new_version_records_the_deposition_before_publishing(
    test_app, clean_database, provider, monkeypatch, takes_any_file
):
    # The record id has to be committed before the irreversible call, not
    # after it. If the publish step itself dies mid-flight the caller cannot
    # know whether the record went public, and only a persisted record id
    # lets anyone find out.
    from splent_io.splent_feature_dataset.repositories import DataSetRepository

    owner, (v1,) = _make_lineage("deposition-first@example.com", versions=1)
    seen = {}

    def _capture(self, record_id):
        rows = DataSetRepository().model.query.all()
        seen["record_ids"] = [row.publisher_record_id for row in rows]
        seen["record_id"] = record_id
        raise ProviderUnavailable("connection reset while publishing")

    monkeypatch.setattr(provider, "publish", _capture)

    with pytest.raises(PublicationFailed):
        DataSetService().create_new_version(v1, _uvl_upload(), owner)

    # Visible in the database at the moment publish was attempted.
    assert seen["record_id"] in seen["record_ids"]
    # And still there afterwards, because a row the provider has seen is never
    # discarded.
    repository = DataSetRepository()
    assert seen["record_id"] in [
        row.publisher_record_id for row in repository.model.query.all()
    ]


def test_discard_unpublished_version_refuses_a_row_that_names_a_deposition(
    test_app, clean_database
):
    # The structural guard, tested directly. Whatever calls it, a row carrying
    # a record id is a row its provider knows about and must not be deleted.
    from splent_io.splent_feature_dataset.repositories import DataSetRepository

    _, (v1,) = _make_lineage("guard@example.com", versions=1)

    DataSetService()._discard_unpublished_version(v1)

    assert DataSetRepository().get_by_id(v1.id) is not None


def test_clone_does_not_inherit_the_concept_doi_of_its_origin(test_app, clean_database):
    # The provider decides which concept a record belongs to, and it has not
    # been asked yet. A copied value would be a wrong, permanent concept DOI
    # on any clone that ends up in a record of its own.
    owner, (v1,) = _make_lineage(
        "clone-concept@example.com", versions=1, concept_doi="10.5072/zenodo.10"
    )

    clone = DataSetService()._clone_as_new_version(v1, owner)

    assert clone.ds_meta_data.dataset_concept_doi is None
    assert clone.dataset_origin_id == v1.id
    assert clone.dataset_version == 2


def test_publishing_a_clone_stores_the_concept_doi_its_provider_actually_gave_it(
    test_app, clean_database, provider, store_file
):
    # A dataset must never advertise a concept DOI that is not the concept
    # its provider put it in: resolving it would never return this record.
    owner, (v1,) = _make_lineage(
        "clone-publish@example.com", versions=1, concept_doi="10.5072/zenodo.10"
    )
    service = DataSetService()
    clone = service._clone_as_new_version(v1, owner)
    store_file(clone)

    service.publish(clone)

    [draft] = provider.records
    clone = service.get_by_id(clone.id)
    assert clone.ds_meta_data.dataset_doi == provider.pid_of(draft)
    assert clone.ds_meta_data.dataset_concept_doi == (
        f"10.5072/fake.concept.{v1.publisher_record_id}"
    )


# --- Concept DOI ---------------------------------------------------------


def _make_lineage(email, versions=2, concept_doi=None, user=None):
    """Create a real published lineage in the database, oldest first, whose
    records are the test provider's (record ids 1, 2...)."""
    from splent_io.splent_feature_auth.repositories import UserRepository
    from splent_io.splent_feature_dataset.models import PublicationType
    from splent_io.splent_feature_dataset.repositories import (
        DataSetRepository,
        DSMetaDataRepository,
    )

    owner = user or UserRepository().create(email=email, password="pw-123456")
    created = []
    origin_id = None
    for version in range(1, versions + 1):
        meta = DSMetaDataRepository().create(
            title=f"v{version}",
            description="d",
            publication_type=PublicationType.BOOK,
            dataset_doi=f"10.5072/zenodo.{version}",
            dataset_concept_doi=concept_doi,
            deposition_id=version,
        )
        dataset = DataSetRepository().create(
            user_id=owner.id,
            ds_meta_data_id=meta.id,
            dataset_version=version,
            dataset_origin_id=origin_id,
            provider="fake",
        )
        created.append(dataset)
        origin_id = dataset.id
    return owner, created


def test_store_concept_doi_backfills_every_version_of_the_lineage(
    test_app, clean_database
):
    _, (v1, v2) = _make_lineage("concept-store@example.com")

    DataSetService().store_concept_doi(v2, "10.5072/zenodo.0")

    assert v1.ds_meta_data.dataset_concept_doi == "10.5072/zenodo.0"
    assert v2.ds_meta_data.dataset_concept_doi == "10.5072/zenodo.0"


def test_store_concept_doi_overwrites_the_value_of_the_dataset_it_is_given(
    test_app, clean_database
):
    # The value comes from the record this dataset actually points at, so it
    # is the authoritative answer for this row. A stale value inherited from
    # somewhere else would advertise a concept the record is not in, and
    # nothing else would ever correct it.
    _, (v1, v2) = _make_lineage(
        "concept-keep@example.com", concept_doi="10.5072/zenodo.0"
    )

    DataSetService().store_concept_doi(v2, "10.5072/zenodo.999")

    assert v2.ds_meta_data.dataset_concept_doi == "10.5072/zenodo.999"
    # A sibling that already carries a different value belongs to a different
    # concept: that is a real state, so it is logged, not rewritten.
    assert v1.ds_meta_data.dataset_concept_doi == "10.5072/zenodo.0"


def _draft_of_the_lineage(email, store_file):
    """A draft to publish, with a file, bound to nobody yet."""
    _, (dataset,) = _make_lineage(email, versions=1)
    dataset.ds_meta_data.dataset_doi = None
    dataset.ds_meta_data.deposition_id = None
    dataset.status = DatasetStatus.DRAFT.value
    dataset.pid = dataset.pid_scheme = dataset.publisher_record_id = None
    DataSetService().repository.session.commit()
    store_file(dataset)
    return dataset


def test_a_concept_doi_that_cannot_be_kept_leaves_the_publication_done(
    test_app, clean_database, provider, store_file
):
    # By the time it is kept the DOI is minted and committed. A lock timeout
    # on the UPDATE must not turn a successful publication into an error.
    dataset = _draft_of_the_lineage("concept-crash@example.com", store_file)
    service = DataSetService()

    with patch.object(
        DataSetService,
        "store_concept_doi",
        side_effect=RuntimeError("lock wait timeout"),
    ):
        pid = service.publish(dataset)

    dataset = service.get_by_id(dataset.id)
    assert dataset.status == DatasetStatus.PUBLISHED.value
    assert dataset.ds_meta_data.dataset_doi == pid
    assert dataset.ds_meta_data.dataset_concept_doi is None


def test_publishing_stores_the_concept_doi(
    test_app, clean_database, provider, store_file
):
    dataset = _draft_of_the_lineage("concept-publish@example.com", store_file)
    service = DataSetService()

    service.publish(dataset)

    [record_id] = provider.records
    dataset = service.get_by_id(dataset.id)
    assert dataset.ds_meta_data.dataset_doi == provider.pid_of(record_id)
    assert dataset.ds_meta_data.dataset_concept_doi == (
        f"10.5072/fake.concept.{record_id}"
    )


def test_a_version_without_a_concept_doi_takes_the_lineages(
    test_app, clean_database, provider, monkeypatch, takes_any_file
):
    # The publication succeeded, so a provider that names no concept must not
    # lose the lineage: the version before has it.
    from splent_io.splent_feature_dataset.publication import Record

    owner, (old,) = _make_lineage(
        "concept-fallback@example.com", versions=1, concept_doi="10.5072/zenodo.0"
    )
    original = provider._record
    monkeypatch.setattr(
        provider,
        "_record",
        lambda self, record_id: Record(
            **{**original(self, record_id).__dict__, "concept_pid": None}
        ),
    )

    new = DataSetService().create_new_version(old, _uvl_upload(), owner)

    assert new.ds_meta_data.dataset_concept_doi == "10.5072/zenodo.0"


def test_create_new_version_shares_the_concept_doi_with_its_origin(
    test_app, clean_database, provider, takes_any_file
):
    owner, (old,) = _make_lineage("concept-version@example.com", versions=1)

    new = DataSetService().create_new_version(old, _uvl_upload(), owner)

    concept = f"10.5072/fake.concept.{old.publisher_record_id}"
    assert new.ds_meta_data.dataset_concept_doi == concept
    # The older version is backfilled, so the whole lineage shares one handle.
    old = DataSetService().get_by_id(old.id)
    assert old.ds_meta_data.dataset_concept_doi == concept


# --- Lineage resolution ---------------------------------------------------


def test_get_lineage_by_concept_doi_returns_the_chain_oldest_first(
    test_app, clean_database
):
    _, (v1, v2, v3) = _make_lineage(
        "lineage-concept@example.com", versions=3, concept_doi="10.5072/zenodo.0"
    )

    lineage = DataSetService().get_lineage_by_concept_doi("10.5072/zenodo.0")

    assert [dataset.id for dataset in lineage] == [v1.id, v2.id, v3.id]


def test_get_lineage_by_concept_doi_is_empty_when_unknown(test_app, clean_database):
    _make_lineage(
        "lineage-unknown@example.com", versions=1, concept_doi="10.5072/zenodo.0"
    )

    assert DataSetService().get_lineage_by_concept_doi("10.5072/zenodo.404") == []


def test_get_lineage_by_concept_doi_keeps_versions_that_predate_the_column(
    test_app, clean_database
):
    _, (v1, v2) = _make_lineage("lineage-legacy@example.com", versions=2)
    v2.ds_meta_data.dataset_concept_doi = "10.5072/zenodo.0"

    lineage = DataSetService().get_lineage_by_concept_doi("10.5072/zenodo.0")

    assert [dataset.id for dataset in lineage] == [v1.id, v2.id]


def test_get_lineage_by_concept_doi_leaves_out_a_version_from_another_concept(
    test_app, clean_database
):
    # Resolving this concept DOI at Zenodo will never return a version that
    # ended up in a different concept, so naming it here (and, being the
    # newest, calling it the latest) would contradict the record the endpoint
    # exists to point at.
    _, (v1, v2) = _make_lineage("lineage-divergent@example.com", versions=2)
    v1.ds_meta_data.dataset_concept_doi = "10.5072/zenodo.10"
    v2.ds_meta_data.dataset_concept_doi = "10.5072/zenodo.20"
    service = DataSetService()

    assert [
        dataset.id
        for dataset in service.get_lineage_by_concept_doi("10.5072/zenodo.10")
    ] == [v1.id]
    assert [
        dataset.id
        for dataset in service.get_lineage_by_concept_doi("10.5072/zenodo.20")
    ] == [v2.id]


# --- Ownership transfer ---------------------------------------------------


def _store(root, dataset, name="model.uvl", content="features\n    Root\n"):
    """A file of ``dataset`` under its key, through hubfile's service."""
    from splent_framework.db import db

    source = root / f"source-{dataset.id}-{name}"
    source.write_text(content)
    with patch("splent_io.splent_feature_hubfile.tasks.run_task"):
        hubfile = (
            upper("hubfile.services")
            .HubfileService()
            .create_from_file(dataset.id, str(source))
        )
        db.session.commit()
    return hubfile


def _legacy(root, owner_id, dataset, name="legacy.uvl", content="features\n    Old\n"):
    """A file as hubfile 0.4 left it, in its owner's folder, and its row
    without a key."""
    import hashlib

    from splent_framework.db import db

    folder = (
        root / "protected" / "hubfile" / f"user_{owner_id}" / f"dataset_{dataset.id}"
    )
    (folder / "uvl").mkdir(parents=True, exist_ok=True)
    (folder / "uvl" / name).write_text(content)
    row = upper("hubfile.models").Hubfile(
        name=name,
        checksum=hashlib.sha256(content.encode()).hexdigest(),
        size=len(content.encode()),
        dataset_id=dataset.id,
        artifact_type="uvl",
    )
    db.session.add(row)
    db.session.commit()
    return row, folder


def _readable(hubfile):
    return upper("hubfile.storage").StorageService().read_text(hubfile)


def test_transfer_ownership_moves_the_whole_lineage_and_keeps_its_files(
    test_app, clean_database, tmp_path, monkeypatch
):
    """A file is kept by a key that does not name its owner, so the transfer
    is the UPDATE of the owner and a stored file stays where it is. A file
    still in its old owner's folder (hubfile 0.4) goes to its key first."""
    from splent_io.splent_feature_auth.repositories import UserRepository

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    owner, (v1, v2) = _make_lineage("transfer-from@example.com")
    service_account = UserRepository().create(
        email="transfer-to@example.com", password="pw-123456"
    )
    stored = _store(tmp_path, v1)
    key = stored.storage_key
    old, folder = _legacy(tmp_path, owner.id, v2)

    lineage = DataSetService().transfer_ownership(v2, service_account)

    assert [dataset.id for dataset in lineage] == [v1.id, v2.id]
    assert v1.user_id == service_account.id
    assert v2.user_id == service_account.id
    assert stored.storage_key == key and _readable(stored) == "features\n    Root\n"
    assert old.storage_key == f"datasets/{v2.id}/src/{old.id}"
    assert _readable(old) == "features\n    Old\n"
    assert not (folder / "uvl" / "legacy.uvl").exists()


def test_transfer_ownership_works_without_files_on_disk(
    test_app, clean_database, tmp_path, monkeypatch
):
    from splent_io.splent_feature_auth.repositories import UserRepository

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    _, (v1,) = _make_lineage("transfer-nofiles@example.com", versions=1)
    service_account = UserRepository().create(
        email="transfer-nofiles-to@example.com", password="pw-123456"
    )

    DataSetService().transfer_ownership(v1, service_account)

    assert v1.user_id == service_account.id


def test_transfer_ownership_rejects_the_current_owner(
    test_app, clean_database, tmp_path, monkeypatch
):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    owner, (v1,) = _make_lineage("transfer-self@example.com", versions=1)

    with pytest.raises(DatasetOwnershipError, match="already belongs"):
        DataSetService().transfer_ownership(v1, owner)


def test_transfer_ownership_refuses_a_lineage_split_across_accounts(
    test_app, clean_database, tmp_path, monkeypatch
):
    from splent_io.splent_feature_auth.repositories import UserRepository

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    owner, (v1, v2) = _make_lineage("transfer-split@example.com")
    other = UserRepository().create(
        email="transfer-split-other@example.com", password="pw-123456"
    )
    target = UserRepository().create(
        email="transfer-split-target@example.com", password="pw-123456"
    )
    v1.user_id = other.id

    with pytest.raises(DatasetOwnershipError, match="split across several accounts"):
        DataSetService().transfer_ownership(v2, target)

    assert v2.user_id == owner.id


def test_transfer_ownership_moves_every_branch_of_a_split_lineage(
    test_app, clean_database, tmp_path, monkeypatch
):
    # Legacy rows can have two children of the same node. Moving only the first
    # branch would leave published versions, each with a permanent DOI, behind
    # with the previous owner, and neither account could version the record
    # afterwards.
    from splent_io.splent_feature_auth.repositories import UserRepository
    from splent_io.splent_feature_dataset.models import PublicationType
    from splent_io.splent_feature_dataset.repositories import (
        DataSetRepository,
        DSMetaDataRepository,
    )

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    owner, (v1,) = _make_lineage("split-branch@example.com", versions=1)
    target = UserRepository().create(
        email="split-branch-to@example.com", password="pw-123456"
    )

    def child(doi):
        meta = DSMetaDataRepository().create(
            title="branch",
            description="d",
            publication_type=PublicationType.BOOK,
            dataset_doi=doi,
            deposition_id=2,
        )
        return DataSetRepository().create(
            user_id=owner.id,
            ds_meta_data_id=meta.id,
            dataset_version=2,
            dataset_origin_id=v1.id,
        )

    branch_a = child("10.5072/zenodo.201")
    branch_b = child("10.5072/zenodo.202")
    files = [_store(tmp_path, dataset) for dataset in (v1, branch_a, branch_b)]

    moved = DataSetService().transfer_ownership(branch_b, target)

    assert [dataset.id for dataset in moved] == [v1.id, branch_a.id, branch_b.id]
    for dataset in (v1, branch_a, branch_b):
        assert dataset.user_id == target.id
    assert all(_readable(hubfile) == "features\n    Root\n" for hubfile in files)


# --- Ownership transfer consent -------------------------------------------


def test_request_ownership_transfer_moves_nothing_until_it_is_accepted(
    test_app, clean_database, tmp_path, monkeypatch
):
    # A dataset carries a permanent Zenodo DOI and shows up in its owner's
    # public listings, so an account that never asked for it must be able to
    # refuse.
    from splent_io.splent_feature_auth.repositories import UserRepository
    from splent_io.splent_feature_dataset.models import DatasetTransferStatus

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    owner, (v1, v2) = _make_lineage("offer-from@example.com")
    recipient = UserRepository().create(
        email="offer-to@example.com", password="pw-123456"
    )

    with patch(
        "splent_io.splent_feature_mail.services.MailService.send"
    ) as mail_service:
        transfer = DataSetService().request_ownership_transfer(
            v1, owner, recipient, message="please take it"
        )

    assert transfer.status == DatasetTransferStatus.PENDING
    assert transfer.to_user_id == recipient.id
    assert v1.user_id == owner.id
    assert v2.user_id == owner.id
    mail_service.assert_called_once()  # SPLENT mail: MailService.send


def test_accept_ownership_transfer_moves_the_whole_lineage(
    test_app, clean_database, tmp_path, monkeypatch
):
    from splent_io.splent_feature_auth.repositories import UserRepository
    from splent_io.splent_feature_dataset.models import DatasetTransferStatus

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    owner, (v1, v2) = _make_lineage("accept-from@example.com")
    recipient = UserRepository().create(
        email="accept-to@example.com", password="pw-123456"
    )
    service = DataSetService()

    with patch("splent_io.splent_feature_mail.services.MailService.send"):
        transfer = service.request_ownership_transfer(v1, owner, recipient)
        lineage = service.accept_ownership_transfer(transfer, recipient)

    assert [dataset.id for dataset in lineage] == [v1.id, v2.id]
    assert v1.user_id == recipient.id
    assert v2.user_id == recipient.id
    assert transfer.status == DatasetTransferStatus.ACCEPTED
    assert transfer.resolved_at is not None


def test_declined_transfer_leaves_the_dataset_where_it_was(
    test_app, clean_database, tmp_path, monkeypatch
):
    from splent_io.splent_feature_auth.repositories import UserRepository
    from splent_io.splent_feature_dataset.models import DatasetTransferStatus

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    owner, (v1,) = _make_lineage("decline-from@example.com", versions=1)
    recipient = UserRepository().create(
        email="decline-to@example.com", password="pw-123456"
    )
    service = DataSetService()

    with patch("splent_io.splent_feature_mail.services.MailService.send"):
        transfer = service.request_ownership_transfer(v1, owner, recipient)
        service.decline_ownership_transfer(transfer, recipient)

    assert transfer.status == DatasetTransferStatus.DECLINED
    assert v1.user_id == owner.id

    with pytest.raises(DatasetOwnershipError, match="already declined"):
        service.accept_ownership_transfer(transfer, recipient)


def test_only_the_receiving_account_can_accept_a_transfer(
    test_app, clean_database, tmp_path, monkeypatch
):
    from splent_io.splent_feature_auth.repositories import UserRepository

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    owner, (v1,) = _make_lineage("wrong-accept-from@example.com", versions=1)
    recipient = UserRepository().create(
        email="wrong-accept-to@example.com", password="pw-123456"
    )
    stranger = UserRepository().create(
        email="wrong-accept-stranger@example.com", password="pw-123456"
    )
    service = DataSetService()

    with patch("splent_io.splent_feature_mail.services.MailService.send"):
        transfer = service.request_ownership_transfer(v1, owner, recipient)

    with pytest.raises(
        DatasetOwnershipError, match="Only the account the dataset was offered to"
    ):
        service.accept_ownership_transfer(transfer, stranger)

    assert v1.user_id == owner.id


def test_a_second_offer_on_the_same_lineage_is_refused(
    test_app, clean_database, tmp_path, monkeypatch
):
    from splent_io.splent_feature_auth.repositories import UserRepository

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    owner, (v1, v2) = _make_lineage("double-offer@example.com")
    first = UserRepository().create(
        email="double-offer-one@example.com", password="pw-123456"
    )
    second = UserRepository().create(
        email="double-offer-two@example.com", password="pw-123456"
    )
    service = DataSetService()

    with patch("splent_io.splent_feature_mail.services.MailService.send"):
        service.request_ownership_transfer(v1, owner, first)
        with pytest.raises(DatasetOwnershipError, match="already pending"):
            # Any member of the lineage blocks the next offer: the whole chain
            # travels together.
            service.request_ownership_transfer(v2, owner, second)


def test_a_cancelled_offer_can_no_longer_be_accepted(
    test_app, clean_database, tmp_path, monkeypatch
):
    from splent_io.splent_feature_auth.repositories import UserRepository
    from splent_io.splent_feature_dataset.models import DatasetTransferStatus

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    owner, (v1,) = _make_lineage("cancel-from@example.com", versions=1)
    recipient = UserRepository().create(
        email="cancel-to@example.com", password="pw-123456"
    )
    service = DataSetService()

    with patch("splent_io.splent_feature_mail.services.MailService.send"):
        transfer = service.request_ownership_transfer(v1, owner, recipient)
    service.cancel_ownership_transfer(transfer, owner)

    assert transfer.status == DatasetTransferStatus.CANCELLED
    with pytest.raises(DatasetOwnershipError, match="already cancelled"):
        service.accept_ownership_transfer(transfer, recipient)
    assert v1.user_id == owner.id


def test_transfer_ownership_puts_back_the_files_it_moved_when_it_fails(
    test_app, clean_database, tmp_path, monkeypatch
):
    """The files of the old layout move to their keys in the transaction of
    the transfer, and go back with it if it rolls back: half a lineage is
    never left behind, nor a file where its row does not say."""
    from splent_framework.db import db

    from splent_io.splent_feature_auth.repositories import UserRepository

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path / "protected"))
    owner, (v1, v2) = _make_lineage("transfer-rollback@example.com")
    target = UserRepository().create(
        email="transfer-rollback-to@example.com", password="pw-123456"
    )
    old, folder = _legacy(tmp_path, owner.id, v1)
    old_id = old.id

    with patch.object(db.session, "commit", side_effect=RuntimeError("down")):
        with pytest.raises(RuntimeError, match="down"):
            DataSetService().transfer_ownership(v1, target)

    db.session.expire_all()
    assert (folder / "uvl" / "legacy.uvl").exists()
    assert db.session.get(upper("hubfile.models").Hubfile, old_id).storage_key is None
    assert v1.user_id == owner.id
    assert v2.user_id == owner.id


# --- Admin cleanup command -------------------------------------------------


def _load_rosemary_command(module_name):
    """Load a rosemary command by path.

    `rosemary` resolves to the repository directory as a namespace package, so
    the real command modules under rosemary/src are not importable by name.
    """
    import importlib.util
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[4]
        / "rosemary"
        / "src"
        / "rosemary"
        / "commands"
        / f"{module_name}.py"
    )
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
