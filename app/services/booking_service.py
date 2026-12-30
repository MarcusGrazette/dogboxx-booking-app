"""Booking creation service — canonical path for all new booking creation.

Every booking creation site must use create_booking() so that:
  1. The advisory lock is acquired before the capacity check (no TOCTOU race).
  2. record_booking_created() is always called, writing the audit row.
  3. The shared batch_id ties the creation BSC row to any immediate auto-confirm
     BSC row, which the activity feed uses to suppress the spurious "Requested"
     entry when a booking is immediately confirmed (CLAUDE.md §batch_id rule).

Callers remain responsible for notifications — notification wording and grouping
differ enough between client/admin and single/bulk paths that embedding them here
would require complex parameterisation with no real benefit.
"""

import logging
import uuid
from dataclasses import dataclass, field
from types import SimpleNamespace

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from app import db
from app.models import Booking, Dog, ServiceType, Walker
from app.capacity import (
    acquire_booking_lock,
    check_availability,
    auto_assign_walker,
    get_available_walkers,
    is_slot_frozen,
)
from app.utils.booking_status import record_booking_created, transition_booking


class CapacityError(Exception):
    """Raised when a slot has no walkers and no waitlist (hard reject)."""


class DeletedDogError(CapacityError):
    """Raised when the dog has been deleted (app/utils/deletion.py).

    A subclass of CapacityError so every creation site's existing handler
    already refuses it with this message. The pages hide deleted dogs; this is
    the backstop for a stale form or a hand-built request."""


def create_booking(
    *,
    dog,
    user_id,
    date,
    slot,
    service,
    actor_id,
    batch_id,
    auto_confirm=True,
    admin_override=False,
    same_day=False,
    created_by_id=None,
):
    """Lock → capacity-check → create → flush → audit → optional auto-assign.

    Returns ``(booking, auto_confirmed: bool)``. Never commits; caller must commit.

    Raises CapacityError if the slot has no walkers and no waitlist, and
    DeletedDogError (a CapacityError) if the dog has been deleted.

    Parameters
    ----------
    dog             Dog model instance. Only .id is read.
    user_id         Owner of the booking (the client the booking is *for*).
    date            datetime.date the booking is on.
    slot            'Morning' or 'Afternoon'.
    service         ServiceType instance for this booking. Only .id and .slug are read.
    actor_id        User.id of the person performing the action (audit / BSC row).
    batch_id        Shared hex string for this request; ties the creation BSC row to
                    any immediate auto-confirm BSC row so the activity feed can group.
    auto_confirm    If True and capacity is available and not same_day and not drop-in
                    and the slot isn't frozen (SlotFreeze), attempt auto-assign and
                    transition to 'confirmed'.
    admin_override  Passed through to check_availability; lets admins book past/closed dates.
    same_day        Forces initial status to 'requested' (no waitlist, no auto-assign).
    created_by_id   Set to the admin's user_id when booking on behalf of a client.
    """
    acquire_booking_lock(service.slug, date, slot)
    # Lock the dog row and read deleted_at from the DB, not the in-memory
    # object: the delete route holds this same row lock while it checks for
    # upcoming bookings, so a booking racing a delete either commits first
    # (and the delete sees it and refuses) or waits and sees deleted_at here.
    # Lock order stays advisory → row. A plain column select, so it doesn't
    # refresh the caller's Dog object.
    deleted_at = (
        db.session.query(Dog.deleted_at)
        .filter(Dog.id == dog.id)
        .with_for_update()
        .scalar()
    )
    if deleted_at is not None:
        raise DeletedDogError("This dog has been deleted and can't be booked.")
    # Fetched once, under the lock, for both the capacity check and auto-assign.
    # Never the admin-override list: that includes walkers who are off.
    walkers = get_available_walkers(date, slot) if service.slug == ServiceType.WALK else None
    available, can_waitlist, capacity_msg = check_availability(
        service, date, slot, admin_override=admin_override, walkers=walkers
    )
    # same_day bookings bypass the no-walkers hard reject — owner assigns manually.
    if not available and not can_waitlist and not same_day:
        raise CapacityError(capacity_msg)

    # same_day bookings always land as 'requested' (no waitlist, manual admin review).
    # Otherwise: waitlisted when full, requested when capacity is available.
    initial_status = 'requested' if (same_day or available) else 'waitlisted'

    booking = Booking(
        user_id=user_id,
        dog_id=dog.id,
        service_type_id=service.id,
        date=date,
        slot=slot,
        status=initial_status,
        created_by_id=created_by_id,
    )
    db.session.add(booking)
    db.session.flush()  # populate booking.id before the audit row
    record_booking_created(booking, actor_id=actor_id, batch_id=batch_id)

    auto_confirmed = False
    is_drop_in = (service.slug == ServiceType.DROP_IN)
    if auto_confirm and available and not same_day and not is_drop_in and not is_slot_frozen(date, slot):
        walker, already_assigned = auto_assign_walker(
            date, slot, service_slug=service.slug, walkers=walkers)
        if walker:
            transition_booking(
                booking, 'confirmed',
                actor_id=actor_id,
                walker_id=walker.id,
                batch_id=batch_id,
            )
            booking.pickup_order = already_assigned + 1  # end of their lane
            auto_confirmed = True

    return booking, auto_confirmed


# Statuses that don't hold a slot — the complement of the partial unique index
# on (dog_id, date, slot) in models.py, so "already booked" here matches what
# the index would refuse. ('completed' is a fossil label; kept to match it.)
_FREE_STATUSES = ('cancelled', 'rejected', 'completed')


@dataclass
class SeriesResult:
    """What create_booking_series() did. `made` holds the saved bookings in the
    order made, for the caller's notify_created(); `failed` means it stopped part-way."""
    made: list = field(default_factory=list)
    confirmed: int = 0
    requested: int = 0
    waitlisted: int = 0
    skipped: int = 0
    failed: bool = False


def create_booking_series(pairs, *, dog, user_id, service, actor_id, by_admin=False):
    """Create one booking per (date, slot) pair — the shared loop behind the
    client /recurring_booking and admin /recurring_for_dog routes.

    Callers validate their own input, build `pairs` (unique, in order), cap the
    size with MAX_RECURRING_SERIES, and send the notifications for
    `result.made` afterwards (notify_created, then commit).

    - A pair the dog already holds in any service is skipped, as is one that
      create_booking() refuses (CapacityError) or that loses a duplicate race
      (IntegrityError from the unique index).
    - Commits after each booking: create_booking()'s advisory lock is
      transaction-scoped, so one long transaction would hold every lock in the
      series until the end, blocking other bookings on those slots.
    - An unexpected error stops the series with `failed=True`; what was
      committed stays (retrying the same range skips it and books the rest).
    - by_admin: an admin booking on the client's behalf — may book closed
      dates (admin_override) and records the admin as created_by.
    - One batch_id for the series, so the activity feed groups it.
    """
    result = SeriesResult()
    if not pairs:
        return result

    # One query for the dog's existing bookings across the whole range, not one
    # per pair. A booking made by someone else meanwhile is still caught by the
    # unique index (the IntegrityError branch below).
    dates = [d for d, _ in pairs]
    taken = set(
        db.session.query(Booking.date, Booking.slot)
        .filter(Booking.dog_id == dog.id,
                Booking.date.between(min(dates), max(dates)),
                Booking.status.notin_(_FREE_STATUSES))
        .all()
    )
    batch_id = uuid.uuid4().hex

    # Every commit below expires all loaded objects, so passing the real dog and
    # service would re-SELECT both for each booking. create_booking() reads only
    # these fields (and re-reads the dog's deleted_at itself, under its lock).
    dog = SimpleNamespace(id=dog.id)
    service = SimpleNamespace(id=service.id, slug=service.slug)
    made_ids = []

    try:
        for d, slot in pairs:
            if (d, slot) in taken:
                result.skipped += 1
                continue
            try:
                booking, _ = create_booking(
                    dog=dog, user_id=user_id, date=d, slot=slot, service=service,
                    actor_id=actor_id, batch_id=batch_id,
                    admin_override=by_admin,
                    created_by_id=actor_id if by_admin else None,
                )
            except (CapacityError, IntegrityError):
                db.session.rollback()
                result.skipped += 1
                continue

            # Read before the commit, which expires every loaded object.
            booking_id = booking.id
            if booking.status == 'confirmed':
                result.confirmed += 1
            elif booking.status == 'waitlisted':
                result.waitlisted += 1
            else:
                result.requested += 1

            db.session.commit()
            taken.add((d, slot))
            made_ids.append(booking_id)
    except Exception:
        db.session.rollback()
        logging.exception("Recurring booking series failed part-way")
        result.failed = True

    # One query for everything notify_created() reads, instead of one per
    # booking to refresh what the commits expired.
    if made_ids:
        result.made = (
            Booking.query
            .filter(Booking.id.in_(made_ids))
            .options(joinedload(Booking.dog), joinedload(Booking.service_type),
                     joinedload(Booking.walker).joinedload(Walker.user))
            .order_by(Booking.id)
            .all()
        )
    return result
