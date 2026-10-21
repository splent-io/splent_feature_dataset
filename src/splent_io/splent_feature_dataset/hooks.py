"""Template hooks for splent_feature_dataset.

What this feature adds to the pages other features draw, through their
slots:

- the "Datasets" section of the signed-in sidebar,
- the "Download all" button of the header,
- the top datasets on the home page (home.section, first of the sections,
  since a repository's home is about what it holds; nothing at all while
  there is no dataset),
- the QR dialog of the DOI pills and assets/js/layout.js, which opens it,
  copies a DOI and drives the format menus (layout.scripts),
- assets/css/dataset.css, for the app shell, which does not render the
  asset registry (layout.head.css). The public shell loads it from the
  registry (see __init__.py). It holds the looks of the DOI pill, the QR
  dialog and most of the home section. The section still takes its frame
  from classes of the shells, the container, section and section-title
  every home section has, which the public shell styles, and card, badge
  and btn, which both shells style.
"""

from flask import render_template, url_for
from markupsafe import Markup

from splent_framework.hooks.template_hooks import register_template_hook


def sidebar_datasets():
    return render_template("hooks/sidebar_datasets.html")


def navbar_download_all():
    return render_template("hooks/navbar_download_all.html")


def home_datasets():
    """The home section of the top datasets, or "" while there is none, so
    the slot collapses instead of showing an empty heading."""
    from splent_io.splent_feature_dataset.services import DataSetService

    datasets = DataSetService().get_top_5_datasets_by_feature_model_count()
    if not datasets:
        return ""
    return Markup(render_template("hooks/home_datasets.html", datasets=datasets))


def dataset_layout_scripts():
    return render_template("hooks/dataset_layout_scripts.html")


def dataset_stylesheet():
    href = url_for("dataset.assets", subfolder="css", filename="dataset.css")
    return Markup(f'<link rel="stylesheet" href="{href}">')


register_template_hook("layout.authenticated_sidebar", sidebar_datasets, order=50)
register_template_hook("layout.navbar.items", navbar_download_all)
# home.section is the slot every home page opens for content features, in
# their registered order. Order 10 puts the datasets ahead of the usual
# sections (posts and events at 20, partners at 30, photos at 40).
register_template_hook("home.section", home_datasets, order=10)
register_template_hook("layout.scripts", dataset_layout_scripts)
register_template_hook("layout.head.css", dataset_stylesheet)
