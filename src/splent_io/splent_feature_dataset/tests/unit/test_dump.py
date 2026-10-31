"""The ZIP of every public dataset grows by adding (dump.py): a published
version's files never change, so a publication appends that version, and
only a withdrawal rebuilds it."""

import json
import os
import zipfile
from types import SimpleNamespace

import pytest

from splent_io.splent_feature_dataset import dump


class Store:
    """Stands in for hubfile's storage: each dataset has two files."""

    def __init__(self):
        self.written = []

    @staticmethod
    def original_formats():
        return ["uvl"]

    def write_archive(self, archive, dataset, formats=None, prefix=""):
        self.written.append(dataset.id)
        for name in ("a.uvl", "b.uvl"):
            archive.writestr(f"{prefix}uvl/{name}", f"model {dataset.id} {name}")
        return 2


@pytest.fixture
def hub(test_app, tmp_path, monkeypatch):
    monkeypatch.setenv("SPLENT_STORAGE_DIR", str(tmp_path / "storage"))
    public = []
    store = Store()
    monkeypatch.setattr(dump, "_public_versions", lambda: list(public))
    from splent_io.splent_feature_dataset import downloads

    monkeypatch.setattr(downloads, "storage", lambda: store)
    with test_app.app_context():
        yield SimpleNamespace(public=public, store=store, tmp=tmp_path)


def _zip(hub):
    path = hub.tmp / "storage" / "dataset" / "public" / "dump" / dump.ZIP
    with zipfile.ZipFile(path) as archive:
        return sorted(archive.namelist())


def _about(hub):
    path = hub.tmp / "storage" / "dataset" / "public" / "dump" / dump.ABOUT
    return json.loads(path.read_text())


def test_a_publication_appends_only_that_version(hub):
    hub.public.extend([SimpleNamespace(id=1), SimpleNamespace(id=2)])
    dump.update_dump()
    assert hub.store.written == [1, 2]

    hub.public.append(SimpleNamespace(id=7))
    dump.update_dump()

    assert hub.store.written == [1, 2, 7]
    assert len(_zip(hub)) == 6 and "dataset_7/uvl/a.uvl" in _zip(hub)
    assert _about(hub)["ids"] == [1, 2, 7] and _about(hub)["files"] == 6


def test_nothing_new_writes_nothing(hub):
    hub.public.append(SimpleNamespace(id=1))
    dump.update_dump()
    before = os.path.getmtime(
        hub.tmp / "storage" / "dataset" / "public" / "dump" / dump.ZIP
    )

    dump.update_dump()

    assert hub.store.written == [1]
    assert (
        os.path.getmtime(hub.tmp / "storage" / "dataset" / "public" / "dump" / dump.ZIP)
        == before
    )


def test_a_withdrawal_rebuilds_without_it(hub):
    hub.public.extend([SimpleNamespace(id=1), SimpleNamespace(id=2)])
    dump.update_dump()
    hub.public.pop(0)  # version 1 withdrawn

    dump.update_dump()

    assert _zip(hub) == ["dataset_2/uvl/a.uvl", "dataset_2/uvl/b.uvl"]
    assert _about(hub)["ids"] == [2]


def test_a_zip_that_does_not_say_what_it_holds_is_built_whole(hub):
    hub.public.append(SimpleNamespace(id=1))
    folder = hub.tmp / "storage" / "dataset" / "public" / "dump"
    folder.mkdir(parents=True)
    with zipfile.ZipFile(folder / dump.ZIP, "w") as archive:
        archive.writestr("dataset_1/uvl/a.uvl", "old")
    (folder / dump.ABOUT).write_text(json.dumps({"built_at": "2026-10-01T00:00:00"}))

    dump.update_dump()

    assert _zip(hub) == ["dataset_1/uvl/a.uvl", "dataset_1/uvl/b.uvl"]
    info = dump.info()
    assert info["datasets"] == 1 and info["files"] == 2
    assert info["url"] == "/files/dataset/dump/all_datasets.zip"


def test_the_address_of_before_sends_to_the_zip_or_says_when_to_ask_again(
    test_client, hub, monkeypatch
):
    asked = []
    monkeypatch.setattr(dump, "ask_for_an_update", lambda: asked.append(True))

    waiting = test_client.get("/datasets/download/all")
    assert waiting.status_code == 503 and waiting.headers["Retry-After"] == "60"
    assert asked == [True]

    hub.public.append(SimpleNamespace(id=1))
    dump.update_dump()
    ready = test_client.get("/datasets/download/all")
    assert ready.status_code == 302
    assert ready.headers["Location"].endswith("/files/dataset/dump/all_datasets.zip")
