"""Shared image upload processing utilities."""

import logging
import os
import uuid
from pathlib import Path

import gevent
from flask import current_app, jsonify, url_for
from PIL import Image
from werkzeug.utils import secure_filename

from app import db

ALLOWED_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif'}
MAX_SIZE = (800, 800)
CROPPED_SIZE = (400, 400)  # square output for cropper uploads

# Pillow only *errors* above 2x its default limit (~178M px) and merely warns
# in between — a ~200M-pixel PNG compresses to well under our 10MB upload cap
# yet fully decodes to ~600MB resident, an OOM kill on a Railway container.
# Cap well past any real phone camera (50MP) so oversized inputs raise
# DecompressionBombError instead, which the try/excepts below already turn
# into a clean ValueError.
Image.MAX_IMAGE_PIXELS = 50_000_000

# Image.open() picks a decoder by sniffing the file's bytes, not its name, so
# without this a TIFF/BMP/etc. renamed .jpg reaches that format's decoder —
# where most of Pillow's parser CVEs live. Restrict decoding to the formats we
# actually accept; anything else raises UnidentifiedImageError, which the
# try/excepts below turn into "Invalid image file".
PIL_FORMATS = ("JPEG", "PNG", "GIF")


def subfolder_dir(subfolder):
    """On-disk folder for an upload subfolder ('dogs', 'profiles',
    'pickup_notes'). UPLOAD_FOLDER is always <uploads>/dogs, so every
    subfolder is a sibling of it."""
    return os.path.join(os.path.dirname(current_app.config["UPLOAD_FOLDER"]), subfolder)


def _r2_client():
    """Return (client, bucket) for the R2 uploads backup, or None when R2
    isn't configured (local dev / CI)."""
    import boto3
    from botocore.client import Config

    endpoint = os.environ.get('R2_ENDPOINT_URL')
    key_id   = os.environ.get('R2_ACCESS_KEY_ID')
    secret   = os.environ.get('R2_SECRET_ACCESS_KEY')
    bucket   = os.environ.get('R2_BUCKET_UPLOADS', 'dogboxx-uploads-backup')

    if not all([endpoint, key_id, secret]):
        return None

    client = boto3.client(
        's3',
        endpoint_url=endpoint,
        aws_access_key_id=key_id,
        aws_secret_access_key=secret,
        # Bounds how long a single R2 call can run. Callers run off the
        # request path so nobody's waiting on it, but an unbounded call still
        # pins a greenlet + open socket for the botocore default (~60s
        # connect + 60s read, plus retries) — under a sustained R2 outage that
        # accumulates across every upload. One attempt is enough: a missed
        # backup is caught by reconcile-uploads, and a missed delete only
        # leaves an orphan it already reports as expected noise.
        config=Config(
            signature_version='s3v4',
            connect_timeout=3, read_timeout=10,
            retries={'max_attempts': 1},
        ),
        region_name='auto',
    )
    return client, bucket


def _backup_to_r2(local_path, r2_key):
    """Copy a saved file to the R2 backup bucket. Best-effort — never raises."""
    try:
        r2 = _r2_client()
        if r2 is None:
            return
        client, bucket = r2
        client.upload_file(local_path, bucket, r2_key)
        logging.info(f"R2 backup: {r2_key}")
    except Exception as e:
        logging.warning(f"R2 backup failed for {r2_key}: {e}")


def _delete_from_r2(r2_key):
    """Remove a file's R2 backup copy. Best-effort — never raises."""
    try:
        r2 = _r2_client()
        if r2 is None:
            return
        client, bucket = r2
        client.delete_object(Bucket=bucket, Key=r2_key)
        logging.info(f"R2 backup deleted: {r2_key}")
    except Exception as e:
        logging.warning(f"R2 backup delete failed for {r2_key}: {e}")


def delete_replaced_photo(filename, subfolder):
    """Delete a photo that has just been replaced: the file on disk and its
    R2 backup copy. Never raises — the new photo is already saved, so a
    failed cleanup must not turn the upload into an error.

    Call only AFTER the commit that stops referencing `filename`: deleting
    first would lose the photo if that commit then failed. replace_photo()
    also calls it the other way round — on the NEW file when its commit
    fails (guarded by a `committed` flag, since an exception after a
    successful commit must not delete the photo just saved). The R2 copy has to
    go too, not just the local file — scripts/start.sh's disaster-recovery
    restore copies every R2 object back onto an empty volume.

    Args:
        filename:  The old column value (e.g. dog.pic before the update).
                   None/empty is a no-op (there was no previous photo).
        subfolder: 'dogs', 'profiles' or 'pickup_notes' — the folder the
                   photo was saved into by process_*_photo.
    """
    if not filename:
        return
    # Bundled fallback images (seeded by start.sh) are shared, never per-row.
    if filename.startswith('default-'):
        return

    # One broad except, not a list of expected errors: a malformed stored
    # name (e.g. an embedded NUL) makes realpath()/remove() raise ValueError,
    # not OSError, and every caller sits inside a try whose handler rolls
    # back and returns 500 — on a photo that has already been committed.
    try:
        target_dir = os.path.realpath(subfolder_dir(subfolder))
        path = os.path.realpath(os.path.join(target_dir, filename))
        # A stored filename is always a bare UUID name we generated — anything
        # resolving outside its folder (`../`, an absolute path) is refused.
        if os.path.dirname(path) != target_dir:
            logging.warning(f"Refused to delete photo outside {subfolder}/: {filename!r}")
            return

        try:
            os.remove(path)
            logging.info(f"Deleted photo ({subfolder}): {filename}")
        except FileNotFoundError:
            pass  # already gone — still clear the R2 copy below

        gevent.spawn(_delete_from_r2, f"{subfolder}/{filename}")
    except Exception as e:
        logging.warning(f"Could not delete photo {subfolder}/{filename!r}: {e}")


def replace_photo(obj, attr, file_storage, *, subfolder, cropped, log_label,
                  error_key='error', log_change=None):
    """Save an uploaded photo onto `obj.<attr>` and return the JSON response
    for the upload routes: process the file, set the column, commit, THEN
    delete the replaced photo (see delete_replaced_photo for the ordering).

    cropped:    True for a Cropper.js blob (process_cropped_photo), False for
                an arbitrary upload (process_dog_photo).
    log_label:  What was updated, for the log lines ("Profile photo for ...").
    error_key:  'error' (client/walker JS) or 'message' (admin JS) — the key
                each page's JS reads the failure text from.
    log_change: Optional callable(old_filename, new_filename), run before the
                commit — e.g. record_admin_action for the activity feed.

    A pickup-notes photo's URL is the private media route, never /static.
    """
    # Only the image processing can be a bad upload (ValueError → 400, nothing
    # saved yet). Anything after it is a server error: rolled back, and the
    # new file discarded unless the commit already went through.
    try:
        if cropped:
            filename = process_cropped_photo(file_storage, subfolder=subfolder)
        else:
            filename = process_dog_photo(file_storage, subfolder=subfolder)
    except ValueError as e:
        return jsonify(success=False, **{error_key: str(e)}), 400
    if not filename:
        return jsonify(success=False, **{error_key: "Empty file"}), 400

    committed = False
    try:
        old_filename = getattr(obj, attr)
        setattr(obj, attr, filename)
        if log_change:
            log_change(old_filename, filename)
        db.session.commit()
        committed = True
        delete_replaced_photo(old_filename, subfolder)

        if subfolder == 'pickup_notes':
            url = url_for('media.pickup_photo', filename=filename)
        else:
            url = url_for('static', filename=f'uploads/{subfolder}/{filename}')
        logging.info(f"{log_label} updated: {filename}")
        return jsonify(success=True, url=url), 200

    except Exception as e:
        db.session.rollback()
        if not committed:
            delete_replaced_photo(filename, subfolder)  # the unsaved new file
        logging.exception(f"Error saving {log_label}: {e}")
        return jsonify(success=False, **{error_key: "Server error saving photo"}), 500


def process_dog_photo(file_storage, subfolder=None):
    """Process and save an uploaded dog photo.

    Validates the image, strips EXIF metadata, resizes, and saves
    with a UUID filename.

    Args:
        file_storage: A werkzeug FileStorage object from request.files
        subfolder:    Upload sub-directory under static/uploads/. Defaults to
                      None, which uses UPLOAD_FOLDER directly (the 'dogs'
                      folder) — pass e.g. 'pickup_notes' to save elsewhere.

    Returns:
        The saved filename (e.g. 'abc123.jpg'), or None if no file provided.

    Raises:
        ValueError: If the file is invalid or unsupported format.
    """
    if not file_storage or not file_storage.filename:
        return None

    # 1. Verify it's a valid image
    try:
        img = Image.open(file_storage, formats=PIL_FORMATS)
        img.verify()
        file_storage.seek(0)
    except Exception as err:
        raise ValueError("Invalid image file") from err

    # 2. Check allowed extensions
    file_extension = Path(secure_filename(file_storage.filename)).suffix.lower()
    if file_extension not in ALLOWED_EXTENSIONS:
        raise ValueError("Unsupported file format. Use JPG, PNG, or GIF.")

    # 3. Re-open and resize. Pillow only writes EXIF to the output file when an
    #    `exif=` kwarg is passed to save() — since we never pass one, this also
    #    strips all metadata, without needing to copy pixel data through a fresh
    #    Image object.
    img = Image.open(file_storage, formats=PIL_FORMATS)
    img.thumbnail(MAX_SIZE, Image.LANCZOS)

    # 4. Save with a UUID filename
    unique_filename = f"{uuid.uuid4()}{file_extension}"
    subfolder = subfolder or "dogs"
    target_dir = subfolder_dir(subfolder)
    os.makedirs(target_dir, exist_ok=True)
    upload_path = os.path.join(target_dir, unique_filename)

    format_map = {
        '.png': ('PNG', {}),
        '.jpg': ('JPEG', {'quality': 85}),
        '.jpeg': ('JPEG', {'quality': 85}),
        '.gif': ('GIF', {}),
    }
    fmt, kwargs = format_map[file_extension]
    img.save(upload_path, fmt, **kwargs)

    logging.info(f"Saved dog photo ({subfolder}): {unique_filename}")
    # Off the request path: the local save above is what the caller waits on;
    # R2 is a best-effort backup and shouldn't hold up the response.
    gevent.spawn(_backup_to_r2, upload_path, f"{subfolder}/{unique_filename}")
    return unique_filename


def process_cropped_photo(file_storage, subfolder='dogs'):
    """Process and save a pre-cropped photo from a Cropper.js canvas blob.

    The canvas always outputs a square JPEG blob with no EXIF metadata.
    This function resizes to CROPPED_SIZE, converts RGBA→RGB if needed,
    and saves as JPEG.

    Args:
        file_storage: A werkzeug FileStorage object (blob from canvas.toBlob).
        subfolder:    Upload sub-directory under static/uploads/ (default 'dogs').
                      Use 'profiles' for user profile photos.

    Returns:
        The saved filename (e.g. 'abc123.jpg'), or None if no file provided.

    Raises:
        ValueError: If the file is not a valid image.
    """
    if not file_storage:
        return None

    # Verify it's a real image
    try:
        img = Image.open(file_storage, formats=PIL_FORMATS)
        img.verify()
        file_storage.seek(0)
    except Exception as err:
        raise ValueError("Invalid image file") from err

    # Re-open (verify() closes the file)
    img = Image.open(file_storage, formats=PIL_FORMATS)

    # Canvas may output RGBA — flatten onto a white background before saving JPEG
    if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
        background = Image.new('RGB', img.size, (27, 27, 27))  # #1B1B1B to match app theme
        background.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
        img = background
    elif img.mode != 'RGB':
        img = img.convert('RGB')

    # Resize to square output size
    img = img.resize(CROPPED_SIZE, Image.LANCZOS)

    target_dir = subfolder_dir(subfolder)
    os.makedirs(target_dir, exist_ok=True)

    unique_filename = f"{uuid.uuid4()}.jpg"
    upload_path = os.path.join(target_dir, unique_filename)
    img.save(upload_path, 'JPEG', quality=88, optimize=True)

    logging.info(f"Saved cropped photo ({subfolder}): {unique_filename}")
    # Off the request path: the local save above is what the caller waits on;
    # R2 is a best-effort backup and shouldn't hold up the response.
    gevent.spawn(_backup_to_r2, upload_path, f"{subfolder}/{unique_filename}")
    return unique_filename
