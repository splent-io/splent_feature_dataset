"""Signals for splent_feature_dataset.

Sent once per new visitor (the cookie decides, as in uvlhub), so whoever
counts them, statistics in uvlhub, needs no import of this feature and this
feature needs none of it.
"""

from splent_framework.signals.signal_utils import define_signal

dataset_viewed = define_signal("dataset-viewed", "splent_feature_dataset")
dataset_downloaded = define_signal("dataset-downloaded", "splent_feature_dataset")

# The life of a dataset, for whoever mirrors it (search, statistics):
# published once it has a DOI, updated when its metadata changes, deleted
# with dataset_id/user_id (the row is gone by then).
dataset_published = define_signal("dataset-published", "splent_feature_dataset")
dataset_updated = define_signal("dataset-updated", "splent_feature_dataset")
dataset_deleted = define_signal("dataset-deleted", "splent_feature_dataset")
