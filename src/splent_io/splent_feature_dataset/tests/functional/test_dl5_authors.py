"""DL-5: one author validator for every channel.

The web created a dataset with its authors unchecked, the edit asked
orcid.org about every ORCID on every save (and failed when it was down), and
only the API cleaned the names (A01-11, A05-13). Every channel goes through
AuthorValidator now: names as plain text, the names apart when they are
known, the ORCID checked offline, the same person once, an ORCID linked to an
account crediting that account, and one author at least unless the dataset
is anonymous. Whether orcid.org knows an iD is asked after the commit and
remembered: the edit form warns, and nothing is refused for it. An edit no
longer leaves the authors it replaced behind with no metadata (A10-04), and
the credit keeps its order (``position``).
"""

from unittest.mock import patch

import pytest
from splent_framework.db import db

from splent_io.splent_feature_dataset.models import Author, OrcidCheck

ORCID = "0000-0002-1825-0097"


def _form(upload_id=None, parts=(), **fields):
    form = {"title": "Models", "description": "d", "dataset_type": "draft"}
    if upload_id:
        form.update({"upload_id": upload_id, "upload_parts[]": list(parts)})
    form.update(fields)
    return form


@pytest.fixture
def signed_in(test_client, make_user, login, storage):
    with test_client.application.app_context():
        user_id = make_user().id
    login()
    return user_id


def _user(user_id):
    from splent_io.splent_feature_auth.models import User

    return db.session.get(User, user_id)


def _post_upload(test_client, user_id, stage, **fields):
    with test_client.application.app_context():
        upload_id, parts = stage(_user(user_id))
    return test_client.post("/datasets/upload", data=_form(upload_id, parts, **fields))


def _dataset(response):
    from splent_io.splent_feature_dataset.models import DataSet

    return db.session.get(DataSet, response.get_json()["dataset_id"])


def test_the_upload_checks_its_authors_as_the_api_does(test_client, signed_in, stage):
    response = _post_upload(
        test_client,
        signed_in,
        stage,
        **{
            "authors[0][given_name]": " Ada ",
            "authors[0][family_name]": "Love‮lace",
            "authors[0][orcid]": f"https://orcid.org/{ORCID.lower()}",
            "authors[0][myself]": "1",
        },
    )

    assert response.status_code == 200, response.get_json()
    with test_client.application.app_context():
        [author] = _dataset(response).ds_meta_data.authors
        assert (author.name, author.given_name, author.family_name) == (
            "Lovelace, Ada",
            "Ada",
            "Lovelace",
        )
        assert author.orcid == ORCID
        assert author.user_id == signed_in


@pytest.mark.parametrize(
    "fields, message",
    [
        (
            {
                "authors[0][family_name]": "Ada",
                "authors[0][orcid]": "0000-0002-1825-0098",
            },
            "Invalid ORCID",
        ),
        (
            {"authors[0][given_name]": "Ada", "authors[0][myself]": "1"},
            "needs a family name",
        ),
        ({}, "at least one author"),
    ],
)
def test_the_upload_refuses_what_the_validator_refuses(
    test_client, signed_in, stage, fields, message
):
    from splent_io.splent_feature_dataset.models import DataSet

    response = _post_upload(test_client, signed_in, stage, **fields)

    assert response.status_code == 400
    assert message in response.get_json()["error"]
    with test_client.application.app_context():
        assert DataSet.query.count() == 0


def test_an_anonymous_upload_needs_no_author(test_client, signed_in, stage):
    response = _post_upload(
        test_client, signed_in, stage, dataset_type="zenodo_anonymous"
    )

    assert response.status_code == 200, response.get_json()


def _edit(test_client, dataset_id, authors, **fields):
    form = {"title": "Edited", "description": "d", **fields}
    for index, author in enumerate(authors):
        for key, value in author.items():
            form[f"authors[{index}][{key}]"] = value
    return test_client.post(
        f"/dataset/edit/{dataset_id}",
        data=form,
        headers={"X-Requested-With": "XMLHttpRequest"},
    )


def test_an_edit_replaces_the_authors_and_leaves_none_behind(
    test_client, make_user, make_dataset, login
):
    """The authors an edit took out were left with no metadata, and every
    count of authors counted them (A10-04)."""
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user(), doi=None).id
    login()

    response = _edit(
        test_client,
        dataset_id,
        [
            {"family_name": "Hopper", "given_name": "Grace", "myself": "1"},
            {"family_name": "Turing", "given_name": "Alan"},
        ],
        authors_declared="1",
    )
    again = _edit(
        test_client,
        dataset_id,
        [
            {"family_name": "Turing", "given_name": "Alan"},
            {"family_name": "Hopper", "given_name": "Grace", "myself": "1"},
        ],
        authors_declared="1",
    )

    assert response.status_code == 200, response.get_json()
    assert again.status_code == 200, again.get_json()
    with test_client.application.app_context():
        assert Author.query.count() == 2
        assert Author.query.filter(Author.ds_meta_data_id.is_(None)).count() == 0
        from splent_io.splent_feature_dataset.models import DataSet

        authors = db.session.get(DataSet, dataset_id).ds_meta_data.authors
        assert [(a.name, a.position) for a in authors] == [
            ("Turing, Alan", 0),
            ("Hopper, Grace", 1),
        ]


def test_an_edit_does_not_ask_orcid_org(test_client, make_user, make_dataset, login):
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user(), doi=None).id
    login()

    with patch(
        "splent_io.splent_feature_dataset.authors.urllib_request.urlopen"
    ) as urlopen:
        response = _edit(
            test_client,
            dataset_id,
            [{"family_name": "Lovelace, Ada", "orcid": ORCID, "myself": "1"}],
        )

    assert response.status_code == 200, response.get_json()
    urlopen.assert_not_called()


def _link_orcid(user, orcid):
    """The ORCID identity a sign-in with ORCID leaves on the account."""
    from splent_io.splent_feature_dataset.stacked import optional

    if optional("OrcidService") is None:
        pytest.skip("the product has no orcid to link an iD with")
    identities = pytest.importorskip("splent_io.splent_feature_identities.models")
    db.session.add(
        identities.ExternalIdentity(
            user_id=user.id, provider="orcid", provider_id=orcid
        )
    )
    db.session.commit()


def test_an_orcid_linked_to_an_account_credits_that_account(
    test_client, make_user, make_dataset, login
):
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user(), doi=None).id
        grace = make_user("grace@example.com")
        _link_orcid(grace, "0000-0001-5109-3700")
        grace_id = grace.id
    login()

    response = _edit(
        test_client,
        dataset_id,
        [
            {"family_name": "Lovelace", "given_name": "Ada", "myself": "1"},
            {
                "family_name": "Hopper",
                "given_name": "Grace",
                "orcid": "0000-0001-5109-3700",
            },
        ],
        authors_declared="1",
    )

    assert response.status_code == 200, response.get_json()
    with test_client.application.app_context():
        from splent_io.splent_feature_dataset.models import DataSet

        owner, coauthor = db.session.get(DataSet, dataset_id).ds_meta_data.authors
        assert owner.user_id == db.session.get(DataSet, dataset_id).user_id
        assert coauthor.user_id == grace_id


# ── Whether orcid.org knows an iD, after the commit ─────────────────────────


@pytest.fixture
def orcid_org(test_app, monkeypatch):
    """orcid.org, as the test answers for it: the iDs in ``known`` exist."""
    from splent_io.splent_feature_dataset import authors

    monkeypatch.setitem(
        test_app.config, "DATASET_ORCID_CHECK_URL", "https://pub.orcid.example"
    )
    asked = []
    known = set()

    def found(orcid):
        asked.append(orcid)
        return orcid in known

    monkeypatch.setattr(authors, "orcid_found", found)
    return {"asked": asked, "known": known}


def test_an_orcid_orcid_org_does_not_know_is_kept_and_the_form_warns(
    test_client, make_user, make_dataset, login, orcid_org
):
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user(), doi=None).id
    login()

    response = _edit(
        test_client,
        dataset_id,
        [
            {
                "family_name": "Lovelace, Ada",
                "orcid": "0000-0003-1419-2405",
                "myself": "1",
            }
        ],
    )

    assert response.status_code == 200, response.get_json()
    assert orcid_org["asked"] == ["0000-0003-1419-2405"]
    with test_client.application.app_context():
        check = db.session.get(OrcidCheck, "0000-0003-1419-2405")
        assert check.found is False
    page = test_client.get(f"/dataset/edit/{dataset_id}").data.decode()
    assert '"orcid_unknown": true' in page
    assert "orcid.org does not know this iD" in page


def test_an_orcid_looked_at_lately_is_not_looked_at_again(
    test_client, make_user, make_dataset, login, orcid_org
):
    orcid_org["known"].add(ORCID)
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user(), doi=None).id
    login()

    for title in ("One", "Two"):
        _edit(
            test_client,
            dataset_id,
            [{"family_name": f"Lovelace, {title}", "orcid": ORCID, "myself": "1"}],
        )

    assert orcid_org["asked"] == [ORCID]


def test_an_orcid_orcid_org_cannot_answer_for_refuses_nothing(
    test_client, make_user, make_dataset, login, test_app, monkeypatch
):
    from urllib.error import URLError

    monkeypatch.setitem(
        test_app.config, "DATASET_ORCID_CHECK_URL", "https://pub.orcid.example"
    )
    with test_client.application.app_context():
        dataset_id = make_dataset(make_user(), doi=None).id
    login()

    with patch(
        "splent_io.splent_feature_dataset.authors.urllib_request.urlopen",
        side_effect=URLError("down"),
    ):
        response = _edit(
            test_client,
            dataset_id,
            [{"family_name": "Lovelace, Ada", "orcid": ORCID, "myself": "1"}],
        )

    assert response.status_code == 200, response.get_json()
    with test_client.application.app_context():
        assert db.session.get(OrcidCheck, ORCID).found is None


def test_the_metadata_names_a_person_by_the_names_apart(
    test_client, make_user, make_dataset, cites
):
    """JSON-LD's givenName and familyName, DataCite's: after the keys they
    always had (additive). citation writes them (CT-1)."""
    with test_client.application.app_context():
        dataset = make_dataset(make_user(), doi="10.1234/names")
        [author] = dataset.ds_meta_data.authors
        author.name, author.given_name, author.family_name = (
            "Lovelace, Ada",
            "Ada",
            "Lovelace",
        )
        db.session.commit()

    json_ld = test_client.get(
        "/doi/10.1234/names/", headers={"Accept": "application/ld+json"}
    ).get_json(force=True)
    datacite = test_client.get(
        "/doi/10.1234/names/",
        headers={"Accept": "application/vnd.datacite.datacite+json"},
    ).get_json(force=True)

    [person] = json_ld["creator"]
    assert (person["name"], person["givenName"], person["familyName"]) == (
        "Lovelace, Ada",
        "Ada",
        "Lovelace",
    )
    [creator] = datacite["data"]["attributes"]["creators"]
    assert (creator["givenName"], creator["familyName"]) == ("Ada", "Lovelace")
