"""Shared HTML sanitization for admin-authored rich text (Quill editor output).

Used everywhere an admin (or, for pickup notes, a client) submits HTML from
a Quill editor: Daily Messages, pickup notes, broadcasts, newsletter. They
share one allowlist so the risk surface — and the toolbar each editor offers —
stays consistent; the newsletter's adds only <img>, for our own uploads.
"""

import html as _html
import re as _re

import nh3

RICH_TEXT_TAGS = {
    'a', 'abbr', 'acronym', 'b', 'blockquote', 'code', 'em', 'i', 'li', 'ol',
    'strong', 'ul', 'p', 'br', 'h1', 'h2', 'h3', 'u', 's', 'pre', 'span',
}
RICH_TEXT_ATTRS = {
    'a': {'href', 'target'},
    'span': {'class', 'style'},
    '*': {'class'},
}
# Quill's color picker writes inline style="color:..." on a <span> — allow
# only that one property through, everything else in `style` is stripped.
_ALLOWED_CSS_PROPERTIES = {'color'}


def sanitize_rich_text(html):
    """Clean Quill-authored HTML down to the shared rich-text allowlist.

    Every link gets rel="noopener noreferrer", replacing any author-supplied
    rel: client-authored pickup notes render to admins and walkers, and an
    author's rel shouldn't be trusted to keep window.opener locked down.
    """
    return nh3.clean(
        html or '',
        tags=RICH_TEXT_TAGS,
        attributes=RICH_TEXT_ATTRS,
        filter_style_properties=_ALLOWED_CSS_PROPERTIES,
        link_rel='noopener noreferrer',
    )


def clean_rich_text_or_none(html):
    """Sanitize Quill HTML, collapsing an "empty" editor (Quill's empty
    state is markup like `<p><br></p>`, not an empty string) down to None."""
    cleaned = sanitize_rich_text(html)
    if not nh3.clean(cleaned, tags=set()).strip():
        return None
    return cleaned


# ── Newsletter: the shared allowlist plus our own uploaded images ────────────
# Only the newsletter editor offers images, so only this sanitizer allows
# <img>: Daily Messages, broadcasts and (client-authored) pickup notes stay
# image-free. An image survives only if its src is one this app uploaded to
# NEWSLETTER_IMAGE_BASE_URL — no hotlinked or tracking images, no data: URIs.
_NEWSLETTER_TAGS = RICH_TEXT_TAGS | {'img'}
_NEWSLETTER_ATTRS = {**RICH_TEXT_ATTRS, 'img': {'src', 'alt', 'width'}}
# A whole <img> tag in nh3's output. nh3 double-quotes every attribute but
# leaves ">" unescaped inside the quotes (alt="Rex > Bella"), so the match has
# to step over quoted values rather than stop at the first ">".
IMG_TAG_RE = _re.compile(r'<img\b((?:[^">]|"[^"]*")*)>', _re.IGNORECASE)
_ATTR_RE = _re.compile(r'\s([\w-]+)="([^"]*)"')


def img_attrs(attr_text):
    """{name: value} for an IMG_TAG_RE match's attributes. Values are still
    HTML-escaped, as nh3 wrote them."""
    return {name.lower(): value for name, value in _ATTR_RE.findall(attr_text)}


def sanitize_newsletter_html(html, image_base=None):
    """Like sanitize_rich_text, but keeps <img src alt width> for images
    under `image_base` (default: the configured NEWSLETTER_IMAGE_BASE_URL).
    `width` survives only as one of the editor's Small / Medium / Full sizes."""
    from app.utils.newsletter_images import image_base_url, is_allowed_width, is_our_image

    base = image_base if image_base is not None else image_base_url()

    def _keep_our_images(tag, attr, value):
        if tag == 'img' and attr == 'src':
            return value if is_our_image(value, base) else None
        if tag == 'img' and attr == 'width':
            return value if is_allowed_width(value) else None
        return value

    cleaned = nh3.clean(
        html or '',
        tags=_NEWSLETTER_TAGS,
        attributes=_NEWSLETTER_ATTRS,
        attribute_filter=_keep_our_images,
        filter_style_properties=_ALLOWED_CSS_PROPERTIES,
        link_rel='noopener noreferrer',
    )
    # A rejected image loses its src; drop what's left of the tag.
    return IMG_TAG_RE.sub(lambda m: m.group(0) if img_attrs(m.group(1)).get('src') else '', cleaned)


def clean_newsletter_or_none(html, image_base=None):
    """sanitize_newsletter_html, collapsing an empty editor to None. An
    image on its own counts as content."""
    cleaned = sanitize_newsletter_html(html, image_base)
    if not nh3.clean(cleaned, tags=set()).strip() and '<img' not in cleaned:
        return None
    return cleaned


def has_images(html):
    return '<img' in (html or '')


_BLOCK_BOUNDARY_RE =_re.compile(r'</(p|div|h1|h2|h3|li|blockquote|pre)>|<br\s*/?>', _re.IGNORECASE)


def rich_text_to_plain(html):
    """Collapse sanitized rich-text HTML to a single-line plain-text summary —
    for surfaces that can't render markup (e.g. the notification bell).

    Unescapes entities after stripping: nh3.clean's output is HTML source
    (e.g. "Fish &amp; Chips"), but a plain-text summary should read as plain
    text ("Fish & Chips").
    """
    spaced = _BLOCK_BOUNDARY_RE.sub(' ', html or '')
    text = nh3.clean(spaced, tags=set())
    return ' '.join(_html.unescape(text).split())
