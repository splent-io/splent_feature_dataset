"""A dataset its owner keeps out of the listings: its DOI still leads to it."""

from splent_framework.db import db

from splent_io.splent_feature_dataset import dump, search_sources
from splent_io.splent_feature_dataset.access import DatasetAccessPolicy
from splent_io.splent_feature_dataset.models import DataSet, DatasetStatus
from splent_io.splent_feature_dataset.repositories import DataSetRepository

DOI = "10.1234/hidden1"


def _published(test_client, make_user, make_dataset, email="ada@example.com"):
    with test_client.application.app_context():
        dataset = make_dataset(make_user(email), doi=DOI, title="Kept quiet")
        return dataset.id


def _hide(test_client, dataset_id, hidden="1"):
    return test_client.post(f"/datasets/{dataset_id}/hidden", data={"hidden": hidden})


def _listed_ids():
    return {row.id for row in DataSet.query.filter(DatasetAccessPolicy.listed_clause())}


def test_its_owner_hides_it_and_every_listing_lets_go(
    test_client, make_user, make_dataset, login
):
    dataset_id = _published(test_client, make_user, make_dataset)
    login()

    assert _hide(test_client, dataset_id).status_code == 302

    with test_client.application.app_context():
        dataset = db.session.get(DataSet, dataset_id)
        assert dataset.is_hidden()
        assert dataset_id not in _listed_ids()
        assert dataset_id not in {d.id for d in DataSetRepository().newest(50)}
        assert dataset_id not in {d.id for d in DataSetRepository().most_items(50)}
        assert dataset_id not in {d.id for d in dump._public_versions()}
        assert search_sources.shown_version(dataset) is None
        assert search_sources.document(dataset) is None
        # Who may read it has not changed.
        assert DatasetAccessPolicy.is_public(dataset)


def test_its_doi_still_leads_to_it_and_search_engines_are_told_to_leave_it(
    test_client, make_user, make_dataset, login
):
    dataset_id = _published(test_client, make_user, make_dataset)
    login()
    _hide(test_client, dataset_id)
    test_client.post("/logout")
    test_client.get("/logout")

    page = test_client.get(f"/doi/{DOI}/")

    assert page.status_code == 200
    assert b'<meta name="robots" content="noindex">' in page.data
    # The notice is its owner's.
    assert b"out of the listings" not in page.data


def test_its_owner_is_told_and_brings_it_back(
    test_client, make_user, make_dataset, login
):
    dataset_id = _published(test_client, make_user, make_dataset)
    login()
    _hide(test_client, dataset_id)

    assert b"out of the listings" in test_client.get(f"/doi/{DOI}/").data
    listed = test_client.get("/datasets/list").data
    assert b"Hidden from the listings" in listed and b"Show in the listings" in listed

    _hide(test_client, dataset_id, hidden="0")

    with test_client.application.app_context():
        dataset = db.session.get(DataSet, dataset_id)
        assert not dataset.is_hidden()
        assert dataset_id in _listed_ids()
        assert search_sources.shown_version(dataset) is not None
    assert b"Hide from the listings" in test_client.get("/datasets/list").data


def test_only_its_owner_hides_it(test_client, make_user, make_dataset, login):
    dataset_id = _published(test_client, make_user, make_dataset)
    with test_client.application.app_context():
        make_user("grace@example.com")
    login("grace@example.com")

    assert _hide(test_client, dataset_id).status_code == 403

    with test_client.application.app_context():
        assert not db.session.get(DataSet, dataset_id).is_hidden()


def test_a_visitor_is_sent_to_sign_in(test_client, make_user, make_dataset):
    dataset_id = _published(test_client, make_user, make_dataset)

    assert _hide(test_client, dataset_id).status_code in (302, 401)

    with test_client.application.app_context():
        assert not db.session.get(DataSet, dataset_id).is_hidden()


def test_a_draft_cannot_be_hidden(test_client, make_user, make_dataset, login):
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user(), doi=None, title="Draft").id
    login()

    _hide(test_client, dataset_id)

    with test_client.application.app_context():
        assert not db.session.get(DataSet, dataset_id).is_hidden()


def test_a_withdrawn_dataset_is_not_listed_either_way(
    test_client, make_user, make_dataset
):
    dataset_id = _published(test_client, make_user, make_dataset)
    with test_client.application.app_context():
        db.session.get(DataSet, dataset_id).status = DatasetStatus.WITHDRAWN.value
        db.session.commit()
        assert dataset_id not in _listed_ids()


def test_every_version_goes_and_a_new_one_stays_out(
    test_client, make_user, make_dataset, login
):
    with test_client.application.app_context():
        user = make_user()
        first = make_dataset(user, doi="10.1234/v1", title="First")
        first_id = first.id
        second = make_dataset(user, doi="10.1234/v2", title="Second")
        second.dataset_origin_id = first_id
        second.lineage_root_id = first_id
        db.session.commit()
        second_id = second.id
    login()

    _hide(test_client, first_id)

    with test_client.application.app_context():
        assert db.session.get(DataSet, second_id).is_hidden()
        origin = db.session.get(DataSet, second_id)
        third = DataSet(
            user_id=origin.user_id,
            ds_meta_data_id=origin.ds_meta_data_id,
            dataset_origin_id=second_id,
        )
        db.session.add(third)
        db.session.commit()
        assert third.is_hidden()
