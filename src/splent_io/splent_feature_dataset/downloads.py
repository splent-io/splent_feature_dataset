"""The formats a dataset is downloaded in, as its menus name them.

The formats are the folders of a dataset's archive, hubfile's: those of the
file types the hub takes and what is derived from them (StorageService
.archive_formats, through DataSetService.available_download_formats). Their
names are the features' that register them, here (register_format_label):
uvl names "uvl" UVL and its derived formats Glencoe, DIMACS and SPLOT. A
format nobody names is called by its folder.
"""

_labels: dict[str, str] = {}


def register_format_label(name: str, label: str) -> None:
    """Call the format ``name`` (a folder of the archive) ``label`` in the
    download menus."""
    _labels[name] = label


def format_label(name: str) -> str:
    return _labels.get(name) or name.replace("_", " ").capitalize()


def download_formats() -> list[tuple[str, str]]:
    """The formats a dataset may be downloaded in, with their names, in the
    order of the archive's folders."""
    from splent_io.splent_feature_dataset.services import DataSetService

    return [
        (name, format_label(name))
        for name in DataSetService().available_download_formats()
    ]
