"""DL-4: a new version is a version draft.

The old new version published the uploaded file alone: every other file of
the dataset was missing from it, and a Model.UVL, or a name another script
wrote, published a record with no file at all (A01-07, A07-04). A new version
is now a draft of its own, with every file of the version it comes from,
which its owner changes (adds, replaces and removes files, each checked as its
type asks, whatever the case of its extension and with its name as it was
written), and publishes from My datasets after a summary of what changed and
a confirmation. A version with no file is never sent to its provider. API
v1's new-version is the same draft, given its file and published at once.
"""

import io

import pytest
from splent_framework.db import db
from werkzeug.datastructures import FileStorage

from splent_io.splent_feature_dataset.uvl import is_uvl


@pytest.mark.parametrize(
    "name", ["model.uvl", "Model.UVL", "deep/path/m.Uvl", "/abs/x.uVL"]
)
def test_is_uvl_whatever_the_case(name):
    assert is_uvl(name) is True


@pytest.mark.parametrize("name", ["model.uvl.txt", "model.json", "uvl", "", None, 3])
def test_is_uvl_refuses_the_rest(name):
    assert is_uvl(name) is False


@pytest.fixture
def published(
    test_client, make_user, make_dataset, store_file, provider, takes_any_file
):
    """A dataset published at the test's provider, with two files, one in a
    folder; answers its id."""
    with test_client.application.app_context():
        dataset = make_dataset(make_user(), provider="fake")
        dataset.publisher_record_id = "42"
        db.session.commit()
        store_file(dataset, name="a.uvl", content="features\n    A\n")
        store_file(dataset, name="b.uvl", content="features\n    B\n", directory="sub")
        return dataset.id


def _dataset(dataset_id):
    from splent_io.splent_feature_dataset.models import DataSet

    return db.session.get(DataSet, dataset_id)


def _paths(dataset):
    return sorted(hubfile.relative_path for hubfile in dataset.files())


def _content(hubfile):
    from splent_framework.services.service_locator import service_proxy

    return service_proxy("StorageService").read_text(hubfile)


def _upload(name, content="features\n    New\n"):
    return FileStorage(stream=io.BytesIO(content.encode()), filename=name)


# ── Opening a version draft ──────────────────────────────────────────────────


def test_a_version_draft_takes_every_file_of_the_published_version(
    test_client, published
):
    from splent_io.splent_feature_dataset.lineage import LineageService

    with test_client.application.app_context():
        origin = _dataset(published)
        version = LineageService().open_version(origin, origin.user)

        assert version.status == "draft"
        assert (version.dataset_version, version.dataset_origin_id) == (2, origin.id)
        assert version.is_synchronized() is False
        assert _paths(version) == ["a.uvl", "sub/b.uvl"] == _paths(origin)
        # The same content, under keys of their own.
        for copy, original in zip(version.files(), origin.files()):
            assert copy.storage_key != original.storage_key
            assert _content(copy) == _content(original)
        assert [a.name for a in version.ds_meta_data.authors] == ["Ada Lovelace"]
        assert version.ds_meta_data.title == origin.ds_meta_data.title
        assert LineageService().changes(version) == {
            "kept": ["a.uvl", "sub/b.uvl"],
            "replaced": [],
            "added": [],
            "removed": [],
        }
        # Opened again, it is the same draft: one version at a time.
        assert LineageService().open_version(origin, origin.user).id == version.id
        # The published version stays the newest public one meanwhile.
        assert origin.latest_version().id == origin.id


def test_a_draft_is_not_versioned(test_client, make_user, make_dataset):
    from splent_io.splent_feature_dataset.errors import DatasetMetadataUpdateError
    from splent_io.splent_feature_dataset.lineage import LineageService

    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None)
        with pytest.raises(DatasetMetadataUpdateError, match="Only published"):
            LineageService().open_version(draft, draft.user)


def test_the_edit_page_opens_the_version_draft_and_publishes_nothing(
    test_client, published, login, provider
):
    login()

    response = test_client.post(
        f"/dataset/{published}/new-version",
        headers={"X-Requested-With": "XMLHttpRequest"},
    )

    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    assert body["version"] == 2
    assert body["edit_url"] == f"/dataset/edit/{body['dataset_id']}"
    assert provider.calls == []
    page = test_client.get(body["edit_url"]).data.decode()
    assert 'id="version-draft-notice"' in page
    assert "2 kept" in page
    # The published version's page leads to the draft instead of opening
    # another one.
    origin = test_client.get(f"/dataset/edit/{published}").data.decode()
    assert f"/dataset/edit/{body['dataset_id']}" in origin
    assert "Continue version 2" in origin


# ── Changing its files ───────────────────────────────────────────────────────


@pytest.fixture
def version_draft(test_client, published):
    from splent_io.splent_feature_dataset.lineage import LineageService

    with test_client.application.app_context():
        origin = _dataset(published)
        return LineageService().open_version(origin, origin.user).id


def test_a_version_draft_replaces_and_removes_its_files(
    test_client, version_draft, login
):
    from splent_io.splent_feature_dataset.lineage import LineageService

    with test_client.application.app_context():
        version = _dataset(version_draft)
        a, b = sorted(version.files(), key=lambda hubfile: hubfile.relative_path)
        a_id, b_id = a.id, b.id
    login()

    replaced = test_client.post(
        f"/dataset/{version_draft}/hubfile/{a_id}/replace",
        data={"file": (io.BytesIO(b"features\n    Changed\n"), "a.uvl")},
        content_type="multipart/form-data",
    )
    removed = test_client.post(f"/dataset/{version_draft}/hubfile/{b_id}/remove")

    assert replaced.status_code == 200, replaced.get_json()
    assert removed.status_code == 200, removed.get_json()
    with test_client.application.app_context():
        version = _dataset(version_draft)
        assert _paths(version) == ["a.uvl"]
        assert _content(version.files()[0]) == "features\n    Changed\n"
        assert LineageService().changes(version) == {
            "kept": [],
            "replaced": ["a.uvl"],
            "added": [],
            "removed": ["sub/b.uvl"],
        }
        # The published version keeps its own.
        assert _paths(version.dataset_origin) == ["a.uvl", "sub/b.uvl"]
        assert _content(version.dataset_origin.files()[0]) == "features\n    A\n"


def test_a_draft_keeps_one_file_at_least(test_client, version_draft, login):
    with test_client.application.app_context():
        ids = [hubfile.id for hubfile in _dataset(version_draft).files()]
    login()

    first = test_client.post(f"/dataset/{version_draft}/hubfile/{ids[0]}/remove")
    last = test_client.post(f"/dataset/{version_draft}/hubfile/{ids[1]}/remove")

    assert first.status_code == 200
    assert last.status_code == 400
    assert "one file at least" in last.get_json()["message"]


def test_a_version_draft_adds_files_whatever_the_case_and_script_of_their_name(
    test_client, version_draft, login, stage
):
    from splent_io.splent_feature_auth.models import User
    from splent_io.splent_feature_dataset.lineage import LineageService

    with test_client.application.app_context():
        version = _dataset(version_draft)
        owner = db.session.get(User, version.user_id)
        upload_id, parts = stage(
            owner,
            {"Model.UVL": "features\n    Up\n", "模型.uvl": "features\n    Han\n"},
        )
        form = {
            "title": version.ds_meta_data.title,
            "description": "d",
            "upload_id": upload_id,
            "upload_parts[]": parts,
        }
    login()

    response = test_client.post(
        f"/dataset/edit/{version_draft}",
        data=form,
        headers={"X-Requested-With": "XMLHttpRequest"},
    )

    assert response.status_code == 200, response.get_json()
    with test_client.application.app_context():
        version = _dataset(version_draft)
        assert _paths(version) == ["Model.UVL", "a.uvl", "sub/b.uvl", "模型.uvl"]
        assert LineageService().changes(version)["added"] == ["Model.UVL", "模型.uvl"]
        # The authors the form did not send are left as they were.
        assert [a.name for a in version.ds_meta_data.authors] == ["Ada Lovelace"]


def test_a_file_at_the_place_of_one_the_draft_has_is_refused(
    test_client, version_draft, login, stage
):
    from splent_io.splent_feature_auth.models import User

    with test_client.application.app_context():
        version = _dataset(version_draft)
        owner = db.session.get(User, version.user_id)
        upload_id, parts = stage(owner, {"a.uvl": "features\n    Other\n"})
        form = {
            "title": "t",
            "description": "d",
            "upload_id": upload_id,
            "upload_parts[]": parts,
        }
    login()

    response = test_client.post(
        f"/dataset/edit/{version_draft}",
        data=form,
        headers={"X-Requested-With": "XMLHttpRequest"},
    )

    assert response.status_code == 400
    assert "Replace that file" in response.get_json()["message"]


# ── Publishing it ────────────────────────────────────────────────────────────


def test_my_datasets_shows_what_the_version_changes_before_it_is_published(
    test_client, version_draft, login
):
    login()

    page = test_client.get("/datasets/list").data.decode()

    assert "Publish version 2" in page
    assert "New version of a published dataset" in page
    summary = page[page.index('id="publish-summary-') :].split("</template>")[0]
    assert "Version 2 holds" in summary
    assert "sub/b.uvl" in summary


@pytest.mark.uvl_layer
def test_a_version_draft_is_published_as_a_version_of_its_record(
    test_client, version_draft, login, provider
):
    login()

    response = test_client.post(
        f"/datasets/sync/{version_draft}", data={"confirm": "1"}
    )

    assert response.status_code == 200, response.get_json()
    assert provider.names() == ["new_version", "upload", "publish"]
    assert provider.calls[0][1] == "42"
    with test_client.application.app_context():
        version = _dataset(version_draft)
        assert version.status == "published"
        assert version.is_latest_version()
    # The deposit holds every file of the version (and what uvl derives
    # from them, when the product deposits that too).
    [record] = provider.records.values()
    files = [path for path in record["files"] if path.startswith("uvl/")]
    assert sorted(files) == ["uvl/a.uvl", "uvl/sub/b.uvl"]


def test_a_version_with_no_file_never_reaches_its_provider(
    test_client, version_draft, provider
):
    from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError
    from splent_io.splent_feature_dataset.publishing import PublishDataset

    with test_client.application.app_context():
        version = _dataset(version_draft)
        for hubfile in list(version.files()):
            version.hubfiles.remove(hubfile)
        db.session.commit()
        with pytest.raises(DatasetMetadataValidationError, match="no files"):
            PublishDataset().request(version)
        assert version.status == "draft"
    assert provider.calls == []


# ── API v1's new-version, in one call ────────────────────────────────────────


def test_the_api_version_replaces_the_file_at_its_path_and_keeps_the_rest(
    test_client, published, provider
):
    from splent_io.splent_feature_dataset.lineage import LineageService

    with test_client.application.app_context():
        origin = _dataset(published)
        version = LineageService().new_version(
            origin, _upload("a.uvl", "features\n    Two\n"), origin.user
        )
        assert version.status == "published"
        assert _paths(version) == ["a.uvl", "sub/b.uvl"]
        a = next(f for f in version.files() if f.relative_path == "a.uvl")
        assert _content(a) == "features\n    Two\n"


def test_the_api_version_of_a_single_file_dataset_takes_the_new_name(
    test_client, make_user, make_dataset, store_file, provider, takes_any_file
):
    """As version 2.12 did: the upload replaces the only file."""
    from splent_io.splent_feature_dataset.lineage import LineageService

    with test_client.application.app_context():
        origin = make_dataset(make_user(), provider="fake")
        origin.publisher_record_id = "42"
        db.session.commit()
        store_file(origin, name="old.uvl")
        version = LineageService().new_version(
            origin, _upload("Model.UVL"), origin.user
        )

        assert _paths(version) == ["Model.UVL"]


def test_the_api_version_adds_a_file_of_a_new_path(test_client, published, provider):
    from splent_io.splent_feature_dataset.lineage import LineageService

    with test_client.application.app_context():
        origin = _dataset(published)
        version = LineageService().new_version(origin, _upload("c.uvl"), origin.user)

        assert _paths(version) == ["a.uvl", "c.uvl", "sub/b.uvl"]


def test_the_api_version_names_the_file_it_replaces(test_client, published, provider):
    from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError
    from splent_io.splent_feature_dataset.lineage import LineageService
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        origin = _dataset(published)
        with pytest.raises(DatasetMetadataValidationError, match="no file at"):
            LineageService().new_version(
                origin, _upload("c.uvl"), origin.user, replaces="missing.uvl"
            )
        # The version that could not take its file went again.
        assert DataSet.query.filter_by(dataset_origin_id=origin.id).count() == 0
        version = LineageService().new_version(
            origin, _upload("c.uvl"), origin.user, replaces="sub/b.uvl"
        )

        assert _paths(version) == ["a.uvl", "c.uvl"]


def test_the_api_refuses_a_version_while_one_is_being_prepared(
    test_client, version_draft, provider
):
    from splent_io.splent_feature_dataset.errors import DatasetMetadataUpdateError
    from splent_io.splent_feature_dataset.lineage import LineageService

    with test_client.application.app_context():
        origin = _dataset(version_draft).dataset_origin
        with pytest.raises(DatasetMetadataUpdateError, match="under way already"):
            LineageService().new_version(origin, _upload("c.uvl"), origin.user)
    assert provider.calls == []


def test_a_version_that_fails_before_anything_was_minted_goes(
    test_client, published, provider
):
    from splent_io.splent_feature_dataset.lineage import LineageService
    from splent_io.splent_feature_dataset.models import DataSet
    from splent_io.splent_feature_dataset.publication import (
        ProviderValidationError,
        PublicationFailed,
    )

    provider.fail["new_version"] = ProviderValidationError("title: required")
    with test_client.application.app_context():
        origin = _dataset(published)
        with pytest.raises(PublicationFailed):
            LineageService().new_version(origin, _upload("a.uvl"), origin.user)
        assert DataSet.query.filter_by(dataset_origin_id=origin.id).count() == 0


def test_a_version_draft_keeps_the_anonymity_of_its_version(
    test_client, version_draft, login
):
    """A new version names its authors, or nobody, as the record it is a
    version of does."""
    login()

    response = test_client.post(
        f"/dataset/edit/{version_draft}",
        data={"title": "t", "description": "d", "dataset_type": "zenodo_anonymous"},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    page = test_client.get(f"/dataset/edit/{version_draft}").data.decode()

    assert response.status_code == 400
    assert "anonymity cannot change" in response.get_json()["message"]
    anonymous = page[page.index('value="anonymous"') :].split(">", 1)[0]
    assert "disabled" in anonymous
