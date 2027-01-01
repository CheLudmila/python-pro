"""Order lifecycle: the only place that changes an order's status and moves stock because of orders."""

import logging

import stripe
from django.conf import settings
from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from .emails import order_changed
from .models import Book, Order, OrderStatusHistory, StockMovement
from .refunds import refund_order

logger = logging.getLogger(__name__)

Status = Order.Status

TRANSITIONS = {
    Status.NEW: {Status.PAID, Status.CANCELLED},
    Status.PAID: {Status.SHIPPED, Status.CANCELLED},
    Status.SHIPPED: {Status.DELIVERED},
    Status.DELIVERED: set(),
    Status.CANCELLED: set(),
}

# Stored in English and translated when it is shown.
PAYMENT_EXPIRED = gettext_noop("The payment period has expired")


class OrderError(Exception):
    """The order cannot be changed this way now; the message is meant for the user."""


def register_order(order, rows):
    """Write ``(book, quantity)`` rows of a new order off the stock, start its history and e-mail the buyer.

    E-books (``Ebook`` instead of a book) have no stock.

    Call it inside ``atomic()``: ``OrderError`` has to roll the whole order back.
    """
    rows = [(book, quantity) for book, quantity in rows if not book.electronic]
    for book, quantity in rows:
        if not Book.objects.filter(pk=book.pk, stock__gte=quantity).update(stock=F("stock") - quantity):
            raise OrderError(_("Check book availability and quantities in your cart."))
    StockMovement.objects.bulk_create([
        StockMovement(book=book, order=order, change=-quantity, reason=StockMovement.Reason.ORDER)
        for book, quantity in rows
    ])
    OrderStatusHistory.objects.create(order=order, status=order.status, user=order.user)
    order_changed(order, order.status)


def return_stock(order):
    """Put back exactly what the order still holds, so a repeated call returns nothing.

    Orders created before stock was tracked have no movements and return nothing either.
    """
    held = {
        row["book"]: -row["total"]
        for row in order.stock_movements.order_by().values("book").annotate(total=Sum("change"))
        if row["total"] < 0
    }
    # Locked in the default order of the model, the same as at checkout, to avoid deadlocks.
    for book in Book.objects.select_for_update().filter(pk__in=held):
        Book.objects.filter(pk=book.pk).update(stock=F("stock") + held[book.pk])
        StockMovement.objects.create(
            book=book, order=order, change=held[book.pk], reason=StockMovement.Reason.CANCELLATION,
        )


def change_status(order, status, user=None, note="", unchanged=False):
    """Move the order to ``status`` or raise ``OrderError``; ``order`` is updated in place.

    ``unchanged=True`` also refuses when the status or the payment session differ from what the
    caller has seen, e.g. a payment that arrived while the order was being cancelled.
    """
    with transaction.atomic():
        current = Order.objects.select_for_update().get(pk=order.pk)
        if unchanged and (current.status, current.stripe_session_id) != (order.status, order.stripe_session_id):
            raise OrderError(_("The order has just changed. Refresh the page and try again."))
        if status not in TRANSITIONS[current.status]:
            raise OrderError(
                _("An order with the status “%(current)s” cannot become “%(new)s”.")
                % {"current": current.get_status_display(), "new": Status(status).label}
            )
        current.status = status
        if status == Status.PAID:
            current.paid_at = timezone.now()
        current.save(update_fields=["status", "paid_at"])
        if status == Status.CANCELLED:
            return_stock(current)
            if current.paid_at:
                refund_order(current)
        OrderStatusHistory.objects.create(order=current, status=status, user=user, note=note)
        order_changed(current, status)
        if status == Status.PAID and current.only_ebooks:
            # The buyer can download the files at once; the e-mail about the payment says so.
            current.status = Status.DELIVERED
            current.save(update_fields=["status"])
            OrderStatusHistory.objects.create(order=current, status=current.status)
    order.status, order.paid_at = current.status, current.paid_at


def _close_payment(order):
    """Make sure nobody can pay for the order any more, or raise ``OrderError``."""
    if not order.stripe_session_id:
        return
    try:
        if not settings.STRIPE_SECRET_KEY:
            raise stripe.AuthenticationError("STRIPE_SECRET_KEY is not set")
        session = stripe.checkout.Session.retrieve(order.stripe_session_id, api_key=settings.STRIPE_SECRET_KEY)
        if session.status == "open":
            stripe.checkout.Session.expire(order.stripe_session_id, api_key=settings.STRIPE_SECRET_KEY)
    except stripe.StripeError as error:
        logger.exception("Could not close the Stripe session of order %s", order.pk)
        raise OrderError(_("Could not stop the payment in Stripe. Please try again later.")) from error
    if session.status == "complete":
        raise OrderError(_("The order is being paid, so it cannot be cancelled now."))


def cancel_order(order, user=None, allow_paid=False, note=""):
    """Cancel an order and return its books to the stock.

    An unpaid order is closed in Stripe first. ``allow_paid`` is for the staff: the money of a paid
    order goes back to the buyer, see ``catalog.refunds``.
    """
    if order.status == Status.PAID and not allow_paid:
        raise OrderError(_("A paid order can only be cancelled by the shop. Please contact us."))
    if order.status == Status.NEW:
        _close_payment(order)
    change_status(order, Status.CANCELLED, user=user, note=note, unchanged=True)
