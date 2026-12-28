"""The public /help guide and /privacy policy: they render, the help
screenshots exist, contact links go where their text says, and clients
can reach both (avatar menu, footer, even mid-onboarding)."""
import os
import re

import pytest

from app import db
from app.models import Client
from tests.conftest import login, make_user

HELP_IMAGES = re.compile(r'<img src="/static/(help/[^"]+)"')


def _html(client, path='/help'):
    resp = client.get(path)
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def test_help_page_renders_without_login(client):
    assert 'Help &amp; User Guide' in _html(client)


def test_privacy_page_renders_without_login(client):
    html = _html(client, '/privacy')
    assert 'Privacy policy' in html
    for heading in ('Your data is stored securely', 'Who else handles your data', 'Caching', 'Cookies',
                    'Resend', 'Sentry'):
        assert heading in html


def test_help_privacy_stub_links_to_privacy_page(client):
    html = _html(client)
    # Old /help#privacy links still land on a section that points onward.
    assert 'id="privacy"' in html
    assert 'href="/privacy"' in html


def test_every_screenshot_exists_and_is_served(client, app):
    files = HELP_IMAGES.findall(_html(client))
    assert len(files) == 9
    for path in files:
        assert os.path.isfile(os.path.join(app.static_folder, path)), path
        assert client.get('/static/' + path).status_code == 200, path


def test_no_screenshot_placeholders_left(client):
    assert 'help-screenshot-placeholder' not in _html(client)


def test_every_contents_link_has_a_target(client):
    html = _html(client)
    ids = set(re.findall(r'id="([^"]+)"', html))
    targets = set(re.findall(r'href="#([^"]+)"', html))
    assert targets, 'expected in-page links'
    assert targets <= ids, targets - ids


@pytest.mark.parametrize('path', ['/help', '/privacy'])
def test_mailto_links_match_their_text(client, path):
    links = re.findall(r'href="mailto:([^"]+)"[^>]*>([^<]+)</a>', _html(client, path))
    if path == '/privacy':
        assert links
    for address, text in links:
        assert address == text.strip()


def test_footer_links_help_and_privacy(client):
    html = _html(client, '/get-started')
    assert 'href="/help"' in html
    assert 'href="/privacy"' in html


def test_client_avatar_menu_links_help(logged_in_client):
    html = logged_in_client.get('/profile').get_data(as_text=True)
    assert re.search(r'href="/help"[^>]*>\s*<i class="bi bi-question-circle', html)


@pytest.mark.parametrize('path', ['/help', '/privacy'])
def test_client_mid_onboarding_can_read_help_and_privacy(client, path):
    user = make_user(email='onboarding@test.dogboxx.org')
    db.session.add(Client(user_id=user.id, onboarding_completed=False))
    db.session.commit()
    login(client, user.email)
    resp = client.get(path)
    assert resp.status_code == 200
    # ...while the rest of the app still sends them to onboarding.
    assert client.get('/profile').status_code == 302
