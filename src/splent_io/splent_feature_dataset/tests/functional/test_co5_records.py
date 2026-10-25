"""/records/<public_id>/, the canonical landing of a dataset (CO-5), and a
concept DOI that leads to the newest version (CT-4)."""

from splent_framework.db import db


def _published(test_client, make_user, make_dataset, **kwargs):
    with test_client.application.app_context():
        dataset = make_dataset(make_user(), **kwargs)
        return dataset.id, dataset.public_id


def test_a_published_dataset_answers_at_its_public_id(
    test_client, make_user, make_dataset
):
    _, public_id = _published(test_client, make_user, make_dataset)

    page = test_client.get(f"/records/{public_id}/")
    lower = test_client.get(f"/records/{public_id.lower()}")

    assert page.status_code == 200
    assert "Test dataset" in page.get_data(as_text=True)
    assert lower.status_code == 200


def test_the_public_id_negotiates_as_the_doi_does(
    test_client, make_user, make_dataset, cites
):
    _, public_id = _published(test_client, make_user, make_dataset)

    machine = test_client.get(
        f"/records/{public_id}/", headers={"Accept": "application/ld+json"}
    )

    assert machine.content_type.startswith("application/ld+json")


def test_a_draft_and_an_unknown_id_have_no_landing(
    test_client, make_user, make_dataset, login
):
    _, public_id = _published(test_client, make_user, make_dataset, doi=None)
    login()

    assert test_client.get(f"/records/{public_id}/").status_code == 404
    assert test_client.get("/records/01J00000000000000000000000/").status_code == 404
    assert test_client.get("/records/not-an-id/").status_code == 404


def test_every_dataset_is_given_its_id_and_its_root(
    test_client, make_user, make_dataset
):
    with test_client.application.app_context():
        user = make_user()
        first = make_dataset(user)
        second = make_dataset(user, doi="10.1234/test2", origin=first)
        assert first.public_id != second.public_id
        assert first.lineage_root_id == first.id
        assert second.lineage_root_id == first.id


def test_the_record_url_of_a_dataset(test_client, make_user, make_dataset):
    from splent_io.splent_feature_dataset.urls import record_url

    with test_client.application.app_context():
        user = make_user()
        published = make_dataset(user)
        draft = make_dataset(user, doi=None, title="Draft")

        assert record_url(published).endswith(f"/records/{published.public_id}/")
        assert record_url(draft) is None


def test_a_concept_doi_leads_to_the_newest_published_version(
    test_client, make_user, make_dataset
):
    from splent_io.splent_feature_dataset.lineage import LineageService

    with test_client.application.app_context():
        user = make_user()
        first = make_dataset(user)
        second = make_dataset(user, doi="10.1234/test2", origin=first)
        make_dataset(user, doi=None, origin=second, title="A draft of v3")
        LineageService().store_concept_doi(second, "10.1234/concept")
        db.session.refresh(first)
        assert (first.concept_pid, second.concept_pid) == ("10.1234/concept",) * 2

    response = test_client.get("/doi/10.1234/concept/")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/doi/10.1234/test2/")
    assert 'rel="latest-version"' in response.headers["Link"]
    assert test_client.get("/doi/10.1234/no-such-concept/").status_code == 404
