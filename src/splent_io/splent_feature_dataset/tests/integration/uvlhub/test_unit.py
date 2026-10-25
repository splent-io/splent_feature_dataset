import importlib.util
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import pytest
import pytz
from werkzeug.datastructures import MultiDict

from splent_io.splent_feature_dataset import api_export, downloads
from splent_io.splent_feature_dataset import routes_api as dataset_routes_api
from splent_io.splent_feature_dataset.authors import (
    MAX_API_AUTHORS,
    AuthorValidator,
    authors_from_request,
    check_orcid,
    normalize_orcid,
    orcid_found,
)
from splent_io.splent_feature_dataset.editing import DatasetCommands
from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError
from splent_io.splent_feature_dataset.models import DataSet, DSMetaData

pytestmark = pytest.mark.unit


def _dataset_for_type(doi=None, anonymous=False):
    # Published once it has its identifier (DataSet.is_synchronized).
    return SimpleNamespace(
        ds_meta_data=SimpleNamespace(dataset_doi=doi, dataset_anonymous=anonymous),
        is_synchronized=lambda: bool(doi),
    )


def test_current_dataset_type_is_draft_without_doi():
    assert DatasetCommands._current_type(_dataset_for_type(doi=None)) == "draft"


def test_current_dataset_type_is_zenodo_with_doi():
    assert (
        DatasetCommands._current_type(_dataset_for_type(doi="10.5072/zenodo.1"))
        == "zenodo"
    )


def test_current_dataset_type_is_anonymous_when_flagged():
    ds = _dataset_for_type(doi="10.5072/zenodo.1", anonymous=True)
    assert DatasetCommands._current_type(ds) == "zenodo_anonymous"


# --- Who may delete a dataset (is_deletable / can_be_deleted_by) ----------
#
# A draft can be deleted whatever its age, a published dataset never: there
# was a 30-day window for both, which left the DOI of a deleted published
# dataset leading nowhere (DL-2).


def test_is_deletable_true_within_window():
    dataset = DataSet()
    dataset.created_at = datetime.now(pytz.utc) - timedelta(days=5)
    assert dataset.is_deletable() is True


def test_is_deletable_false_once_published():
    dataset = DataSet()
    dataset.created_at = datetime.now(pytz.utc) - timedelta(days=5)
    dataset.ds_meta_data = DSMetaData(title="t", description="d", dataset_doi="10.1/x")
    assert dataset.is_deletable() is False


def test_is_deletable_true_for_an_old_draft():
    dataset = DataSet()
    dataset.created_at = datetime.now(pytz.utc) - timedelta(days=45)
    assert dataset.is_deletable() is True


def test_is_deletable_handles_naive_datetime():
    # MariaDB returns naive datetimes for DateTime columns; is_deletable must
    # not blow up comparing a naive value against an aware "now".
    dataset = DataSet()
    dataset.created_at = datetime.now() - timedelta(days=5)
    assert dataset.is_deletable() is True


def test_can_be_deleted_by_owner_within_window():
    dataset = DataSet()
    dataset.user_id = 1
    dataset.created_at = datetime.now(pytz.utc) - timedelta(days=5)
    owner = SimpleNamespace(id=1, is_authenticated=True)
    assert dataset.can_be_deleted_by(owner) is True


def test_can_be_deleted_by_rejects_non_owner():
    dataset = DataSet()
    dataset.user_id = 1
    dataset.created_at = datetime.now(pytz.utc) - timedelta(days=5)
    other_user = SimpleNamespace(id=2, is_authenticated=True)
    assert dataset.can_be_deleted_by(other_user) is False


def test_can_be_deleted_by_rejects_owner_once_published():
    dataset = DataSet()
    dataset.user_id = 1
    dataset.created_at = datetime.now(pytz.utc) - timedelta(days=5)
    dataset.ds_meta_data = DSMetaData(title="t", description="d", dataset_doi="10.1/x")
    owner = SimpleNamespace(id=1, is_authenticated=True)
    assert dataset.can_be_deleted_by(owner) is False


def test_can_be_deleted_by_rejects_unauthenticated_user():
    dataset = DataSet()
    dataset.user_id = 1
    dataset.created_at = datetime.now(pytz.utc) - timedelta(days=5)
    anon = SimpleNamespace(id=1, is_authenticated=False)
    assert dataset.can_be_deleted_by(anon) is False


def test_can_be_deleted_by_rejects_none_user():
    dataset = DataSet()
    dataset.user_id = 1
    dataset.created_at = datetime.now(pytz.utc) - timedelta(days=5)
    assert dataset.can_be_deleted_by(None) is False


def test_validate_orcid_invalid_format():
    with pytest.raises(DatasetMetadataValidationError, match="Invalid ORCID format"):
        check_orcid("12345")


def test_validate_orcid_invalid_checksum():
    # Offline: nothing asks orcid.org on the way in (DL-5).
    with patch(
        "splent_io.splent_feature_dataset.authors.urllib_request.urlopen"
    ) as mock_urlopen:
        with pytest.raises(
            DatasetMetadataValidationError, match="Invalid ORCID checksum"
        ):
            check_orcid("0000-0002-1825-0096")
        mock_urlopen.assert_not_called()


def test_validate_orcid_not_found():
    """Whether orcid.org knows an iD is asked after the commit, and its
    "not found" is an answer, never a refusal (DL-5)."""
    from flask import Flask

    app = Flask(__name__)
    app.config["DATASET_ORCID_CHECK_URL"] = "https://pub.orcid.org/v3.0"
    with (
        app.app_context(),
        patch(
            "splent_io.splent_feature_dataset.authors.urllib_request.urlopen",
            side_effect=HTTPError(
                url="", code=404, msg="Not Found", hdrs=None, fp=None
            ),
        ),
    ):
        assert check_orcid("0000-0002-1825-0097") == "0000-0002-1825-0097"
        assert orcid_found("0000-0002-1825-0097") is False


def test_resolve_download_formats_defaults_to_all_available():
    assert downloads.resolve_formats(None) == list(downloads.available_formats())


def test_resolve_download_formats_rejects_invalid_formats():
    with pytest.raises(ValueError, match="Invalid format"):
        downloads.resolve_formats(["uvl", "invalid_format"])


def test_resolve_download_formats_rejects_empty_selection():
    with patch.object(downloads, "available_formats", return_value=["uvl"]):
        with pytest.raises(ValueError, match="No download formats selected"):
            downloads.resolve_formats(["   "])


def test_zip_from_storage_asks_the_storage_for_the_selected_formats(tmp_path):
    """The ZIP is the storage's archive of the dataset (hubfile's, by key),
    with the formats asked for in their canonical order."""
    dataset = MagicMock(id=99)
    storage = MagicMock()
    storage.archive_formats.return_value = ["uvl", "glencoe", "dimacs", "splot"]
    storage.temporary_file.return_value = str(tmp_path / "dataset_99.zip")
    asked = []

    def write_archive(archive, archived, formats, prefix=""):
        asked.append((archived, formats))
        archive.writestr("uvl/model.uvl", "uvl")
        return 1

    storage.write_archive.side_effect = write_archive
    with patch.object(downloads, "storage", return_value=storage):
        zip_path = downloads.zip_of(dataset, formats=["dimacs", "uvl"])
        with pytest.raises(ValueError, match="Invalid format"):
            downloads.zip_of(dataset, formats=["pdf"])

    assert asked == [(dataset, ["uvl", "dimacs"])]
    with zipfile.ZipFile(zip_path, "r") as zipf:
        assert zipf.namelist() == ["uvl/model.uvl"]


# --- The authors, one validator for every channel (DL-5) ----------------

NO_NAMES = {"given_name": None, "family_name": None, "user_id": None}


def test_normalize_authors_returns_empty_list_for_none():
    assert AuthorValidator().clean(None) == []


def test_normalize_authors_cleans_and_keeps_every_field():
    # Outside an app nothing is linked to an account: the validator reads
    # orcid's identities only inside one.
    authors = AuthorValidator().clean(
        [
            {
                "name": "  Lovelace, Ada ",
                "affiliation": " Analytical Engine ",
                "orcid": "0000-0002-1825-0097",
            }
        ]
    )

    assert authors == [
        {
            "name": "Lovelace, Ada",
            "given_name": "Ada",
            "family_name": "Lovelace",
            "affiliation": "Analytical Engine",
            "orcid": "0000-0002-1825-0097",
            "user_id": None,
        }
    ]


def test_the_names_apart_make_the_credit():
    [author] = AuthorValidator().clean(
        [{"given_name": " Ada ", "family_name": "Lovelace"}]
    )

    assert (author["name"], author["given_name"], author["family_name"]) == (
        "Lovelace, Ada",
        "Ada",
        "Lovelace",
    )


@pytest.mark.parametrize(
    "name", ["Ada Lovelace", "The Analytical Engine Society", "A, B, C"]
)
def test_a_credit_written_otherwise_is_kept_whole(name):
    [author] = AuthorValidator().clean([{"family_name": name}])

    assert (author["name"], author["given_name"], author["family_name"]) == (
        name,
        None,
        None,
    )


def test_a_given_name_alone_is_refused():
    with pytest.raises(DatasetMetadataValidationError, match="needs a family name"):
        AuthorValidator().clean([{"given_name": "Ada"}])


def test_a_dataset_that_names_its_authors_names_one_at_least():
    with pytest.raises(DatasetMetadataValidationError, match="at least one author"):
        AuthorValidator().clean([], required=True)


def test_normalize_authors_accepts_orcid_urls():
    authors = AuthorValidator().clean(
        [{"name": "Ada", "orcid": "https://orcid.org/0000-0002-1825-0097"}]
    )

    assert authors[0]["orcid"] == "0000-0002-1825-0097"
    assert authors[0]["affiliation"] == ""


def test_normalize_authors_strips_control_and_bidi_characters():
    # A right-to-left override in a name renders as something else entirely on
    # the Zenodo record and on the dataset page, and newlines or tabs split a
    # one-line credit. Neither may survive into a permanent public record.
    authors = AuthorValidator().clean(
        [{"name": "Bad‮Name\nwith newline\tand tab", "affiliation": "Uni​versity"}]
    )

    assert authors[0]["name"] == "BadName with newline and tab"
    assert authors[0]["affiliation"] == "University"


def test_normalize_authors_rejects_a_name_made_only_of_control_characters():
    with pytest.raises(DatasetMetadataValidationError, match="must have a name"):
        AuthorValidator().clean([{"name": "‮​"}])


def test_normalize_authors_validates_orcid_offline():
    # No call to orcid.org: a publication must not depend on that service.
    with patch(
        "splent_io.splent_feature_dataset.authors.urllib_request.urlopen"
    ) as mock_urlopen:
        with pytest.raises(DatasetMetadataValidationError, match="Invalid ORCID"):
            AuthorValidator().clean([{"name": "Ada", "orcid": "0000-0002-1825-0096"}])
        mock_urlopen.assert_not_called()


def test_normalize_authors_requires_a_name():
    with pytest.raises(DatasetMetadataValidationError, match="must have a name"):
        AuthorValidator().clean([{"affiliation": "Uni"}])


def test_normalize_authors_rejects_a_non_list_payload():
    with pytest.raises(DatasetMetadataValidationError, match="list of author objects"):
        AuthorValidator().clean({"name": "Ada"})


def test_normalize_authors_rejects_duplicate_orcid():
    with pytest.raises(DatasetMetadataValidationError, match="Duplicate author"):
        AuthorValidator().clean(
            [
                {"name": "Ada", "orcid": "0000-0002-1825-0097"},
                {"name": "Ada Lovelace", "orcid": "0000-0002-1825-0097"},
            ]
        )


def test_normalize_authors_rejects_duplicate_name_and_affiliation():
    with pytest.raises(
        DatasetMetadataValidationError, match="same name and affiliation"
    ):
        AuthorValidator().clean(
            [
                {"name": "Ada", "affiliation": "Uni"},
                {"name": " ada ", "affiliation": "uni"},
            ]
        )


def test_normalize_authors_rejects_too_many_authors():
    with pytest.raises(DatasetMetadataValidationError, match="Too many authors"):
        AuthorValidator(MAX_API_AUTHORS).clean(
            [{"name": f"Author {index}"} for index in range(26)]
        )


def test_normalize_authors_rejects_an_oversized_name():
    with pytest.raises(DatasetMetadataValidationError, match="name is too long"):
        AuthorValidator().clean([{"name": "a" * 121}])


def test_extract_authors_from_request_prefers_the_json_body():
    authors = authors_from_request({"authors": [{"name": "Ada"}]}, MultiDict())

    assert authors[0]["name"] == "Ada"


def test_extract_authors_from_request_reads_a_json_form_field():
    form_data = MultiDict([("authors", '[{"name": "Ada", "affiliation": "Uni"}]')])

    authors = AuthorValidator().clean(authors_from_request(None, form_data))

    assert authors == [{"name": "Ada", "affiliation": "Uni", "orcid": "", **NO_NAMES}]


def test_extract_authors_from_request_rejects_a_malformed_json_form_field():
    with pytest.raises(DatasetMetadataValidationError, match="JSON array"):
        authors_from_request(None, MultiDict([("authors", "not json")]))


def test_extract_authors_from_request_reads_indexed_form_fields():
    form_data = MultiDict(
        [("authors[0][name]", "Ada"), ("authors[0][affiliation]", "Uni")]
    )

    authors = AuthorValidator().clean(authors_from_request(None, form_data))

    assert authors == [{"name": "Ada", "affiliation": "Uni", "orcid": "", **NO_NAMES}]


def test_extract_authors_from_request_returns_none_without_author_data():
    assert authors_from_request({"title": "t"}, MultiDict()) is None


@pytest.mark.parametrize(
    "value", [12345, 1.5, True, ["0000-0002-1825-0097"], {"orcid": "x"}]
)
def test_normalize_orcid_rejects_a_non_string_instead_of_crashing(value):
    # JSON puts no constraint on the type of this field. (value or "").strip()
    # raised AttributeError on every one of these, and the upload route only
    # catches DatasetMetadataValidationError, so the request came back a 500.
    with pytest.raises(DatasetMetadataValidationError, match="text value"):
        normalize_orcid(value)


def test_normalize_orcid_still_accepts_none_and_strings():
    assert normalize_orcid(None) == ""
    assert normalize_orcid("  ") == ""
    assert (
        normalize_orcid("https://orcid.org/0000-0002-1825-0097")
        == "0000-0002-1825-0097"
    )


@pytest.mark.parametrize(
    "value", [12345, 1.5, True, ["0000-0002-1825-0097"], {"orcid": "x"}]
)
def test_normalize_authors_rejects_a_non_string_orcid(value):
    with pytest.raises(
        DatasetMetadataValidationError, match="Invalid ORCID for author"
    ):
        AuthorValidator().clean([{"name": "A", "orcid": value}])


# --- Version lineage payloads --------------------------------------------


def _version(
    dataset_id,
    version,
    doi,
    concept_doi=None,
    created_at=datetime(2026, 7, 1, 10, 0, 0),
):
    return SimpleNamespace(
        id=dataset_id,
        dataset_version=version,
        created_at=created_at,
        ds_meta_data=SimpleNamespace(dataset_doi=doi, dataset_concept_doi=concept_doi),
    )


def test_api_lineage_payload_marks_only_the_newest_version_as_latest():
    lineage = [
        _version(1, 1, "10.5072/zenodo.1", concept_doi="10.5072/zenodo.0"),
        _version(2, 2, "10.5072/zenodo.2", concept_doi="10.5072/zenodo.0"),
    ]

    payload = api_export.lineage_payload(lineage)

    assert payload["concept_doi"] == "10.5072/zenodo.0"
    assert payload["total_versions"] == 2
    assert payload["latest"] == {
        "dataset_id": 2,
        "version": 2,
        "doi": "10.5072/zenodo.2",
    }
    assert [entry["is_latest"] for entry in payload["versions"]] == [False, True]


def test_api_lineage_payload_borrows_the_concept_doi_from_any_version():
    # Versions published before the concept DOI was stored keep a null column;
    # a newer sibling answers for the whole lineage.
    lineage = [
        _version(1, 1, "10.5072/zenodo.1"),
        _version(2, 2, "10.5072/zenodo.2", "10.5072/zenodo.0"),
    ]

    assert api_export.lineage_payload(lineage)["concept_doi"] == "10.5072/zenodo.0"


def test_api_version_entry_has_no_publication_date_without_doi():
    entry = api_export.version_entry(_version(3, 1, None), latest_id=3)

    assert entry["publication_date"] is None
    assert entry["created_at"] == "2026-07-01T10:00:00"
    assert entry["is_latest"] is True


def test_api_latest_of_skips_a_version_that_was_never_published():
    # A clone whose Zenodo publication failed sits at the end of the lineage
    # with no DOI. Advertising it as the newest record would send clients at
    # something that does not exist on Zenodo.
    lineage = [_version(1, 1, "10.5072/zenodo.1"), _version(2, 2, None)]

    payload = api_export.lineage_payload(lineage)

    assert payload["latest"] == {
        "dataset_id": 1,
        "version": 1,
        "doi": "10.5072/zenodo.1",
    }
    assert [entry["is_latest"] for entry in payload["versions"]] == [True, False]


def test_api_latest_of_falls_back_to_the_newest_when_nothing_is_published():
    lineage = [_version(1, 1, None), _version(2, 2, None)]

    assert api_export.latest_of(lineage).id == 2


# --- Transfer target parsing ---------------------------------------------


def test_parse_strict_int_accepts_whole_numbers_in_both_shapes():
    assert dataset_routes_api._parse_strict_int(7) == 7
    assert dataset_routes_api._parse_strict_int("7") == 7
    assert dataset_routes_api._parse_strict_int(" -7 ") == -7


@pytest.mark.parametrize(
    "value", [True, False, 1.9, 1.0, "1.9", "", "  ", "seven", None, [1], {"id": 1}]
)
def test_parse_strict_int_rejects_anything_that_is_not_a_whole_number(value):
    # int(True) is 1 and int(1.9) is 1: a permissive cast would offer the
    # dataset to whichever account holds that id instead of failing.
    assert dataset_routes_api._parse_strict_int(value) is None


# --- Migrations ----------------------------------------------------------


def _load_migration(module_name):
    path = (
        Path(__file__).resolve().parents[4]
        / "migrations"
        / "versions"
        / f"{module_name}.py"
    )
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
