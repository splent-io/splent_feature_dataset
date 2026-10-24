"""The publish step of My datasets with several providers (the or-group
publicacion of the OpenHubs model): the dialog names the default and offers
the others, and a draft is published through the one chosen."""

import pytest

from splent_io.splent_feature_dataset.publication import register_deposition_provider
from splent_io.splent_feature_dataset.tests.providers import FakeProvider


class OtherProvider(FakeProvider):
    name = "other"
    label = "Other place"


@pytest.fixture
def two_providers(test_client, provider):
    register_deposition_provider(test_client.application, OtherProvider)
    return provider


def test_the_dialog_offers_each_provider_the_default_first(
    test_client, make_user, make_dataset, login, two_providers
):
    with test_client.application.app_context():
        make_dataset(make_user(), doi=None)
    login()

    body = test_client.get("/datasets/list").data.decode()

    assert "Confirm sync to Fake and make public" in body
    options = body[body.index('id="syncProvider"') :].split("</select>")[0]
    assert options.index('value="fake" selected') < options.index('value="other"')


def test_a_draft_is_published_through_the_provider_chosen(
    test_client, make_user, make_dataset, store_file, login, two_providers
):
    from splent_io.splent_feature_dataset.models import DataSet

    with test_client.application.app_context():
        draft = make_dataset(make_user(), doi=None)
        store_file(draft)
        draft_id = draft.id
    login()

    response = test_client.post(
        f"/datasets/sync/{draft_id}", data={"confirm": "1", "provider": "other"}
    )

    assert response.status_code == 200
    with test_client.application.app_context():
        assert DataSet.query.get(draft_id).provider == "other"


def test_one_provider_is_no_choice(
    test_client, make_user, make_dataset, login, provider, monkeypatch
):
    from splent_io.splent_feature_dataset.publication import EXTENSION

    # The fake alone, whatever else the app installs and sets up.
    monkeypatch.setitem(
        test_client.application.extensions, EXTENSION, {"fake": "FakeProvider"}
    )
    with test_client.application.app_context():
        make_dataset(make_user(), doi=None)
    login()

    body = test_client.get("/datasets/list").data.decode()

    assert 'id="syncProvider"' not in body
