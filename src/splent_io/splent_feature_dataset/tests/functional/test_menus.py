"""The Datasets section of the menu registry.

The section was a hook that drew its own sidebar markup into
layout.authenticated_sidebar, for the one shell that drew that slot.
dataset now registers a section of its own and its two entries, and the
shell draws them like any other.
"""

import pytest
from flask_login import login_user
from splent_framework.db import db
from splent_framework.hooks.template_hooks import get_template_hooks
from splent_framework.nav import menu_registry
from splent_framework.nav.menu_registry import (
    get_menu_items,
    get_menu_sections,
    menu_sections,
)

from splent_io.splent_feature_auth.models import User

PACKAGE = "splent_io.splent_feature_dataset"


@pytest.fixture
def own_menus(test_app, monkeypatch, no_access_policies):
    """The registry's verdict alone: no product hide or order, no policy."""
    monkeypatch.setitem(test_app.config, menu_registry.LAYOUT_MENU_CONFIG, {})


def _sections(test_client, path="/", user_id=None):
    """menu_sections() for PATH, as an account or as a visitor."""
    with test_client.application.test_request_context(path):
        if user_id:
            login_user(db.session.get(User, user_id))
        return {section["key"]: section for section in menu_sections()}


def _account(test_client, make_user):
    with test_client.application.app_context():
        return make_user().id


def test_the_section_and_its_entries_are_registered(test_app):
    sections = {section.key: section for section in get_menu_sections()}
    items = {item.key: item for item in get_menu_items()}

    assert sections["datasets"].order == 110
    assert sections["datasets"].audience == menu_registry.SIGNED_IN
    assert str(sections["datasets"].label) == "Datasets"
    assert items["dataset_upload"].section == "datasets"
    assert items["dataset_upload"].endpoint == "dataset.create_dataset"
    assert items["dataset_upload"].icon == "upload"
    assert items["dataset_upload"].order == 10
    assert items["dataset_list"].section == "datasets"
    assert items["dataset_list"].endpoint == "dataset.list_dataset"
    assert items["dataset_list"].icon == "folder"
    assert items["dataset_list"].order == 20


def test_the_section_follows_the_main_one(test_app):
    keys = [section.key for section in get_menu_sections()]

    assert keys.index("main") < keys.index("datasets") < keys.index("admin")


def test_a_visitor_sees_no_datasets_section(test_client, own_menus):
    assert "datasets" not in _sections(test_client)


def test_an_account_sees_the_upload_and_its_datasets(test_client, make_user, own_menus):
    section = _sections(test_client, user_id=_account(test_client, make_user))[
        "datasets"
    ]

    assert section["label"] == "Datasets"
    entries = [(entry["key"], entry["url"]) for entry in section["entries"]]
    assert entries == [
        ("dataset_upload", "/datasets/upload"),
        ("dataset_list", "/datasets/list"),
    ]


@pytest.mark.parametrize(
    "path, current",
    [
        ("/datasets/upload", "dataset_upload"),
        ("/dataset/import", "dataset_upload"),
        ("/datasets/list", "dataset_list"),
        ("/dataset/edit/1", "dataset_list"),
    ],
)
def test_the_entry_of_the_page_is_current(
    test_client, make_user, own_menus, path, current
):
    section = _sections(test_client, path, _account(test_client, make_user))["datasets"]

    active = [entry["key"] for entry in section["entries"] if entry["active"]]
    assert active == [current]


def test_the_feature_fills_no_sidebar_slot(test_app):
    # The entries are the registry's alone. A hook as well would show them
    # twice in a shell that drew the slot and the registry, and only
    # uvlhub's shell drew this slot.
    for slot in ("layout.authenticated_sidebar", "layout.sidebar.authenticated.items"):
        modules = {hook.__module__ for hook in get_template_hooks(slot)}
        assert not any(name.startswith(PACKAGE) for name in modules), slot
