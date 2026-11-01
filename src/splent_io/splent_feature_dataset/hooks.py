"""Template hooks for splent_feature_dataset.

What this feature adds to the pages other features draw, through their
slots:

- the "Download all" button of the header,
- the top datasets on the home page (home.section, first of the sections,
  since a repository's home is about what it holds; nothing at all while
  there is no dataset), in the order DATASET_HOME_ORDER says (home.py). The
  page's title introduces it, so it draws no heading of its own,
- assets/js/layout.js, which builds and opens the QR dialog of the DOI
  pills the first time one is pressed, copies a DOI and drives the format
  menus (layout.scripts). The dialog is on no page until then, so the
  pages without a QR button, the admin panel's among them, hold none of
  its markup or its heading,
- assets/css/dataset.css, for the app shell, which does not render the
  asset registry (layout.head.css). The public shell loads it from the
  registry (see __init__.py). It holds the looks of the DOI pill, the QR
  dialog and most of the home section. The section still takes its frame
  from classes of the shells, the container and section every home section
  has, which the public shell styles, and card, badge and btn, which both
  shells style.
"""

from flask import render_template, url_for
from markupsafe import Markup

from splent_framework.hooks.template_hooks import register_template_hook


def navbar_download_all():
    """The "Download all" link of the header (layout.navbar.items), once there
    is a ZIP to send: before that the address answers 503 to whoever clicks."""
    from splent_io.splent_feature_dataset import dump

    if dump.info() is None:
        return ""
    return render_template("hooks/navbar_download_all.html")


def explore_download_all():
    """Every public dataset in one ZIP, in the explore page (explore.aside):
    the one built ahead (dump.py), with its size and date."""
    from splent_io.splent_feature_dataset import dump

    return render_template("hooks/explore_download_all.html", dump=dump.info())


def home_datasets():
    """The home section of the top datasets, or "" while there is none, so
    the slot collapses instead of showing an empty section."""
    from splent_io.splent_feature_dataset.home import home_datasets as top

    datasets = top()
    if not datasets:
        return ""
    return Markup(render_template("hooks/home_datasets.html", datasets=datasets))


def dataset_layout_scripts():
    return render_template("hooks/dataset_layout_scripts.html")


def dataset_stylesheet():
    href = url_for("dataset.assets", subfolder="css", filename="dataset.css")
    return Markup('<link rel="stylesheet" href="{}">').format(href)


register_template_hook("layout.navbar.items", navbar_download_all)
register_template_hook("explore.aside", explore_download_all)
# home.section is the slot every home page opens for content features, in
# their registered order. Order 10 puts the datasets ahead of the usual
# sections (posts and events at 20, partners at 30, photos at 40).
register_template_hook("home.section", home_datasets, order=10)
register_template_hook("layout.scripts", dataset_layout_scripts)
register_template_hook("layout.head.css", dataset_stylesheet)
