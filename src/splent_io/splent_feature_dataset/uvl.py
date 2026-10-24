"""Which files are UVL models.

One answer for every place that asks: the upload, the import by URL, the
API, a replaced file and a new version here, and hubfile, featuremodel and
flamapy on top. They asked with endswith(".uvl") each, some lowering the
name first and some not, so a model called Model.UVL passed the new-version
check and was then skipped by featuremodel, and the new version reached
Zenodo with no file in it (DL-4, UV-2).

This is the UVL layer's, and leaves dataset with the rest of it when the
uvl feature takes it over (H4).
"""

import os

UVL_EXTENSION = ".uvl"


def is_uvl(name) -> bool:
    """Whether ``name`` (a file name or a path) is a UVL model, whatever the
    case of its extension."""
    if not isinstance(name, str):
        return False
    return os.path.basename(name).lower().endswith(UVL_EXTENSION)
