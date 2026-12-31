"""
booking_service.create_booking_series — the one loop behind the client
/recurring_booking and admin /recurring_for_dog routes (issue #72).

Each route keeps its own input checks and date generation, then hands the
(date, slot) pairs here. These pin the shared behaviour: counts, skipping
slots the dog already has (any service), one batch_id per series, the admin
flags, a part-way failure keeping what was saved — and the query budget: "is
this slot already booked?" is one query per series, and each extra booking
costs a fixed, small number.
"""
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import event

from app import db as _db
from app.models import (
    Booking, BookingStatusChange, Dog, ServiceType, Walker, WalkerSchedule, WalkerUnavailability,
)
from app.services import booking_service
from app.services.booking_service import create_booking_series
from tests.conftest import login

MON = date(2099, 6, 1)                       # a Monday
WEEK = [MON + timedelta(days=i) for i in range(5)]


def _schedule(user, slots=('Morning', 'Afternoon')):
    walker = Walker.query.filter_by(user_id=user.id).one()   # walker_user made it
    for d in range(5):
        for s in slots:
            _db.session.add(WalkerSchedule(walker_id=walker.id, day_of_week=d,
                                           slot=s, active=True))
    _db.session.commit()
    return walker


def _drop_in_service():
    st = ServiceType(name='Drop In', slug=ServiceType.DROP_IN,
                     capacity_model='walker_assigned', slot_type='morning_afternoon',
                     requires_walker=True, default_max_capacity=6, active=True)
    _db.session.add(st)
    _db.session.commit()
    return st


class TestCreateBookingSeries:

    def test_creates_and_counts(self, app, client_user, dog, walker_user, service_type):
        _schedule(walker_user, slots=('Morning',))
        pairs = [(d, s) for d in WEEK[:2] for s in ('Morning', 'Afternoon')]

        result = create_booking_series(pairs, dog=dog, user_id=client_user.id,
                                       service=service_type, actor_id=client_user.id)

        # Morning has a walker → auto-confirmed; Afternoon has no walker at all,
        # so create_booking() refuses it (CapacityError) → skipped.
        assert (result.confirmed, result.requested, result.waitlisted, result.skipped) == (2, 0, 0, 2)
        assert result.failed is False
        assert len(result.made) == 2
        assert Booking.query.filter_by(dog_id=dog.id).count() == 2

    def test_full_slot_is_waitlisted(self, app, client_user, dog, walker_user, service_type):
        _schedule(walker_user, slots=('Morning',))
        service_type.default_max_capacity = 1
        other = Dog(name='Filler', breed='Mix')
        _db.session.add(other)
        _db.session.flush()
        _db.session.add(Booking(user_id=client_user.id, dog_id=other.id,
                                service_type_id=service_type.id, date=WEEK[0],
                                slot='Morning', status='confirmed'))
        _db.session.commit()

        result = create_booking_series([(d, 'Morning') for d in WEEK[:2]], dog=dog,
                                       user_id=client_user.id, service=service_type,
                                       actor_id=client_user.id)

        assert (result.confirmed, result.waitlisted) == (1, 1)
        assert [b.status for b in result.made] == ['waitlisted', 'confirmed']

    def test_skips_slots_the_dog_already_has_in_any_service(
            self, app, client_user, dog, walker_user, service_type):
        _schedule(walker_user)
        drop_in = _drop_in_service()
        _db.session.add_all([
            Booking(user_id=client_user.id, dog_id=dog.id, service_type_id=drop_in.id,
                    date=WEEK[0], slot='Morning', status='requested'),
            Booking(user_id=client_user.id, dog_id=dog.id, service_type_id=service_type.id,
                    date=WEEK[1], slot='Morning', status='cancelled'),
        ])
        _db.session.commit()

        result = create_booking_series([(d, 'Morning') for d in WEEK[:3]], dog=dog,
                                       user_id=client_user.id, service=service_type,
                                       actor_id=client_user.id)

        # Day 1 is taken by an active drop-in; day 2's cancelled walk doesn't count.
        assert (result.confirmed, result.skipped) == (2, 1)
        assert {b.date for b in result.made} == {WEEK[1], WEEK[2]}

    def test_one_batch_id_for_the_whole_series(
            self, app, client_user, dog, walker_user, service_type):
        _schedule(walker_user)
        create_booking_series([(d, 'Morning') for d in WEEK], dog=dog,
                              user_id=client_user.id, service=service_type,
                              actor_id=client_user.id)

        batch_ids = {r.batch_id for r in BookingStatusChange.query.all()}
        assert len(batch_ids) == 1 and None not in batch_ids

    def test_admin_series_records_the_admin(
            self, app, client_user, dog, admin_user, walker_user, service_type):
        _schedule(walker_user)
        result = create_booking_series([(WEEK[0], 'Morning')], dog=dog,
                                       user_id=client_user.id, service=service_type,
                                       actor_id=admin_user.id, by_admin=True)

        booking = result.made[0]
        assert booking.user_id == client_user.id
        assert booking.created_by_id == admin_user.id
        assert BookingStatusChange.query.filter_by(
            booking_id=booking.id, to_status='requested').one().changed_by_id == admin_user.id

    def test_drop_ins_are_never_auto_confirmed(
            self, app, client_user, dog, walker_user):
        walker = _schedule(walker_user)
        walker.does_drop_ins = True
        drop_in = _drop_in_service()

        result = create_booking_series([(d, 'Morning') for d in WEEK[:2]], dog=dog,
                                       user_id=client_user.id, service=drop_in,
                                       actor_id=client_user.id)

        assert (result.confirmed, result.requested) == (0, 2)

    def test_failure_part_way_keeps_what_was_saved(
            self, app, client_user, dog, walker_user, service_type):
        _schedule(walker_user)
        real = booking_service.create_booking
        calls = {'n': 0}

        def fail_third(**kwargs):
            calls['n'] += 1
            if calls['n'] == 3:
                raise RuntimeError('boom')
            return real(**kwargs)

        with patch.object(booking_service, 'create_booking', fail_third):
            result = create_booking_series([(d, 'Morning') for d in WEEK], dog=dog,
                                           user_id=client_user.id, service=service_type,
                                           actor_id=client_user.id)

        assert result.failed is True
        assert len(result.made) == 2
        assert Booking.query.filter_by(dog_id=dog.id).count() == 2

    def test_auto_confirmed_booking_joins_the_end_of_the_lane(
            self, app, client_user, dog, walker_user, service_type):
        walker = _schedule(walker_user)
        other = Dog(name='First', breed='Mix')
        _db.session.add(other)
        _db.session.flush()
        _db.session.add(Booking(user_id=client_user.id, dog_id=other.id, walker_id=walker.id,
                                service_type_id=service_type.id, date=WEEK[0],
                                slot='Morning', status='confirmed', pickup_order=1))
        _db.session.commit()

        result = create_booking_series([(d, 'Morning') for d in WEEK[:2]], dog=dog,
                                       user_id=client_user.id, service=service_type,
                                       actor_id=client_user.id)

        assert [(b.date, b.pickup_order) for b in result.made] == [(WEEK[0], 2), (WEEK[1], 1)]

    def test_admin_override_never_assigns_a_walker_who_is_off(
            self, app, client_user, dog, admin_user, walker_user, service_type):
        """The override lets an admin book a slot whose walkers are all off, but
        the walker list shared with auto-assign must still leave them out."""
        walker = _schedule(walker_user)
        _db.session.add(WalkerUnavailability(walker_id=walker.id, date=WEEK[0], slot='Morning'))
        _db.session.commit()

        result = create_booking_series([(WEEK[0], 'Morning')], dog=dog,
                                       user_id=client_user.id, service=service_type,
                                       actor_id=admin_user.id, by_admin=True)

        assert (result.confirmed, result.requested) == (0, 1)
        assert result.made[0].walker_id is None

    def test_empty_series(self, app, client_user, dog, service_type):
        result = create_booking_series([], dog=dog, user_id=client_user.id,
                                       service=service_type, actor_id=client_user.id)
        assert result.made == [] and result.failed is False


# ── One "already booked?" query per series, via both routes ────────────────────

def _existing_booking_lookups(statements):
    """Statements that look up this dog's own bookings (the per-slot "already
    booked?" check). Capacity queries filter by date/slot, never by dog."""
    return [s for s in statements
            if 'FROM bookings' in s and 'bookings.dog_id =' in s]


@pytest.fixture
def statements(app):
    seen = []

    def _on_execute(conn, cursor, statement, params, context, executemany):
        seen.append(statement)

    event.listen(_db.engine, 'before_cursor_execute', _on_execute)
    yield seen
    event.remove(_db.engine, 'before_cursor_execute', _on_execute)


class TestOneLookupPerSeries:

    def test_client_route(self, app, client, client_user, dog, walker_user, service_type,
                          statements):
        _schedule(walker_user)
        login(client, client_user.email)
        statements.clear()

        resp = client.post('/recurring_booking', json={
            'start_date': MON.isoformat(),
            'end_date': (MON + timedelta(days=13)).isoformat(),
            'slot': 'Both', 'frequency': 'daily', 'dog_id': dog.id})

        assert resp.get_json()['confirmed'] == 20
        assert len(_existing_booking_lookups(statements)) == 1

    def test_admin_route(self, app, client, client_user, dog, admin_user, walker_user,
                         service_type, statements):
        _schedule(walker_user)
        login(client, admin_user.email)
        statements.clear()

        resp = client.post('/admin/recurring_for_dog', json={
            'dog_id': dog.id, 'user_id': client_user.id,
            'start_date': MON.isoformat(),
            'end_date': (MON + timedelta(days=13)).isoformat(),
            'day_slots': [{'day': d, 'slot': s} for d in range(5)
                          for s in ('Morning', 'Afternoon')]})

        assert resp.get_json()['confirmed'] == 20
        assert len(_existing_booking_lookups(statements)) == 1


class TestQueriesPerBooking:

    def test_each_extra_booking_costs_a_fixed_number_of_queries(
            self, app, client, client_user, dog, walker_user, service_type, statements):
        """Whole request, notifications included: compare a 5- and a 10-booking
        series, so the fixed cost of a request cancels out. 14 = the lock, the
        dog row lock, closed/frozen checks, 4 for the walkers, 2 counts, and
        4 writes. Raise it only for a query each booking really needs."""
        _schedule(walker_user)
        login(client, client_user.email)

        def cost(start, days):
            statements.clear()
            resp = client.post('/recurring_booking', json={
                'start_date': start.isoformat(),
                'end_date': (start + timedelta(days=days - 1)).isoformat(),
                'slot': 'Morning', 'frequency': 'daily', 'dog_id': dog.id})
            return resp.get_json()['confirmed'], len(statements)

        made_5, queries_5 = cost(MON, 5)
        made_10, queries_10 = cost(MON + timedelta(days=28), 12)

        assert (made_5, made_10) == (5, 10)
        assert (queries_10 - queries_5) / 5 <= 14
