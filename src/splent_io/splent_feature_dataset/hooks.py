"""Template hooks for splent_feature_dataset.

Where uvlhub's layout and home drew datasets, this feature does it through
the product's slots:

- the "Datasets" section of the signed-in sidebar (before "Developer"),
- the "Download all" button of the header (after "Cite us!"),
- the top datasets on the home page (home.section, first of the sections,
  since a repository's home is about what it holds),
- the QR modal, copyText() and the download-format menus (layout.scripts).
"""

from flask import render_template

from splent_framework.hooks.template_hooks import register_template_hook


def sidebar_datasets():
    return render_template("hooks/sidebar_datasets.html")


def navbar_download_all():
    return render_template("hooks/navbar_download_all.html")


def home_datasets():
    from splent_io.splent_feature_dataset.services import DataSetService

    return render_template(
        "hooks/home_datasets.html",
        datasets=DataSetService().get_top_5_datasets_by_feature_model_count(),
    )


def dataset_layout_scripts():
    return render_template("hooks/dataset_layout_scripts.html")


register_template_hook("layout.authenticated_sidebar", sidebar_datasets, order=50)
register_template_hook("layout.navbar.items", navbar_download_all)
# home.section is the slot every home page opens for content features, in
# their registered order. Order 10 puts the datasets ahead of the usual
# sections (posts and events at 20, partners at 30, photos at 40).
register_template_hook("home.section", home_datasets, order=10)
register_template_hook("layout.scripts", dataset_layout_scripts)
