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
| `DATASET_LICENSE`        | `"CC-BY-4.0"` | The license every dataset is published under, as an SPDX identifier: `CC-BY-4.0`, `CC-BY-SA-4.0` or `CC0-1.0`. The FAIR metadata, the landing page and the deposit name it |
| `DATASET_HOME_ORDER`     | `"newest"` | Which datasets the home section puts first: `newest`, `items` (those that hold the most items, the count the file type keeps on the dataset: uvl's UVL models) or `rating` (the best rated, which the rating feature provides) |

```toml
[tool.splent.config]
DATASET_PUBLISHER_NAME = "Model Archive"
DATASET_CATALOG_URL = "https://models.example.org"
DATASET_QR_LOGO = "media/logos/logo.png"
DATASET_HOME_ORDER = "items"
```

Each one has its type in `[tool.splent.config_schema]`, which
`product:validate` checks a product's value against and the framework
resolves at boot. `DATASET_HOME_ORDER` has `uvl = true`: the SPL's model
holds a node per order (`home_newest`, `home_most_items`, `home_most_rated`),
the product's value selects one, and the model asks
`home_most_rated => rating`. An order no feature of the product provides
shows the newest, with a warning (`home.py`, whose `register_home_order` is
how a feature provides one).

The import of a model by URL and its `DATASET_IMPORT_ALLOWED_HOSTS` and
`DATASET_IMPORT_MAX_BYTES` went to the uvl feature in 0.6.0, as
`UVL_IMPORT_ALLOWED_HOSTS` and `UVL_IMPORT_MAX_SIZE`, and the GET of
`/dataset/import` no longer fetches anything (UV-1). The deletion window of
§5.5 is gone with DL-2: a draft is deleted whatever its age, and a published
dataset is withdrawn, never deleted.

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
| `dataset_upload` | 10 | `upload` | `/datasets/upload` | The upload |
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

## The life of a dataset

A dataset carries its state (`status`) and who it names (`visibility`),
and `lifecycle.py` is the one place that moves them, refusing the moves it
does not list. Whether a dataset is published is read from its state, no
longer from its DOI.

| Status | Means |
|--------|-------|
| `draft` | Being prepared. The upload and the edit form leave every dataset here |
| `submitted`, `approved` | Sent to curation, and accepted there. Nothing enters them until curation exists |
| `publishing` | Its publisher is minting the record: no second publication starts |
| `published` | Public, with a DOI |
| `sync_pending` | Published, with metadata changes the publisher has not taken yet |
| `failed` | A publication that did not finish. Publishing again tries once more |
| `withdrawn` | Taken down: its DOI answers with a tombstone |

`visibility` is `public`, `anonymous` (it names nobody) or
`restricted_pending_review` (held back for curation). The record at the
publisher is `publisher_record_id`, Zenodo's deposition id today, and
`published_at` and `updated_at` date the rest. A row another feature
inserts without a state (a seeder, a test that gives a dataset a DOI to
publish it) takes the one its metadata implies, the rule the migration
`dataset0002_lifecycle` applied to the rows already stored.

## Who may read, publish and delete a dataset

`DatasetAccessPolicy` (`access.py`) is the one rule, which the pages, the
download (`/datasets/download/<id>`), the QR, the BibTeX and the REST API
of this feature ask, and so do hubfile, uvl, factlabel, rating,
explore and statistics, through the service locator
(`DatasetAccessPolicy`). It is also the resolver of the framework's file
access for the files owned by `splent_feature_dataset`.

- A published dataset that is public or anonymous is everyone's to read.
- A draft, a publication under way or failed, or a dataset held for review
  is its owner's and an administrator's.
- A withdrawn dataset is an administrator's alone.
- Only its owner changes a dataset, and not while it is being published or
  once it is withdrawn.

Anyone else asking for a dataset, its files or what is derived from them
is told it does not exist (404), and one who may read it but not change it
gets a 403. `public_clause()` and `readable_clause(user)` are the same rule
as SQL, for the listings, the counters and the exports.
`/api/v1/me/datasets` lists the token owner's datasets that are not public
yet, with their `status` and `visibility`.

Publishing mints a DOI nobody can take back, so it happens only on purpose.
The upload and the edit form save a draft, whatever type they are sent;
before publication the type only says whether the dataset names its
authors. Publishing is a step of its own: My datasets' dialog, whose POST
to `/datasets/sync/<id>` carries the form's CSRF token and the dialog's
confirmation (`confirm`), or the API's `/api/v1/datasets/<id>/publish`.
A published dataset never goes back to draft nor changes its anonymity.
An account carried over from an older site (auth 1.23's `legacy_v2`
accounts, which sign in unconfirmed) confirms its address before the web
publishes, versions or re-syncs anything of it: those routes answer with
auth's `confirm_email_first`, a 403 with `code: "email_unconfirmed"` and
where to confirm, which My datasets follows. A token's routes are not
asked, so the tokens such an account holds keep working.

An anonymous dataset names its authors in no output: its authorship is
kept apart, in `ds_meta_data.private_authors`, which only its owner sees on
the edit form, and `DataSet.public_authors()` is the one source of the
authors every output names. "Name the authors", a step of its own on the
edit form of an anonymous draft, makes it a named one once its dialog is
confirmed; an edit that asks for it without `confirm_named` is refused.
The record an anonymous dataset is deposited with names nobody and carries
no account id, whatever the caller asks for.

## Withdrawing a published dataset

A published dataset is never deleted: its DOI is permanent at the
publisher. It is withdrawn, and its DOI then answers with a tombstone, 410,
or 451 when the reason is a legal one (`copyright`, `personal_data`), with
how to cite it, why and when it went, and a link to the record at its
publisher; a client that asks for JSON-LD, Turtle, DataCite or JSON gets
the same as JSON. Its QR, BibTeX and file pages answer the same status, its
files are no longer served, and `dataset-withdrawn` lets the search index
drop it. An administrator withdraws from the dataset page; an operator
from the command line.

```bash
splent feature:dataset withdraw 42 --reason "Requested by its authors"
splent feature:dataset withdraw 42 --code copyright --reason "..." --yes
splent feature:dataset purge 42
```

`purge` takes only a withdrawn dataset: its files, and what was derived
from them, go, and so do its description and tags, while its tombstone
stays. A draft is deleted, whatever its age, with its metadata, authors
and files, but not a version other versions were made from. The files of
a deleted draft and of a purged dataset go to hubfile's trash
(`trash/` in its storage) once the transaction commits, so a deletion that
fails keeps them. Every lookup by DOI checks that the
dataset is there: metadata a deletion left behind answers 404, and the
migration `dataset0004_orphan_metadata` removes what it left without a
DOI.

## An account that goes

dataset listens to auth's `user-deleting` and lets go of the account in the
same transaction as its deletion. Its published datasets refuse the
deletion, since a DOI is permanent, and the accounts screen offers
deactivating. Its drafts go with their metadata, authors and files (the
files to the trash once the deletion is committed). Its visits and
downloads stay counted without it, it is no longer named as the API
publisher of a dataset, and the transfer offers it made or received go.

## Creating a dataset

The upload form and the REST API create a draft the same way, in
`creation.py` (and so does the upload form an import by URL opens, uvl's),
and either the whole of it is there or nothing is (DL-3).

- `DatasetDraft` reads and checks what the dataset says of itself, with the
  same rules wherever it comes from: the title as plain text, the
  description cleaned, the publication DOI a DOI or an http(s) address,
  the tags and the authors (`normalize_authors`, offline; the API also asks
  that an ORCID has signed in to the hub, and caps the authors at 25), each
  one no longer than its column. A field that does not fit is a 400 that
  names it, before anything is written. The edit form checks the title,
  the publication DOI and the tags the same way.
- `CreateDataset` takes the files from hubfile's uploads: the parts of the
  upload the form names (`upload_id` and `upload_parts[]`), or, for the API,
  the content handed over, staged in an upload of its own in the same
  transaction. Each file was checked as its type asks when it
  came in (hubfile's registry of file types: a UVL model that does not
  parse is refused), so a refused ZIP leaves no draft behind.
- One transaction makes the metadata, the dataset, its authors and its
  files. A dataset needs at least one file of a type the hub takes. A
  rollback takes the files away from the dataset and leaves the upload as
  it was, so the form can be sent again.

No page empties anything on a GET: the upload zone draws an upload of its
own, and one left behind expires (hubfile's `uploads-cleanup`).

## Where the files live

hubfile keeps them, under keys that name neither the owner nor the file
(its `StorageService`, which this feature asks the service locator for).
A download, the ZIP Zenodo gets and the ZIP of every dataset are its
archives of the dataset's files, built from their rows, as uvlhub laid them
out (in uvlhub `uvl/<path>`, and `glencoe/`, `dimacs/` and `splot/` for what
uvl derives); deleting a draft or purging a withdrawn dataset sends its files to
the trash; and a transfer is the change of the owner, after moving any file
still in its old owner's folder (the layout of hubfile 0.4) to its key, in
the same transaction. Without hubfile a dataset has no files. That storage
came in hubfile 0.5.0: `requires.features_optional` asks for that release
when hubfile is there.

Which files the hub takes is hubfile's registry's to say: a replaced file
and a new version are checked as their type asks there, whatever the case
of their extension, and a new version that ends up with no file is never
sent to Zenodo. The download menus offer the folders of the archive, named
by the features that make them (`downloads.py`, `register_format_label`).

`uvl.py`'s `is_uvl` is deprecated: the REST API v1 is UVL-shaped by its
contract (`uvl_content`, a model named after the title) and asks it until
the API leaves this feature (dataset_api, H7), and hubfile 0.5.0 imports it
as it loads. Every other place asks the uvl feature.

## FAIR metadata

The JSON-LD, Dublin Core, DataCite and Turtle of a dataset name
`DATASET_PUBLISHER_NAME` as publisher and `DATASET_LICENSE` as license. What
format its files are in is the file types' to say: the feature that knows a
type registers its media type and the specification its files conform to
(`fair_metadata.register_format`; uvl registers `text/plain` and the UVL
specification), and a file of a type nobody registered is
`application/octet-stream` and conforms to nothing.

## The features stacked on top

hubfile, uvl, zenodo, rating, statistics and explore require this
feature, and factlabel builds on hubfile. This feature
requires none of them, so a product line can state `hubfile => dataset`
without the reverse, which would leave no product it could load. It
reaches them in two ways, and both leave the page or the call working
when the feature is missing.

- Services, through the service locator (`HubfileService`,
  `StorageService`, `ZenodoService`…), never through an import.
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
`dataset.form.upload` get the files already staged for the upload (uvl's
import from a URL), as `[{name, part, size}]`, and `upload_id`, the upload
they are in (None: the zone draws one). With nothing in
`dataset.form.upload` the upload step says the site cannot take files. What
the forms call the files ("UVL files" in uvlhub) and which extensions their
inputs take are hubfile's (`hubfile_files_noun`, `hubfile_accept`).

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
provider has staged them, and its `manifest()`, `{upload_id, parts}`, says
which ones the dataset takes; the form sends them as `upload_id` and
`upload_parts[]`, and the dataset takes those and nothing else.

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
from its own site belongs to the UVL layer, the uvl feature (featuremodel
from dataset 0.1.2 to 0.5).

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
