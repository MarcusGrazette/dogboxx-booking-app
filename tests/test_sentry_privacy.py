"""Sentry is a third party: it must never receive what people submit.

/privacy describes what it does get. The SDK's defaults would send form and JSON bodies
(addresses, pickup notes) with every event. Performance tracing is off."""
import uuid

import pytest
import sentry_sdk
from flask import Flask, request

from app import create_app
from config import TestingConfig


@pytest.fixture
def init_kwargs(monkeypatch):
    """The options create_app() passes to sentry_sdk.init (never called for real).
    Stops create_app() there: a second full app can't be built in one process."""
    seen = {}

    class _Stop(Exception):
        pass

    def fake_init(**kwargs):
        seen.update(kwargs)
        raise _Stop

    with monkeypatch.context() as m:
        m.setattr(TestingConfig, 'SENTRY_DSN', 'https://key@sentry.invalid/1')
        m.setattr(sentry_sdk, 'init', fake_init)
        with pytest.raises(_Stop):
            create_app('testing')
    return seen


def test_privacy_options(init_kwargs):
    assert init_kwargs['send_default_pii'] is False
    assert init_kwargs['include_local_variables'] is False
    assert init_kwargs['max_request_body_size'] == 'never'
    assert 'traces_sample_rate' not in init_kwargs
    assert 'traces_sampler' not in init_kwargs


def test_submitted_data_never_reaches_an_event(init_kwargs):
    """Drives the real SDK with the app's options, capturing instead of sending."""
    events = []
    # Generated, because events quote the source lines around an error.
    secret = uuid.uuid4().hex

    def capture(event, hint):
        events.append(event)

    with sentry_sdk.isolation_scope():
        try:
            sentry_sdk.init(**init_kwargs, before_send=capture, before_send_transaction=capture)
            probe = Flask('probe')
            probe.config['PROPAGATE_EXCEPTIONS'] = False  # a 500, even under FLASK_DEBUG

            @probe.post('/ok')
            def ok():
                return request.form['pickup_instructions'][:0]

            @probe.post('/boom')
            def boom():
                request.get_json()
                raise RuntimeError('boom')

            client = probe.test_client()
            # A caller asking for a trace must not get one either.
            client.post('/ok', data={'pickup_instructions': secret},
                        headers={'sentry-trace': f'{uuid.uuid4().hex}-{uuid.uuid4().hex[:16]}-1'})
            client.post('/boom', json={'client_notes': secret})
        finally:
            sentry_sdk.init()  # back to disabled for the rest of the run

    assert {e.get('type', 'error') for e in events} == {'error'}  # no traces
    assert secret not in repr(events)
