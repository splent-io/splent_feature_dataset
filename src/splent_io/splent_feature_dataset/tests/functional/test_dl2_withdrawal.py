"""DL-2 (P0): a published dataset is withdrawn, never deleted.

Regression tests for 04-plancha-uvlhub3.md §4.5 DL-2. Its DOI is permanent
at the publisher, so deleting a published dataset (its owner could, within
30 days) left a DOI leading to a 500: the metadata stayed behind with no
dataset, and /doi/<doi> and its QR read through it.

The F0 patch, done here:
- a published dataset cannot be deleted, from the web or the API; a draft
  can, whatever its age;
- deleting a draft takes its metadata (and authors) with it;
- a DOI whose metadata answers for no dataset is a 404, at its landing page
  and at its QR.

Withdrawing a published dataset, with a tombstone (410, or 451 for a legal
reason) at its DOI and a command and an admin action to do it, needs the
explicit lifecycle of DL-1 and is the rewrite of F5: strict xfail.
"""

import pytest

F5 = "DL-2 (F5): withdrawal and its tombstone need the lifecycle of DL-1"


def test_the_owner_cannot_delete_a_published_dataset(
    test_client, make_user, make_dataset, login
):
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        published_id = make_dataset(make_user()).id
    login()

    response = test_client.post(
        f"/dataset/delete/{published_id}", follow_redirects=True
    )

    assert response.status_code == 200
    assert b"it is published" in response.data
    with test_client.application.app_context():
        assert DataSet.query.get(published_id) is not None
    assert test_client.get("/doi/10.1234/test1/").status_code == 200


def test_the_api_cannot_delete_a_published_dataset(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_apikeys.services import ApiTokenService
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        user = make_user()
        published_id = make_dataset(user).id
        _row, token = ApiTokenService().mint(user, "test", ["write_dataset"], 30)

    response = test_client.delete(
        f"/api/v1/datasets/{published_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 403
    with test_client.application.app_context():
        assert DataSet.query.get(published_id) is not None


def test_an_old_draft_is_deleted_with_its_metadata(
    test_client, make_user, make_dataset, login
):
    from datetime import datetime, timedelta

    import pytz
    from splent_framework.db import db

    from splent_io.splent_feature_dataset.models import Author, DataSet, DSMetaData

    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None)
        draft.created_at = datetime.now(pytz.utc) - timedelta(days=400)
        db.session.commit()
        draft_id, meta_id = draft.id, draft.ds_meta_data_id
    login()

    test_client.post(f"/dataset/delete/{draft_id}", follow_redirects=True)

    with test_client.application.app_context():
        assert DataSet.query.get(draft_id) is None
        assert DSMetaData.query.get(meta_id) is None
        assert Author.query.filter_by(ds_meta_data_id=meta_id).count() == 0


@pytest.mark.parametrize("path", ["/doi/10.1234/gone/", "/doi/10.1234/gone/qr"])
def test_a_doi_left_without_its_dataset_is_a_404(test_client, path):
    """Metadata a deletion left behind, as it did before this release."""
    from splent_framework.db import db

    from splent_io.splent_feature_dataset.models import DSMetaData

    with test_client.application.app_context():
        db.session.add(
            DSMetaData(title="Gone", description="d", dataset_doi="10.1234/gone")
        )
        db.session.commit()

    assert test_client.get(path, follow_redirects=True).status_code == 404


# ── F5 ────────────────────────────────────────────────────────────────────────


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=F5)
def test_a_withdrawn_dataset_leaves_a_tombstone_at_its_doi(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.services import DataSetService

    with test_client.application.app_context():
        dataset = make_dataset(make_user())
        service = DataSetService()
        assert hasattr(service, "withdraw"), "there is no way to withdraw a dataset"
        service.withdraw(dataset, reason="Requested by its authors")

    response = test_client.get("/doi/10.1234/test1/")
    assert response.status_code == 410
    assert "10.1234/test1" in response.data.decode()
