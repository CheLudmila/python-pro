"""Return rules: who may return what and when, how much is refunded and how a request moves on."""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from .emails import return_changed
from .models import Book, Order, ReturnItem, ReturnRequest, StockMovement
from .orders import OrderError
from .pricing import CheckoutError
from .refunds import refund_return

Status = ReturnRequest.Status

TRANSITIONS = {
    Status.REQUESTED: {Status.APPROVED, Status.REJECTED, Status.CANCELLED},
    Status.APPROVED: {Status.RECEIVED},
    Status.REJECTED: set(),
    Status.CANCELLED: set(),
    Status.RECEIVED: set(),
}
# These requests hold their books: the same copies cannot be returned twice.
LIVE = (Status.REQUESTED, Status.APPROVED, Status.RECEIVED)


def return_deadline(order):
    """The last day a return can be requested, or ``None`` if the order was not delivered."""
    if order.status != Order.Status.DELIVERED:
        return None
    entry = order.history.filter(status=Order.Status.DELIVERED).last()
    return timezone.localdate(entry.created_at) + timedelta(days=settings.RETURN_DAYS) if entry else None


def returnable_items(order):
    """``(item, copies that can still be returned)`` for every item with any left."""
    held = dict(
        ReturnItem.objects.filter(request__order=order, request__status__in=LIVE)
        .values_list("order_item").annotate(Sum("quantity"))
    )
    rows = [(item, item.quantity - held.get(item.pk, 0)) for item in order.items.all() if not item.electronic]
    return [(item, left) for item, left in rows if left > 0]


def check_returnable(order):
    """Raise ``OrderError`` if nothing in the order can be returned now."""
    if order.only_ebooks:
        raise OrderError(_("E-books cannot be returned."))
    if order.status != Order.Status.DELIVERED:
        raise OrderError(_("Only a delivered order can be returned."))
    deadline = return_deadline(order)
    if deadline is None or timezone.localdate() > deadline:
        raise OrderError(_("The return period of %(days)s days is over.") % {"days": settings.RETURN_DAYS})
    if order.returns.filter(status=Status.REQUESTED).exists():
        raise OrderError(_("The shop is already considering a return request for this order."))
    if not returnable_items(order):
        raise OrderError(_("All books of this order have already been returned."))


def can_return(order):
    try:
        check_returnable(order)
    except OrderError:
        return False
    return True


def _refund(order, picked, everything_left):
    """What the buyer really paid for the books: with the order's discount, without the delivery.

    The last return takes the rest, so that rounding never loses or adds a kopiyka.
    """
    goods = order.goods_total
    paid = goods - order.discount
    items = order.items.all()
    # E-books are not returned; their orders always know the discount of every row.
    goods -= sum(item.total for item in items if item.electronic)
    paid -= sum(item.total - item.discount for item in items if item.electronic)
    rest = paid - (order.returns.filter(status__in=LIVE).aggregate(sum=Sum("refund"))["sum"] or Decimal("0"))
    if everything_left or not goods:
        return rest
    if sum(item.discount for item in items) == order.discount:
        share = sum((item.total - item.discount) * quantity / item.quantity for item, quantity in picked)
    else:  # an old order: only the discount of the whole order is known
        share = sum(item.unit_price * quantity for item, quantity in picked) * paid / goods
    return min(share.quantize(Decimal("0.01"), ROUND_HALF_UP), rest)


def create_return(order, reason, quantities, comment=""):
    """Request a return of ``{order item id: copies}``.

    Raises ``CheckoutError`` for a wrong choice and ``OrderError`` if the order cannot be returned.
    """
    comment = comment.strip()
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)  # parallel requests go one by one
        check_returnable(order)
        available = {item.pk: (item, left) for item, left in returnable_items(order)}
        picked = []
        for item_id, quantity in quantities.items():
            if not quantity:
                continue
            item, left = available.get(item_id, (None, 0))
            if quantity < 0 or quantity > left:
                raise CheckoutError("items", _("You cannot return more copies than you have."))
            picked.append((item, quantity))
        if not picked:
            raise CheckoutError("items", _("Choose at least one book to return."))
        if reason not in dict(ReturnRequest.ACCEPTED_REASONS):
            raise CheckoutError("reason", _("Only a damaged or a wrong book can be returned."))
        everything_left = {item.pk: quantity for item, quantity in picked} == {
            pk: left for pk, (_item, left) in available.items()
        }
        request = ReturnRequest.objects.create(
            order=order, reason=reason, comment=comment, refund=_refund(order, picked, everything_left),
        )
        ReturnItem.objects.bulk_create(
            ReturnItem(request=request, order_item=item, quantity=quantity) for item, quantity in picked
        )
        return_changed(request, request.status)
    return request


def _restock(request):
    """Put the books back on sale; damaged ones are only taken from the buyer."""
    if request.reason == ReturnRequest.Reason.DAMAGED:
        return
    quantities = {}
    for row in request.items.select_related("order_item"):
        if row.order_item.book_id:  # the book may have been deleted from the catalog
            quantities[row.order_item.book_id] = quantities.get(row.order_item.book_id, 0) + row.quantity
    # Locked in the default order of the model, the same as at checkout, to avoid deadlocks.
    for book in Book.objects.select_for_update().filter(pk__in=quantities):
        Book.objects.filter(pk=book.pk).update(stock=F("stock") + quantities[book.pk])
        StockMovement.objects.create(
            book=book, order_id=request.order_id, change=quantities[book.pk], reason=StockMovement.Reason.RETURN,
        )


def change_return(request, status, user=None, answer=""):
    """Move the request to ``status`` or raise ``OrderError``; a rejection has to be explained."""
    answer = answer.strip()
    if status == Status.REJECTED and not answer:
        raise CheckoutError("answer", _("Explain to the buyer why the return is rejected."))
    with transaction.atomic():
        current = ReturnRequest.objects.select_for_update().get(pk=request.pk)
        if status not in TRANSITIONS[current.status]:
            raise OrderError(
                _("A return with the status “%(current)s” cannot become “%(new)s”.")
                % {"current": current.get_status_display(), "new": Status(status).label}
            )
        current.status = status
        if status in (Status.APPROVED, Status.REJECTED):
            current.decided_at, current.decided_by, current.answer = timezone.now(), user, answer
        elif status == Status.RECEIVED:
            current.received_at, current.received_by = timezone.now(), user
            _restock(current)
            refund_return(current)
        current.save()
        return_changed(current, status)
    return current
