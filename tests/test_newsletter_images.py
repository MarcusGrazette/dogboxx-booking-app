"""Newsletter images (FEATURES #103).

- Upload: admin-only, validated, oriented, metadata stripped, resized, sent
  to the public bucket (R2 faked — no network) under a key carrying its size.
- Sanitizer: only the newsletter keeps <img>, and only our own uploads.
- Email: images get inline sizing and an Outlook width.
- Send guard: while images are on the r2.dev test address, a real send with
  images is refused (draft handed back); test sends and text-only sends work.
- CSP lets the editor display images from the bucket's origin.
"""
import io
import re
from html.parser import HTMLParser

import pytest
from PIL import Image

from app import db
from app.models import Client
from app.utils import newsletter_images as ni
from app.utils.email import _email_safe_images
from app.utils.sanitize import (clean_newsletter_or_none, sanitize_newsletter_html,
                                sanitize_rich_text)
from tests.conftest import make_user

TEST_BASE = 'https://pub-0123abcd.r2.dev'
LIVE_BASE = 'https://img.dogboxx.org'
KEY = 'a' * 32 + '-800x600.jpg'


def _env(monkeypatch, base=TEST_BASE):
    monkeypatch.setenv('NEWSLETTER_R2_BUCKET', 'dogboxx-newsletter-images')
    monkeypatch.setenv('NEWSLETTER_R2_ACCESS_KEY_ID', 'key')
    monkeypatch.setenv('NEWSLETTER_R2_SECRET_ACCESS_KEY', 'secret')
    monkeypatch.setenv('NEWSLETTER_R2_ENDPOINT_URL', 'https://acct.eu.r2.cloudflarestorage.com')
    monkeypatch.setenv('NEWSLETTER_IMAGE_BASE_URL', base)


class FakeR2:
    def __init__(self, fail=False):
        self.puts, self.fail = [], fail

    def put_object(self, **kwargs):
        if self.fail:
            raise ConnectionError('R2 down')
        self.puts.append(kwargs)


@pytest.fixture
def fake_r2(monkeypatch):
    r2 = FakeR2()
    monkeypatch.setattr(ni, '_client', lambda settings: r2)
    return r2


def _image(fmt='JPEG', size=(2400, 1600), mode='RGB', exif_orientation=None):
    img = Image.new(mode, size, (200, 30, 150) if mode == 'RGB' else (200, 30, 150, 128))
    buf = io.BytesIO()
    kwargs = {}
    if exif_orientation:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        kwargs['exif'] = exif
    img.save(buf, fmt, **kwargs)
    buf.seek(0)
    return buf


class _Upload:
    """Minimal FileStorage stand-in for process_image."""
    def __init__(self, buf, filename='photo.jpg'):
        self._buf, self.filename = buf, filename

    def read(self, *a):
        return self._buf.read(*a)

    def seek(self, *a):
        return self._buf.seek(*a)

    def tell(self):
        return self._buf.tell()


# ── Processing ───────────────────────────────────────────────────────────────

class TestProcessImage:
    def test_large_photo_resized_to_max_width_as_jpeg(self):
        data, ext, w, h = ni.process_image(_Upload(_image(size=(2400, 1600))))
        assert (ext, w, h) == ('jpg', 1200, 800)
        out = Image.open(io.BytesIO(data))
        assert out.format == 'JPEG'
        assert not out.getexif()  # metadata (e.g. location) stripped

    def test_exif_rotation_applied_before_stripping(self):
        # Orientation 6 = rotate 90° clockwise: a landscape file shot portrait.
        _, _, w, h = ni.process_image(_Upload(_image(size=(1000, 500), exif_orientation=6)))
        assert (w, h) == (500, 1000)

    def test_transparent_png_stays_png(self):
        _, ext, _, _ = ni.process_image(_Upload(_image('PNG', (300, 100), 'RGBA'), 'logo.png'))
        assert ext == 'png'

    def test_opaque_png_with_alpha_channel_becomes_jpeg(self):
        # The browser's crop step gives every PNG an alpha channel.
        buf = io.BytesIO()
        Image.new('RGBA', (400, 300), (200, 30, 150, 255)).save(buf, 'PNG')
        buf.seek(0)
        data, ext, _, _ = ni.process_image(_Upload(buf, 'photo.png'))
        assert ext == 'jpg'
        assert Image.open(io.BytesIO(data)).format == 'JPEG'

    def test_gif_becomes_jpeg(self):
        _, ext, _, _ = ni.process_image(_Upload(_image('GIF', (300, 200)), 'a.gif'))
        assert ext == 'jpg'

    def test_small_image_not_upscaled(self):
        _, _, w, h = ni.process_image(_Upload(_image(size=(400, 300))))
        assert (w, h) == (400, 300)

    @pytest.mark.parametrize('payload', [b'not an image', b''])
    def test_non_image_rejected(self, payload):
        with pytest.raises(ValueError):
            ni.process_image(_Upload(io.BytesIO(payload)))

    def test_disguised_bmp_rejected(self):
        buf = io.BytesIO()
        Image.new('RGB', (10, 10)).save(buf, 'BMP')
        buf.seek(0)
        with pytest.raises(ValueError):
            ni.process_image(_Upload(buf, 'sneaky.jpg'))


# ── Upload ───────────────────────────────────────────────────────────────────

class TestUploadImage:
    def test_uploads_public_immutable_object_and_returns_url(self, monkeypatch, fake_r2):
        _env(monkeypatch)
        url = ni.upload_image(_Upload(_image(size=(1600, 900))))
        put = fake_r2.puts[0]
        assert put['Bucket'] == 'dogboxx-newsletter-images'
        assert re.fullmatch(r'[0-9a-f]{32}-1200x675\.jpg', put['Key'])
        assert put['ContentType'] == 'image/jpeg'
        assert 'immutable' in put['CacheControl']
        assert url == f"{TEST_BASE}/{put['Key']}"
        assert ni.is_our_image(url)

    def test_not_configured(self, monkeypatch):
        monkeypatch.delenv('NEWSLETTER_IMAGE_BASE_URL', raising=False)
        with pytest.raises(RuntimeError):
            ni.upload_image(_Upload(_image()))

    def test_r2_failure_is_a_clean_error(self, monkeypatch):
        _env(monkeypatch)
        monkeypatch.setattr(ni, '_client', lambda s: FakeR2(fail=True))
        with pytest.raises(RuntimeError, match='Upload failed'):
            ni.upload_image(_Upload(_image()))


class TestUploadRoute:
    URL = '/admin/newsletter/images'

    def _post(self, client, buf=None, name='photo.jpg'):
        data = {}
        if buf is not None:
            data['image'] = (buf, name)
        return client.post(self.URL, data=data, content_type='multipart/form-data',
                           headers={'X-Requested-With': 'XMLHttpRequest'})

    def test_admin_upload_returns_url(self, monkeypatch, fake_r2, logged_in_admin):
        _env(monkeypatch)
        resp = self._post(logged_in_admin, _image())
        assert resp.status_code == 200
        assert resp.get_json()['url'].startswith(TEST_BASE + '/')

    def test_bad_file_is_400(self, monkeypatch, fake_r2, logged_in_admin):
        _env(monkeypatch)
        resp = self._post(logged_in_admin, io.BytesIO(b'nope'))
        assert resp.status_code == 400
        assert not fake_r2.puts

    def test_no_file_is_400(self, monkeypatch, fake_r2, logged_in_admin):
        _env(monkeypatch)
        assert self._post(logged_in_admin).status_code == 400

    def test_not_configured_is_503(self, monkeypatch, logged_in_admin):
        monkeypatch.delenv('NEWSLETTER_R2_BUCKET', raising=False)
        assert self._post(logged_in_admin, _image()).status_code == 503

    def test_r2_down_is_502(self, monkeypatch, logged_in_admin):
        _env(monkeypatch)
        monkeypatch.setattr(ni, '_client', lambda s: FakeR2(fail=True))
        assert self._post(logged_in_admin, _image()).status_code == 502

    def test_non_admin_cannot_upload(self, monkeypatch, fake_r2, logged_in_client):
        _env(monkeypatch)
        resp = self._post(logged_in_client, _image())
        assert resp.status_code in (302, 403)
        assert not fake_r2.puts

    def test_too_large_is_json_for_fetch(self, app, monkeypatch, fake_r2, logged_in_admin):
        _env(monkeypatch)
        monkeypatch.setitem(app.config, 'MAX_CONTENT_LENGTH', 1024)
        resp = self._post(logged_in_admin, _image())
        assert resp.status_code == 413
        assert resp.get_json()['success'] is False


# ── Sanitizer ────────────────────────────────────────────────────────────────

class TestNewsletterSanitizer:
    ours = f'{TEST_BASE}/{KEY}'

    def test_keeps_our_image_with_alt_strips_handlers(self):
        out = sanitize_newsletter_html(f'<img src="{self.ours}" alt="Rex" onerror="x()">', TEST_BASE)
        assert out == f'<img src="{self.ours}" alt="Rex">'

    @pytest.mark.parametrize('src', [
        'https://evil.example/pixel.gif',             # hotlink / tracking pixel
        'data:image/png;base64,AAAA',                 # Quill's default embed
        f'{TEST_BASE}/../{KEY}',                      # path games
        f'{TEST_BASE}/holiday.jpg',                   # not a key we generate
        f'{TEST_BASE}.evil.example/{KEY}',            # look-alike host
        f'{LIVE_BASE}/{KEY}',                         # a different (unconfigured) base
    ])
    def test_rejects_other_images_entirely(self, src):
        assert '<img' not in sanitize_newsletter_html(f'<p>Hi</p><img src="{src}">', TEST_BASE)

    def test_no_base_configured_means_no_images(self):
        assert '<img' not in sanitize_newsletter_html(f'<img src="{self.ours}">', '')

    def test_image_alone_counts_as_content(self):
        assert clean_newsletter_or_none(f'<p><br></p><img src="{self.ours}">', TEST_BASE)
        assert clean_newsletter_or_none('<p><br></p>', TEST_BASE) is None

    @pytest.mark.parametrize('width', ['165', '247', '494'])
    def test_keeps_small_medium_full_widths(self, width):
        out = sanitize_newsletter_html(f'<img src="{self.ours}" alt="" width="{width}">', TEST_BASE)
        assert f'width="{width}"' in out

    @pytest.mark.parametrize('width', ['9999', '100%', '200', '-1', '165px', ''])
    def test_strips_any_other_width(self, width):
        out = sanitize_newsletter_html(f'<img src="{self.ours}" alt="" width="{width}">', TEST_BASE)
        assert '<img' in out and 'width=' not in out

    def test_height_and_style_never_survive(self):
        out = sanitize_newsletter_html(
            f'<img src="{self.ours}" height="9000" style="width:2000px">', TEST_BASE)
        assert 'height=' not in out and 'style=' not in out

    @pytest.mark.parametrize('tag', [
        f'<img src="{TEST_BASE}/{KEY}" alt="Rex > Bella" width="247">',
        f'<img alt="Rex > Bella" src="{TEST_BASE}/{KEY}" width="247">',
    ])
    def test_angle_bracket_in_alt_keeps_the_tag_whole(self, tag):
        # Parsed, not byte-for-byte: nh3 versions differ on writing ">" as "&gt;".
        parsed = []

        class _P(HTMLParser):
            def handle_starttag(self, tag, attrs):
                parsed.append((tag, dict(attrs)))

            def handle_data(self, data):
                parsed.append(data)

        _P().feed(sanitize_newsletter_html(f'<p>{tag}</p>', TEST_BASE))
        assert parsed == [('p', {}), ('img', {'src': f'{TEST_BASE}/{KEY}', 'alt': 'Rex > Bella',
                                              'width': '247'})]

    @pytest.mark.parametrize('alt', ['a > b', 'x src=y', 'x src='])
    def test_rejected_image_leaves_nothing_whatever_its_alt(self, alt):
        html = f'<p>Hi<img src="https://evil.example/x.png" alt="{alt}" width="247"></p>'
        assert sanitize_newsletter_html(html, TEST_BASE) == '<p>Hi</p>'

    def test_shared_sanitizer_still_strips_images(self):
        # Daily Messages, broadcasts and client pickup notes stay image-free.
        assert '<img' not in sanitize_rich_text(f'<img src="{self.ours}">')


# ── Email markup ─────────────────────────────────────────────────────────────

class TestEmailSafeImages:
    def test_inline_sizing_and_outlook_width_capped_to_column(self):
        out = _email_safe_images(f'<p><img src="{TEST_BASE}/{KEY}" alt="Rex"></p>')
        assert 'width="494"' in out  # 800px stored, capped at the 494px column
        assert 'width:100%' in out and 'max-width:494px' in out and 'height:auto' in out
        assert 'alt="Rex"' in out

    @pytest.mark.parametrize('chosen', ['165', '247'])
    def test_small_and_medium_use_the_chosen_width(self, chosen):
        out = _email_safe_images(f'<img src="{TEST_BASE}/{KEY}" alt="" width="{chosen}">')
        assert f'width="{chosen}"' in out and f'max-width:{chosen}px' in out

    def test_angle_bracket_in_alt_keeps_alt_and_size(self):
        html = sanitize_newsletter_html(
            f'<p><img src="{TEST_BASE}/{KEY}" alt="Rex > Bella" width="247"></p>', TEST_BASE)
        out = _email_safe_images(html)
        assert 'alt="Rex &gt; Bella" width="247"' in out
        assert 'max-width:247px' in out
        assert re.sub(r'<[^>]*>', '', out) == ''  # no stray text

    def test_an_unexpected_width_falls_back_to_full(self):
        # Belt and braces: the sanitizer already drops it.
        out = _email_safe_images(f'<img src="{TEST_BASE}/{KEY}" alt="" width="9999">')
        assert 'width="494"' in out

    def test_chosen_size_never_stretches_a_small_file(self):
        out = _email_safe_images(f'<img src="{TEST_BASE}/{"c" * 32}-120x80.jpg" alt="" width="247">')
        assert 'width="120"' in out

    def test_narrow_image_keeps_its_own_width(self):
        out = _email_safe_images(f'<img src="{TEST_BASE}/{"b" * 32}-300x200.png" alt="">')
        assert 'width="300"' in out

    def test_newsletter_batch_applies_it(self, monkeypatch):
        sent = []
        monkeypatch.setenv('RESEND_API_KEY', 'test')
        monkeypatch.setattr('app.utils.email._send_batch_chunked',
                            lambda batch, label: sent.extend(batch) or {'sent': len(batch), 'failed': 0})
        from app.utils.email import send_newsletter_batch
        send_newsletter_batch('Hi', f'<p><img src="{TEST_BASE}/{KEY}" alt=""></p>',
                              [{'email': 'a@example.com', 'firstname': 'A', 'dog_name': 'Rex',
                                'unsubscribe_url': 'https://x/u'}])
        assert 'width="494"' in sent[0]['html']


# ── Send guard ───────────────────────────────────────────────────────────────

@pytest.fixture
def captured(monkeypatch):
    sent = []
    monkeypatch.setattr('app.utils.email.send_newsletter_batch',
                        lambda subject, html_template, recipients:
                        sent.append(html_template) or {'sent': len(recipients), 'failed': 0})
    return sent


@pytest.fixture
def subscriber():
    u = make_user(email='sub@example.com')
    u.email_marketing = True
    db.session.add(Client(user_id=u.id, onboarding_completed=True))
    db.session.commit()
    return u


class TestSendGuard:
    def _send(self, client, body):
        return client.post('/admin/newsletter', data={'subject': 'News', 'html_body': body})

    def test_images_on_test_address_refused_and_draft_returned(
            self, monkeypatch, captured, subscriber, logged_in_admin):
        _env(monkeypatch, TEST_BASE)
        resp = self._send(logged_in_admin, f'<p>Hello</p><img src="{TEST_BASE}/{KEY}" alt="Rex">')
        assert resp.status_code == 200
        assert captured == []
        html = resp.get_data(as_text=True)
        assert 'images are still on the test address' in html
        # The sanitized draft is handed back to the editor (JSON-escaped).
        assert KEY in html and '"draftHtml": "\\u003cp\\u003eHello' in html

    def test_text_only_newsletter_sends_while_on_test_address(
            self, monkeypatch, captured, subscriber, logged_in_admin):
        _env(monkeypatch, TEST_BASE)
        self._send(logged_in_admin, '<p>Just words</p>')
        assert len(captured) == 1

    def test_images_send_once_on_live_address(
            self, monkeypatch, captured, subscriber, logged_in_admin):
        _env(monkeypatch, LIVE_BASE)
        self._send(logged_in_admin, f'<img src="{LIVE_BASE}/{KEY}" alt="Rex" width="247">')
        assert len(captured) == 1 and KEY in captured[0]
        assert 'width="247"' in captured[0]  # the chosen size reaches the send

    def test_test_send_allowed_on_test_address(self, monkeypatch, captured, logged_in_admin):
        _env(monkeypatch, TEST_BASE)
        resp = logged_in_admin.post('/admin/newsletter/test', data={
            'subject': 'News', 'html_body': f'<img src="{TEST_BASE}/{KEY}" alt="">'})
        assert resp.status_code == 200 and resp.get_json()['success']
        assert KEY in captured[0]

    def test_page_shows_image_button_only_when_configured(self, monkeypatch, logged_in_admin):
        monkeypatch.delenv('NEWSLETTER_IMAGE_BASE_URL', raising=False)
        html = logged_in_admin.get('/admin/newsletter').get_data(as_text=True)
        assert 'id="imageModal"' not in html and 'cropperjs' not in html
        _env(monkeypatch)
        html = logged_in_admin.get('/admin/newsletter').get_data(as_text=True)
        assert 'id="imageModal"' in html and 'id="images-test-note"' in html
        assert 'cropperjs@1.6.2' in html  # crop tool loaded only when images are on
        # The page offers exactly the widths the sanitizer accepts.
        assert '"imageWidths": {"full": 494, "medium": 247, "small": 165}' in html
        _env(monkeypatch, LIVE_BASE)
        assert 'id="images-test-note"' not in logged_in_admin.get('/admin/newsletter').get_data(as_text=True)


# ── Address helpers + CSP ────────────────────────────────────────────────────

@pytest.mark.parametrize('base, test', [
    (TEST_BASE, True), (LIVE_BASE, False), ('https://r2.dev.example.com', False), ('', False),
])
def test_is_test_address(base, test):
    assert ni.is_test_address(base) is test


def test_csp_allows_the_image_origin(monkeypatch):
    from config import TestingConfig
    _env(monkeypatch, LIVE_BASE)
    csp = ni.csp_with_image_origin(TestingConfig.CSP)
    assert csp['img-src'].endswith(f"data: {LIVE_BASE}")
    assert LIVE_BASE not in TestingConfig.CSP['img-src']  # shared dict untouched
    monkeypatch.delenv('NEWSLETTER_IMAGE_BASE_URL')
    assert ni.csp_with_image_origin(TestingConfig.CSP) == TestingConfig.CSP


def test_create_app_applies_the_image_origin():
    # create_app can only run once per process (Flask-Session's table), so pin
    # the call site rather than booting a second app.
    import inspect
    import app as app_pkg
    assert 'csp_with_image_origin(app.config[\'CSP\'])' in inspect.getsource(app_pkg.create_app)
