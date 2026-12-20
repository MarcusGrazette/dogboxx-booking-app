"""The public /help page: it renders, its screenshots exist, and its
contact links go where their text says."""
import os
import re

HELP_IMAGES = re.compile(r'<img src="/static/(help/[^"]+)"')


def _html(client):
    resp = client.get('/help')
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def test_help_page_renders_without_login(client):
    assert 'Help &amp; User Guide' in _html(client)


def test_every_screenshot_exists_and_is_served(client, app):
    files = HELP_IMAGES.findall(_html(client))
    assert len(files) == 9
    for path in files:
        assert os.path.isfile(os.path.join(app.static_folder, path)), path
        assert client.get('/static/' + path).status_code == 200, path


def test_no_screenshot_placeholders_left(client):
    assert 'help-screenshot-placeholder' not in _html(client)


def test_mailto_links_match_their_text(client):
    links = re.findall(r'href="mailto:([^"]+)"[^>]*>([^<]+)</a>', _html(client))
    assert links
    for address, text in links:
        assert address == text.strip()
