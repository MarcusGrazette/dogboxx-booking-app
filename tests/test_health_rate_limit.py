"""/health must be exempt from the per-IP default rate limits.

Railway probes /health every 30s from one internal IP, so the default
"200 per day, 50 per hour" turned every probe into a 429 within hours.

The test app runs with RATELIMIT_ENABLED = False, which stops flask-limiter
from registering its request hook at all, so hammering the endpoint here would
pass with or without the exemption. Ask the limiter's own exemption lookup
instead, with a control endpoint to prove the lookup isn't vacuous.
"""
from flask_limiter import ExemptionScope

from app import limiter


def _scope(app, endpoint, blueprint=None):
    return limiter.limit_manager.exemption_scope(app, endpoint, blueprint)


def test_health_is_exempt_from_default_limits(app):
    assert _scope(app, 'health') & ExemptionScope.DEFAULT


def test_ordinary_public_page_is_not_exempt(app):
    assert not _scope(app, 'client.privacy_page', 'client') & ExemptionScope.DEFAULT

