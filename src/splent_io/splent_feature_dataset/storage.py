"""Where a dataset's files live on disk.

The app serves them behind an access check, so they live under the product's
protected uploads directory, which production mounts as a volume, in the
layout uvlhub used: <root>/user_<owner>/dataset_<id>/<format>/<path>.

The folder belongs to the dataset: deleting a dataset removes it, a download
zips it, a transfer moves it to the new owner. So this feature owns the
layout, and the features stacked on top (hubfile, which writes the files,
featuremodel, the format writers) build on these helpers instead of building
the path themselves. hubfile hands them on from its own storage module.

The root keeps the name "hubfile" it was given when hubfile owned the
layout, so the files already stored there are found where they are.
"""

import os

from splent_framework.utils.path_utils import protected_uploads_dir

#: The folder under the protected uploads directory that holds every dataset.
STORAGE_FOLDER = "hubfile"


def storage_root() -> str:
    return os.path.join(protected_uploads_dir(), STORAGE_FOLDER)


def dataset_dir(user_id: int, dataset_id: int) -> str:
    """One folder per format inside (uvl, glencoe, dimacs, splot)."""
    return os.path.join(storage_root(), f"user_{user_id}", f"dataset_{dataset_id}")
