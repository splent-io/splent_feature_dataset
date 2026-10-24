"""Which files are UVL models, for the REST API v1 only. Deprecated.

The uvl feature answers it for every other place (its artifact.is_uvl,
which follows UVL_EXTENSIONS), since H4 took the UVL layer out of dataset.
Two things still need this copy: the API v1, which is UVL-shaped by its
contract (uvl_content, a model named after the title) and leaves this
feature with dataset_api (H7), and hubfile 0.5.0, which imports it as it
loads, so a product can pin this release before hubfile 0.6.0. It goes with
the API.
"""

import os

UVL_EXTENSION = ".uvl"


def is_uvl(name) -> bool:
    """Whether ``name`` (a file name or a path) is a UVL model, whatever the
    case of its extension."""
    if not isinstance(name, str):
        return False
    return os.path.basename(name).lower().endswith(UVL_EXTENSION)
