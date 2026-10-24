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
| `DATASET_IMPORT_ALLOWED_HOSTS` | `["ide.flamapy.org", "raw.githubusercontent.com"]` | Hosts a model may be imported from by URL (`/dataset/import?import=<url>`, the flamapy IDE's way in). Any other host is refused, and so is one that resolves to a private, loopback or link-local address; redirects are not followed |
| `DATASET_IMPORT_MAX_BYTES` | `10485760` | Most bytes a model imported by URL may have |

```toml
[tool.splent.config]
DATASET_PUBLISHER_NAME = "Model Archive"
DATASET_CATALOG_URL = "https://models.example.org"
DATASET_QR_LOGO = "media/logos/logo.png"
```

## Pages

The upload and edit form, My datasets, the dataset page and the profile
summary extend `shell('app')`, so a product that points the application
shell at another layout (`SPLENT_SHELL_APP`) moves them with it. They name
themselves through the variable `title` (the profile summary through the
`title` block), which the shell shows as the page's title.

They are drawn with Bootstrap 5.2 classes, the feather icons of
`dataset/_icons.html` and `assets/css/dataset.css`, and need no script of
the shell but Bootstrap's: the form's steps are the feature's own
(`assets/js/stepper_widget.js`), and My datasets is a plain table that
answers in Bootstrap toasts. The libraries the form's bundle takes ship in
`assets/vendor/npm`, each with its licence, which the wheel carries too:
TinyMCE (GPL-2.0-or-later), Mustache, SortableJS and Tagify (MIT).

## Menus

dataset registers a section of its own, `datasets` ("Datasets", order 110,
for signed-in accounts, after the framework's `main`), and two entries in
it in the framework's menu registry.

| Key | Order | Icon | Opens | Current on |
|-----|-------|------|-------|------------|
| `dataset_upload` | 10 | `upload` | `/datasets/upload` | The upload and the import from a URL |
| `dataset_list` | 20 | `folder` | `/datasets/list` | My datasets and the edit form |

An entry whose page the product does not serve is left out. A product
hides or reorders either by key in its `[tool.splent.layout.menu]`. The
feature fills no sidebar slot: a shell that draws its menus from slots
shows no Datasets section until it draws the registry.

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

## Who may read, publish and delete a dataset

A published dataset, one with a DOI, is everyone's to read. A draft is its
owner's, and an administrator's: anyone else asking for it, its download
(`/datasets/download/<id>`) or its answers in the REST API is told it does
not exist (404), and the API lists the published datasets and the caller's
own drafts. `DataSet.can_be_read_by` holds the rule.

Publishing mints a DOI nobody can take back, so it happens only on purpose:
`/datasets/sync/<id>` takes a POST, which carries the form's CSRF token, and
a published dataset never goes back to draft nor changes its anonymity. A
published dataset is never deleted either; a draft is, whatever its age,
with its metadata and its files. An anonymous dataset names its authors in
no output, `DataSet.public_authors()` being the one source of them.

## An account that goes

dataset listens to auth's `user-deleting` and lets go of the account in the
same transaction as its deletion. Its published datasets refuse the
deletion, since a DOI is permanent, and the accounts screen offers
deactivating. Its drafts go with their metadata, authors and files (the
folders once the deletion is committed). Its visits and downloads stay
counted without it, it is no longer named as the API publisher of a
dataset, and the transfer offers it made or received go.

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

## The features stacked on top

hubfile, featuremodel, zenodo, rating, statistics and explore require
this feature, and flamapy and factlabel build on hubfile. This feature
requires none of them, so a product line can state `hubfile => dataset`
without the reverse, which would leave no product it could load. It
reaches them in two ways, and both leave the page or the call working
when the feature is missing.

- Services, through the service locator (`HubfileService`,
  `FeatureModelService`, `ZenodoService`…), never through an import.
- Slots on its pages, which the features above fill from their `hooks.py`.

| Slot | Where | Filled by |
|------|-------|-----------|
| `dataset.home.actions` | Under the top datasets of the home section | explore, with its "Explore more datasets" link |
| `dataset.form.upload` | The upload step of the upload form | hubfile, with its dropzone and the import from GitHub |
| `dataset.form.scripts` | On the upload and edit form, ahead of this feature's bundle | hubfile, with the bundle of its dropzone |
| `dataset.view.meta` | The metadata column of the dataset page | hubfile (file tree), rating |
| `dataset.view.workbench` | The body of the dataset page | hubfile |
| `dataset.view.scripts` | The end of the dataset page | hubfile |

The callbacks of `dataset.home.actions` and `dataset.form.scripts` take no
argument, those of `dataset.view.*` get the dataset, and those of
`dataset.form.upload` get the files already staged for the upload (an
import from a URL), as `[{name, serverFilename, size, uuid}]`. With nothing
in `dataset.form.upload` the upload step says the site cannot take UVL
files.

### The upload contract

The upload step does not know who takes the files. The feature that draws
its zone also registers a provider in `window.SPLENT.dataset.uploads`,
which `assets/js/upload_contract.js` defines and the form loads before the
`dataset.form.scripts` slot, and the steps ask the provider only.

| Member | What it is |
|--------|------------|
| `register(provider)` | The provider says it can answer. It sends `dataset:upload-ready` and then `dataset:upload-change` on the document |
| `changed()` | The provider says its files changed. It sends `dataset:upload-change` |
| `provider()` | The provider, or `null` while none has registered |
| `whenReady(callback)` | Calls back with the provider once one registers, at once if one has |
| `STATUSES`, `READY`, `CHANGE` | The states and the names of the two events |

A provider answers `files()`, one `{name, status, message}` per file in
order, with `status` as text: `queued`, `uploading`, `success` (staged on
the server, ready for the dataset), `error` or `canceled`, and `message`
saying what went wrong in an `error`. It answers `hasErrors()`, true while
a file is `error` or `canceled`. Continue waits until there is a file and
every file is `success`, and the form's error box lists the files that
failed until they are removed. The files never travel with the form: the
provider has staged them, and the upload route takes them from the user's
staging folder.

`requires.features_optional` names the features it uses when they are
there and does without otherwise. orcid and signup add their sign-in and
sign-up pages to what the API upload answers a caller that is not signed
in, and profile gives the "Add myself" button of the form its author.
`sign_in_links()` builds those links, and a feature that sends the same
caller to sign in reuses it, so every answer names the same pages.

The upload also takes the session of a signed-in user, which is how
flamapyIDE saves a model. Like the rest of the API it is outside CSRF,
which holds while the session cookie is SameSite=Lax: a browser then
sends it with no POST from another site. The CORS that lets the IDE post
from its own site belongs to featuremodel, the UVL layer, from dataset
0.1.2 on. Pin dataset 0.1.2 or later together with featuremodel 0.1.1 or
later: with featuremodel 0.1.0 nothing opens the upload to the IDE.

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
