"""What the dataset services refuse with.

Here, and not in services.py, so the lifecycle (lifecycle.py) and the access
policy (access.py) raise them without importing the services. services.py
names them too, which is where the routes and the features stacked on top
have always taken them from.
"""


class DatasetMetadataValidationError(Exception):
    pass


class DatasetMetadataUpdateError(Exception):
    pass


class DatasetOwnershipError(Exception):
    """Raised when a dataset (or its lineage) cannot change owner."""


class DatasetStateError(DatasetMetadataValidationError):
    """A move the lifecycle does not allow (DL-1): publishing a dataset that
    is already published, editing one that was withdrawn, naming the authors
    of an anonymous draft unasked. The routes answer it as the 400 of any
    other refused change."""
