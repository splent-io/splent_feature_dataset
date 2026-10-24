"""The datasets the home page puts first: DATASET_HOME_ORDER (01 §5.5).

- ``newest``: the public datasets, the newest first;
- ``items``: those that hold the most items, the count the file type that
  counts them keeps on the dataset (feature_model_count: uvl's UVL models),
  then the newest;
- ``rating``: the best rated, which the rating feature registers here
  (register_home_order), since the votes are its.

The parameter has uvl = true: the SPL's model holds a node per order, and
the one a product chooses is selected, so home_most_rated => rating keeps a
product from choosing an order no feature of it provides. One that does
anyway gets the newest, with a warning.
"""

import logging

from flask import current_app

logger = logging.getLogger(__name__)

#: How many datasets the home section shows.
HOME_SIZE = 5

_orders: dict = {}


def register_home_order(key: str, datasets) -> None:
    """``datasets(limit)`` answers the public datasets the order ``key``
    puts first. Registered from init_feature, once per app."""
    _orders[key] = datasets


def _newest(limit):
    from splent_io.splent_feature_dataset.repositories import DataSetRepository

    return DataSetRepository().newest(limit)


def _most_items(limit):
    from splent_io.splent_feature_dataset.repositories import DataSetRepository

    return DataSetRepository().most_items(limit)


#: The orders this feature provides itself.
BUILT_IN = {"newest": _newest, "items": _most_items}


def home_datasets(limit: int = HOME_SIZE) -> list:
    """The datasets of the home section, in the product's order."""
    order = current_app.config.get("DATASET_HOME_ORDER") or "newest"
    datasets = _orders.get(order) or BUILT_IN.get(order)
    if datasets is None:
        logger.warning(
            "DATASET_HOME_ORDER is %r, which no feature of this product "
            "provides, so the home page shows the newest datasets",
            order,
        )
        datasets = _newest
    return datasets(limit)
