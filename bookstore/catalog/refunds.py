"""Giving money back: the only place that creates refunds and talks to Stripe about them.

A refund is saved in the same transaction as the cancellation or the received books and is sent after the commit.
What could not be sent at once is repeated by ``manage.py send_refunds``. Three things keep money from going out twice:

* the database has one refund for a cancelled order and one for a return;
* ``key`` is the idempotency key of the request, so Stripe answers a repeated one without a new payment;
* Stripe forgets these keys after a day, so before sending we look for a refund with our key among those already made.

The key is replaced only after Stripe has certainly refused or failed the refund.
"""

import logging
import uuid
from functools import partial

import stripe
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.formats import number_format
from django.utils.translation import gettext as _

from .emails import refund_made
from .models import Refund

logger = logging.getLogger(__name__)

Status = Refund.Status

METADATA_KEY = "bookstore_refund"
STRIPE_EVENTS = {"refund.created", "refund.updated", "refund.failed", "charge.refund.updated"}
STRIPE_STATUSES = {
    "pending": Status.SENT,
    "requires_action": Status.SENT,
    "succeeded": Status.SUCCEEDED,
    "failed": Status.FAILED,
    "canceled": Status.FAILED,
}
# Events of Stripe may come late or in a wrong order; a bank can also reject a refund that has succeeded.
TRANSITIONS = {
    Status.PENDING: {Status.SENT, Status.SUCCEEDED, Status.FAILED},
    Status.SENT: {Status.SUCCEEDED, Status.FAILED},
    Status.SUCCEEDED: {Status.FAILED},
    Status.FAILED: set(),
}


class RefundError(Exception):
    """The refund cannot be changed this way now; the message is meant for the staff."""


def _create(order, amount, return_request=None):
    if amount <= 0:  # paid in full by a promo code or bonuses
        return
    refund, created = Refund.objects.get_or_create(
        order=order, return_request=return_request, defaults={"amount": amount},
    )
    if created:
        transaction.on_commit(partial(send_refund, refund.pk), robust=True)


def refund_order(order):
    """Give back everything paid for a cancelled order, the delivery included. A repeated call does nothing."""
    _create(order, order.total)


def refund_return(request):
    """Give back the money for the received books of a return. A repeated call does nothing."""
    _create(request.order, request.refund, request)


def _move(refund, status, stripe_id=None, error=""):
    """Save a new status unless a parallel process or a later event has already moved the refund on."""
    with transaction.atomic():
        current = Refund.objects.select_for_update().get(pk=refund.pk)
        if current.key != refund.key or status not in TRANSITIONS[current.status]:
            return
        if stripe_id is None and current.status != Status.PENDING:
            return  # our own request failed, but another one has gone through
        current.status, current.error = status, error[:500]
        current.stripe_refund_id = stripe_id or current.stripe_refund_id
        current.save()
        if status == Status.SUCCEEDED:
            refund_made(current)
    if status == Status.FAILED:
        logger.error("Refund %s of order %s has failed: %s", current.pk, current.order_id, error)


def _apply(refund, stripe_refund):
    """Take over what Stripe says about the refund."""
    status = STRIPE_STATUSES.get(stripe_refund.status)
    if status is None:
        logger.error("Refund %s has an unknown Stripe status %s", refund.pk, stripe_refund.status)
        return
    error = ""
    if status == Status.FAILED:
        error = getattr(stripe_refund, "failure_reason", None) or stripe_refund.status
    _move(refund, status, stripe_refund.id, error)


def _key_of(stripe_refund):
    metadata = getattr(stripe_refund, "metadata", None)
    return metadata[METADATA_KEY] if metadata and METADATA_KEY in metadata else None


def _request(refund):
    """Find the refund in Stripe or make it."""
    api_key = settings.STRIPE_SECRET_KEY
    if not api_key:
        raise stripe.AuthenticationError("STRIPE_SECRET_KEY is not set")
    if refund.stripe_refund_id:
        return stripe.Refund.retrieve(refund.stripe_refund_id, api_key=api_key)
    payment = stripe.checkout.Session.retrieve(refund.order.stripe_session_id, api_key=api_key).payment_intent
    if not payment:
        raise stripe.InvalidRequestError("The Stripe session has no payment", param=None)
    key = str(refund.key)
    for made in stripe.Refund.list(payment_intent=payment, limit=100, api_key=api_key).data:
        if _key_of(made) == key:
            return made
    return stripe.Refund.create(
        api_key=api_key, idempotency_key=f"bookstore-refund-{key}", payment_intent=payment,
        amount=int(refund.amount * 100), metadata={METADATA_KEY: key, "order": str(refund.order_id)},
    )


def send_refund(pk):
    """Send a waiting refund to Stripe or ask how a sent one is doing. Safe to repeat at any time."""
    refund = Refund.objects.select_related("order").get(pk=pk)
    if refund.status not in (Status.PENDING, Status.SENT):
        return
    if not refund.order.stripe_session_id:  # a demo payment: no money was taken
        _move(refund, Status.SUCCEEDED)
        return
    try:
        _apply(refund, _request(refund))
    except (stripe.InvalidRequestError, stripe.CardError) as error:
        # A certain refusal: no refund was made, and repeating the same request would not help.
        _move(refund, Status.FAILED, error=str(error))
    except stripe.StripeError as error:
        # No connection, wrong keys, Stripe is down: unknown whether it was made, so the key stays the same.
        logger.exception("Could not send refund %s of order %s", refund.pk, refund.order_id)
        Refund.objects.filter(pk=pk, key=refund.key, status=refund.status).update(error=str(error)[:500])


def send_waiting_refunds():
    """Repeat unsent refunds and refresh those the bank has not confirmed; return how many were finished."""
    waiting = Refund.objects.filter(status__in=(Status.PENDING, Status.SENT)).order_by("pk")
    ids = list(waiting.values_list("pk", flat=True))
    for pk in ids:
        try:
            send_refund(pk)
        except Exception:  # one broken refund must not hold the others
            logger.exception("Refund %s could not be processed", pk)
    return Refund.objects.filter(pk__in=ids, status=Status.SUCCEEDED).count()


def stripe_refund_changed(stripe_refund):
    """Handle a Stripe event. Refunds made by hand in Stripe have no key of ours and are skipped."""
    try:
        refund = Refund.objects.filter(key=_key_of(stripe_refund)).first()
    except ValidationError:  # somebody else's metadata
        refund = None
    if refund:
        _apply(refund, stripe_refund)


def _settle(refund, status):
    """A decision of the staff about a failed refund; the new key cuts off late events of the old request."""
    with transaction.atomic():
        current = Refund.objects.select_for_update().get(pk=refund.pk)
        if current.status != Status.FAILED:
            raise RefundError(_("Only a failed refund can be changed."))
        current.status, current.key, current.stripe_refund_id, current.error = status, uuid.uuid4(), None, ""
        current.save()
        if status == Status.SUCCEEDED:
            refund_made(current)
        else:
            transaction.on_commit(partial(send_refund, current.pk), robust=True)


def retry_refund(refund):
    """Send a failed refund once more."""
    _settle(refund, Status.PENDING)


def mark_refunded(refund):
    """The staff has returned the money of a failed refund in another way, e.g. in Stripe or to another card."""
    _settle(refund, Status.SUCCEEDED)


def describe(refund):
    """One sentence for the employee who has just cancelled an order or received the books."""
    values = {"sum": number_format(refund.amount, 2)}
    if refund.status == Status.SUCCEEDED:
        return _("%(sum)s UAH refunded.") % values
    if refund.status == Status.FAILED:
        return _("%(sum)s UAH could not be refunded. Open “Refunds” in the admin.") % values
    return _("%(sum)s UAH will be refunded automatically.") % values
