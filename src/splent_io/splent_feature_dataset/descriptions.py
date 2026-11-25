"""A dataset's description (D21, DS-1): Markdown for what is written now,
and the HTML version 2.12 stored kept as it is.

A description is its text and its format (``ds_meta_data.description`` and
``description_format``):

- ``markdown``: what the upload and edit forms, API v1's
  ``description_markdown``, the import and a new version write. The text is
  the Markdown its author typed, rendered on the server whenever it is
  shown.
- ``html_legacy``: the HTML of version 2.12's editor (TinyMCE), which the
  migration from 2.12 loads, and what a client of 2.12 still sends as
  API v1's ``description``. It stays HTML until its owner edits the
  description: the edit form offers that HTML as the text to edit, and once
  it changes it is Markdown, which passes the same HTML through, so what
  the owner kept shows as before.

Both are cut down by one sanitiser, nh3 with the allowlist
DATASET_DESCRIPTION_ALLOWED_TAGS, wherever a description goes: the pages,
the edit form's preview, API v1, the deposit a provider gets. What it keeps
is markup a reader is shown and nothing that runs: scripts and styles go
with their content, any other element it does not name leaves its text
behind, links keep http, https and mailto addresses and get
``rel="nofollow ugc noopener"``, and a Markdown heading starts at h4, under
the "Description" of the dataset page. ``plain_text`` is the same
description as words, for the search index, the citations and the FAIR
metadata.
"""

from __future__ import annotations

import re

import nh3
from flask import current_app, has_app_context
from markdown_it import MarkdownIt
from markupsafe import Markup

from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError

MARKDOWN = "markdown"
HTML_LEGACY = "html_legacy"
FORMATS = (MARKDOWN, HTML_LEGACY)

#: The longest description, in characters: four bytes each at most, which
#: the TEXT column (65,535 bytes) holds whatever the script.
MAX_LENGTH = 16000

#: Every element a product may let a description keep
#: (DATASET_DESCRIPTION_ALLOWED_TAGS names some of them). None of them runs
#: anything or loads anything but an image.
SAFE_TAGS = frozenset(
    {
        "p",
        "br",
        "hr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "pre",
        "ul",
        "ol",
        "li",
        "dl",
        "dt",
        "dd",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
        "a",
        "strong",
        "em",
        "b",
        "i",
        "u",
        "s",
        "del",
        "ins",
        "sub",
        "sup",
        "mark",
        "small",
        "abbr",
        "code",
        "kbd",
        "img",
    }
)

#: What a description keeps when the product says nothing: what the editor
#: of version 2.12 wrote (paragraphs, bold, italic, lists and links) and what
#: Markdown writes for prose. No image: one loads from wherever it names, a
#: tracker included, for every visitor of the page.
DEFAULT_ALLOWED_TAGS = (
    "p",
    "br",
    "hr",
    "h4",
    "h5",
    "h6",
    "blockquote",
    "pre",
    "ul",
    "ol",
    "li",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "a",
    "strong",
    "em",
    "b",
    "i",
    "u",
    "s",
    "del",
    "code",
)

# No class, id or style on anything: a description would borrow the site's
# stylesheet or shadow a global a script reads.
ATTRIBUTES = {
    "a": {"href", "title"},
    "abbr": {"title"},
    "img": {"src", "alt", "title"},
    "ol": {"start"},
}
URL_SCHEMES = {"http", "https", "mailto"}
LINK_REL = "nofollow ugc noopener"
# Gone with what they hold: text a browser never shows.
DROPPED_WITH_CONTENT = {
    "script",
    "style",
    "iframe",
    "noscript",
    "template",
    "textarea",
    "title",
    "object",
}
# nh3 unwraps an element it does not keep, and some of them are boundaries a
# parser does not cross, so its output can change when it is cleaned again;
# it is cleaned until it does not, as splent_framework's sanitize_html does.
MAX_PASSES = 4

#: The level a Markdown "#" is drawn at: the dataset page's title is its h2
#: and its "Description" an h3.
HEADING_OFFSET = 3


def _demote_headings(state) -> None:
    for token in state.tokens:
        if token.type in ("heading_open", "heading_close"):
            token.tag = f"h{min(int(token.tag[1]) + HEADING_OFFSET, 6)}"


def _renderer() -> MarkdownIt:
    """CommonMark, with GitHub's tables and strikethrough and its links of
    written-out addresses. Raw HTML is read, and cut down afterwards like
    the rest, so an inherited description that its owner edits keeps its
    markup. A file name (model.uvl, README.md) is no link: only an address
    with its scheme is."""
    renderer = MarkdownIt("commonmark", {"html": True, "linkify": True}).enable(
        ["table", "strikethrough", "linkify"]
    )
    renderer.linkify.set({"fuzzy_link": False, "fuzzy_email": False})
    renderer.core.ruler.push("demote_headings", _demote_headings)
    return renderer


_MARKDOWN = _renderer()


def allowed_tags() -> frozenset:
    """DATASET_DESCRIPTION_ALLOWED_TAGS, those of SAFE_TAGS, or the default
    outside an app or when it names none."""
    configured = (
        current_app.config.get("DATASET_DESCRIPTION_ALLOWED_TAGS")
        if has_app_context()
        else None
    )
    if isinstance(configured, str):
        configured = configured.split(",")
    tags = {str(tag).strip().lower() for tag in configured or ()} & SAFE_TAGS
    return frozenset(tags or DEFAULT_ALLOWED_TAGS)


def _image_source(tag: str, attribute: str, value: str) -> str | None:
    """An image loads from http(s) or the site, never from mailto:."""
    if tag == "img" and attribute == "src":
        return None if value.strip().lower().startswith("mailto:") else value
    return value


def clean_html(html) -> Markup:
    """``html`` cut down to what a description keeps (the module doc), as
    Markup. Cleaning it again changes nothing."""
    tags = allowed_tags()
    attributes = {tag: names for tag, names in ATTRIBUTES.items() if tag in tags}
    value = str(html or "")
    for _ in range(MAX_PASSES):
        cleaned = nh3.clean(
            value,
            tags=set(tags),
            clean_content_tags=DROPPED_WITH_CONTENT,
            attributes=attributes,
            attribute_filter=_image_source,
            url_schemes=URL_SCHEMES,
            link_rel=LINK_REL,
            strip_comments=True,
        )
        if cleaned == value:
            return Markup(cleaned)
        value = cleaned
    # Still changing: markup no editor writes, reduced to its text.
    return Markup(nh3.clean(value, tags=set()))


def render(text, fmt: str | None = MARKDOWN) -> Markup:
    """A description as the markup a reader is shown: its Markdown rendered,
    or its inherited HTML, cleaned. A format that is not known, or none, is
    read as inherited HTML, what a row from before the formats holds."""
    if fmt == MARKDOWN:
        return clean_html(_MARKDOWN.render(str(text or "")).strip())
    return clean_html(text)


# An element that ends a block, or a line: its words are not the next one's.
_BREAKS = re.compile(
    r"</?(?:p|br|hr|h[1-6]|blockquote|pre|ul|ol|li|dl|dt|dd|table|thead|tbody|tr|th|td)\b[^>]*>",
    re.IGNORECASE,
)


def plain_text(text, fmt: str | None = MARKDOWN) -> str:
    """A description as words on one line, without its markup or its
    Markdown, for the search index, the citations and the FAIR metadata."""
    html = _BREAKS.sub(" ", str(render(text, fmt)))
    return " ".join(Markup(html).striptags().split())


def normalized(text) -> str:
    """The text of a description as the forms send it: its line ends as
    "\\n", and no blank at either end."""
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def check_length(text) -> str:
    """``text``, or DatasetMetadataValidationError when it is longer than a
    description may be."""
    if len(text) > MAX_LENGTH:
        raise DatasetMetadataValidationError(
            f"The description is longer than the {MAX_LENGTH} characters it may have."
        )
    return text


def of(meta) -> tuple[str, str]:
    """(text, format) of a dataset's metadata. A row without the format, or
    an object that stands for one (a test's), is inherited HTML."""
    fmt = getattr(meta, "description_format", None)
    return (getattr(meta, "description", None) or ""), (
        fmt if fmt in FORMATS else HTML_LEGACY
    )


def html_of(meta) -> Markup:
    """The description of ``meta`` as a reader is shown it."""
    return render(*of(meta))


def text_of(meta) -> str:
    """The description of ``meta`` as words."""
    return plain_text(*of(meta))
