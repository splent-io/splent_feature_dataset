"""Where a dataset's files live, which this feature owns (storage.py).

The layout is the one hubfile wrote while it owned it, root folder name
included, so the files already stored are found where they are.
"""

import os


def test_the_root_is_the_hubfile_folder_of_the_protected_uploads(tmp_path, monkeypatch):
    from splent_io.splent_feature_dataset import storage

    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path))

    assert storage.storage_root() == os.path.join(str(tmp_path), "hubfile")


def test_a_dataset_has_a_folder_per_owner_and_dataset(tmp_path, monkeypatch):
    from splent_io.splent_feature_dataset import storage
    from splent_io.splent_feature_dataset.services import dataset_storage_dir

    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", str(tmp_path))
    expected = os.path.join(str(tmp_path), "hubfile", "user_7", "dataset_9")

    assert storage.dataset_dir(7, 9) == expected
    assert dataset_storage_dir(7, 9) == expected
