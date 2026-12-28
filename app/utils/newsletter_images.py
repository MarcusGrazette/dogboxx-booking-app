"""Newsletter images — upload to a public R2 bucket, reference by URL.

Email clients fetch images without logging in, so newsletter images live in
their own *public* bucket (never the private uploads-backup bucket) and are
addressed by an absolute URL: NEWSLETTER_IMAGE_BASE_URL + '/' + key. Quill's
default base64 embed is never used — Gmail and Outlook block data: images and
Gmail clips any message over ~102 KB.

An email's image URLs are fixed the moment it's sent, so images are never
deleted, and a real send is refused while the base URL is still the bucket's
development address (*.r2.dev — rate-limited, may be switched off later).
Test sends are always allowed. See handbook checklist NEWSLETTER_IMAGES.md.

Config (read from os.environ, like the other R2 and mail settings):
    NEWSLETTER_R2_BUCKET, NEWSLETTER_R2_ACCESS_KEY_ID,
    NEWSLETTER_R2_SECRET_ACCESS_KEY, NEWSLETTER_R2_ENDPOINT_URL,
    NEWSLETTER_IMAGE_BASE_URL
Any missing → images are switched off (button hidden, upload route 503).
"""

import io
import logging
import os
import re
import uuid
from urllib.parse import urlsplit

from PIL import Image, ImageOps

# Importing uploads also applies its Image.MAX_IMAGE_PIXELS decompression-bomb cap.
from app.utils.uploads import PIL_FORMATS

# Widest an image is stored at: sharp on a 2x phone screen at the email's
# 494px content width, without shipping camera-sized files.
MAX_WIDTH = 1200
MAX_HEIGHT = 2400
# The email shell's content column (560 table − 2×32 padding − 2×1 border).
EMAIL_CONTENT_WIDTH = 494
# The editor's Small / Medium / Full choice, stored as the <img width>. Only
# these values survive the sanitizer, so an image can never be sized past the
# column. The file itself stays up to MAX_WIDTH, so a Small image is still
# sharp on a 2x phone screen.
DISPLAY_WIDTHS = {'small': 165, 'medium': 247, 'full': EMAIL_CONTENT_WIDTH}
_ALLOWED_WIDTH_VALUES = {str(w) for w in DISPLAY_WIDTHS.values()}

_TEST_HOST_SUFFIX = '.r2.dev'
# Keys look like "<uuid32>-<w>x<h>.<ext>"; the size lets the email give
# Outlook a width without fetching the image.
_KEY_RE = re.compile(r'^[0-9a-f]{32}-(\d{1,5})x(\d{1,5})\.(jpg|png)$')


def image_base_url():
    """The configured public base URL (no trailing slash), or None."""
    base = (os.environ.get('NEWSLETTER_IMAGE_BASE_URL') or '').strip().rstrip('/')
    if not base.startswith('https://') and not base.startswith('http://'):
        return None
    return base


def image_origin():
    """scheme://host of the base URL, for the CSP img-src — or None."""
    base = image_base_url()
    if not base:
        return None
    parts = urlsplit(base)
    return f"{parts.scheme}://{parts.netloc}"


def csp_with_image_origin(csp):
    """A copy of `csp` whose img-src also allows the image bucket's origin
    (unchanged copy when images aren't configured). Never mutates `csp` —
    it's the config class's shared dict."""
    csp = dict(csp)
    origin = image_origin()
    if origin:
        csp['img-src'] = f"{csp.get('img-src', '')} {origin}".strip()
    return csp


def is_test_address(base=None):
    """True while images are served from the bucket's r2.dev dev address."""
    base = base if base is not None else image_base_url()
    if not base:
        return False
    host = urlsplit(base).hostname or ''
    return host.endswith(_TEST_HOST_SUFFIX)


def _settings():
    names = ('NEWSLETTER_R2_BUCKET', 'NEWSLETTER_R2_ACCESS_KEY_ID',
             'NEWSLETTER_R2_SECRET_ACCESS_KEY', 'NEWSLETTER_R2_ENDPOINT_URL')
    values = [(os.environ.get(n) or '').strip() for n in names]
    if not all(values) or not image_base_url():
        return None
    return dict(zip(('bucket', 'key_id', 'secret', 'endpoint'), values, strict=True))


def is_configured():
    return _settings() is not None


def _client(settings):
    import boto3
    from botocore.client import Config
    return boto3.client(
        's3',
        endpoint_url=settings['endpoint'],
        aws_access_key_id=settings['key_id'],
        aws_secret_access_key=settings['secret'],
        # The editor waits on this upload, so keep it bounded; one retry
        # covers a blip without leaving the admin staring at a spinner.
        config=Config(signature_version='s3v4', connect_timeout=5,
                      read_timeout=20, retries={'max_attempts': 2}),
        region_name='auto',
    )


def process_image(file_storage):
    """Validate, orient, strip metadata and resize an uploaded image.

    Returns (data: bytes, ext: 'jpg'|'png', width, height).
    Raises ValueError with a message fit to show the admin.
    """
    if not file_storage or not file_storage.filename:
        raise ValueError("Choose an image to upload.")
    try:
        img = Image.open(file_storage, formats=PIL_FORMATS)
        img.verify()
        file_storage.seek(0)
        img = Image.open(file_storage, formats=PIL_FORMATS)
        img.load()
    except Exception as err:
        raise ValueError("That file isn't a JPG, PNG or GIF image.") from err

    # Phone photos store their rotation in EXIF; apply it before the EXIF is
    # dropped, or portrait shots arrive sideways.
    img = ImageOps.exif_transpose(img)
    img.thumbnail((MAX_WIDTH, MAX_HEIGHT), Image.LANCZOS)

    # PNG keeps transparency (logos); everything else becomes JPEG. Never
    # WebP — Outlook desktop can't display it. GIFs keep their first frame.
    has_alpha = img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info)
    if has_alpha:
        # An alpha channel isn't proof of transparency: the editor's crop step
        # gives every PNG one, and a photo kept as PNG is several times larger.
        img = img.convert('RGBA')
        has_alpha = img.getchannel('A').getextrema()[0] < 255
    out = io.BytesIO()
    if has_alpha:
        img.save(out, 'PNG', optimize=True)
        ext = 'png'
    else:
        img.convert('RGB').save(out, 'JPEG', quality=85, optimize=True, progressive=True)
        ext = 'jpg'
    # No exif= kwarg above, so no metadata (location etc.) is written.
    return out.getvalue(), ext, img.width, img.height


def upload_image(file_storage):
    """Process and upload one image. Returns its public URL.

    Raises ValueError for a bad image, RuntimeError when not configured or
    the upload fails.
    """
    settings = _settings()
    if settings is None:
        raise RuntimeError("Newsletter images aren't set up.")
    data, ext, width, height = process_image(file_storage)
    key = f"{uuid.uuid4().hex}-{width}x{height}.{ext}"
    try:
        _client(settings).put_object(
            Bucket=settings['bucket'], Key=key, Body=data,
            ContentType='image/png' if ext == 'png' else 'image/jpeg',
            # Keys are unique and never overwritten — cache forever.
            CacheControl='public, max-age=31536000, immutable',
        )
    except Exception as err:
        logging.exception(f"Newsletter image upload failed ({key})")
        raise RuntimeError("Upload failed — please try again.") from err
    logging.info(f"Newsletter image uploaded: {key} ({len(data)} bytes)")
    return f"{image_base_url()}/{key}"


def is_our_image(src, base=None):
    """True if `src` is an image this app uploaded under the base URL."""
    base = base if base is not None else image_base_url()
    if not base or not src or not src.startswith(base + '/'):
        return False
    return bool(_KEY_RE.match(src[len(base) + 1:]))


def is_allowed_width(value):
    """True for one of the editor's Small / Medium / Full widths."""
    return value in _ALLOWED_WIDTH_VALUES


def display_width(src, chosen=None):
    """Width to show one of our images at in the email: the size picked in
    the editor (`chosen`, a validated <img width>), else its stored width —
    never wider than the file itself or the content column. None if unknown."""
    m = _KEY_RE.match(src.rsplit('/', 1)[-1])
    if not m:
        return None
    stored = int(m.group(1))
    target = int(chosen) if chosen and is_allowed_width(chosen) else EMAIL_CONTENT_WIDTH
    return min(stored, target, EMAIL_CONTENT_WIDTH)
