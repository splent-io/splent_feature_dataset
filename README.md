# splent_feature_dataset

The `dataset` feature of a [SPLENT](https://splent.io) product line.

A SPLENT feature is a Python package that a product composes with others:
its models, routes, services, templates and hooks are registered when the
product starts. What this feature provides and requires is listed in the
`[tool.splent.contract]` section of `pyproject.toml`, which
`splent feature:contract --write` keeps in sync with the source.

## Use it in a product

```bash
splent feature:add splent_feature_dataset
```

## Configuration

Every setting has a working default, declared in `[tool.splent.config]`.
A product overrides the ones it decides in its own `[tool.splent.config]`.

| Variable                 | Default | Meaning |
|--------------------------|---------|---------|
| `DATASET_PUBLISHER_NAME` | `""`    | Publisher, provider and data catalog named in the FAIR metadata (JSON-LD, Dublin Core, DataCite, Turtle), and the site the mails and API messages name. Empty uses `SITE_NAME`, and without one the catalog's host name |
| `DATASET_CATALOG_URL`    | `""`    | Address of that catalog. Empty uses the site's own external address: the one the request reached, or `PREFERRED_URL_SCHEME` and `SERVER_NAME` outside a request |
| `DATASET_QR_LOGO`        | `""`    | Image in the product's static folder drawn in the middle of the PNG and JPG QR codes, for example `media/logos/logo.png`. Empty draws none |

```toml
[tool.splent.config]
DATASET_PUBLISHER_NAME = "Model Archive"
DATASET_CATALOG_URL = "https://models.example.org"
DATASET_QR_LOGO = "media/logos/logo.png"
```

## Stored descriptions and links

A dataset's description is HTML, written in the upload form's editor or
sent through the API. It is cleaned with the framework's `sanitize_html`
when it is saved, and the dataset page and the home section draw it
through the `rich_text` filter, so it keeps its paragraphs, bold, italic,
underline, lists and links and loses scripts, event handlers and
`javascript:` links. The page links the publication DOI through the
`safe_url` filter, and the upload and the edit forms refuse a publication
DOI that `is_safe_url` rejects.

The home section's download menus send the formats ticked in them. A menu
sent with none ticked is answered with a 400 and a message, while a link to
`/datasets/download/<id>` without `formats` still downloads every format.

## Where the files live

A dataset's files live in its own folder, whose layout this feature owns in
`storage.py`.

```text
<PROTECTED_UPLOADS_DIR>/hubfile/user_<owner>/dataset_<id>/<format>/<path>
```

Deleting a dataset removes the folder, a download zips it and a transfer
moves it to the new owner, with or without hubfile installed. The root
keeps the name `hubfile` it had when hubfile owned the layout, so the files
already stored are found where they are. hubfile writes the files and hands
the same helpers on from `splent_feature_hubfile.storage`.

## Develop

```bash
splent feature:test splent_feature_dataset
splent feature:contract splent_feature_dataset
```

## Release

```bash
splent feature:release splent_feature_dataset --dry-run --bump patch
splent feature:release splent_feature_dataset
```

The first command rehearses the release and changes nothing. The second
publishes it to the git forge and to PyPI, and a PyPI version is permanent.
