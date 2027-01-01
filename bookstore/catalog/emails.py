"""E-mails to buyers about their orders, returns and books that are back in stock.

Every e-mail is written in the language the buyer used, not in that of the employee who made the change.
"""

import re
from functools import partial

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format, number_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from .localized import local
from .models import Bonus, Order, Refund, ReturnRequest

ORDER_EMAILS = {
    Order.Status.NEW: (
        gettext_lazy("Order created"), gettext_lazy("Order No. %(order)s has been created. Amount due: %(total)s UAH."),
    ),
    Order.Status.PAID: (
        gettext_lazy("Order paid"),
        gettext_lazy("We have received the payment for order No. %(order)s: %(total)s UAH."),
    ),
    Order.Status.SHIPPED: (gettext_lazy("Order shipped"), gettext_lazy("Order No. %(order)s is on its way to you.")),
    Order.Status.DELIVERED: (gettext_lazy("Order delivered"), gettext_lazy("Order No. %(order)s has been delivered.")),
    Order.Status.CANCELLED: (gettext_lazy("Order cancelled"), gettext_lazy("Order No. %(order)s has been cancelled.")),
}
RETURN_EMAILS = {
    ReturnRequest.Status.REQUESTED: (
        gettext_lazy("Return request received"),
        gettext_lazy("We have received your return request No. %(number)s and will answer it soon."),
    ),
    ReturnRequest.Status.APPROVED: (
        gettext_lazy("Return approved"), gettext_lazy("Return No. %(number)s is approved. Please send us the books."),
    ),
    ReturnRequest.Status.REJECTED: (
        gettext_lazy("Return rejected"), gettext_lazy("Unfortunately, return No. %(number)s is rejected."),
    ),
    ReturnRequest.Status.RECEIVED: (
        gettext_lazy("Returned books received"), gettext_lazy("We have received the books of return No. %(number)s."),
    ),
}


def send(email, subject, text, url, items=(), details=()):
    """Send one e-mail in the active language."""
    body = render_to_string("emails/message.txt", {
        "text": text, "items": items, "details": details, "link": f"{settings.SITE_URL}{url}",
    })
    body = re.sub(r"\n{3,}", "\n\n", body)  # empty parts of the template leave blank lines
    # A header must be a single line, and a book title may contain anything.
    send_mail(" ".join(str(subject).split()), body, settings.DEFAULT_FROM_EMAIL, [email])


def _order_details(order, status):
    if status == Order.Status.SHIPPED and order.tracking_number:
        yield _("Tracking number: %(number)s") % {"number": order.tracking_number}
    elif status == Order.Status.PAID and order.has_ebooks:
        yield _("You can download the e-books on the page of the order and in “My e-books”.")
    elif status == Order.Status.DELIVERED:
        yield _("If a book is damaged or is not the one you ordered, you can return it within %(days)s days.") % {
            "days": settings.RETURN_DAYS,
        }
    elif status == Order.Status.CANCELLED:
        entry = order.history.filter(status=status).last()
        if entry and entry.note:
            yield _("Reason: %(reason)s") % {"reason": _(entry.note)}
        if order.paid_at and order.total:
            yield _("The shop will refund %(sum)s UAH.") % {"sum": number_format(order.total, 2)}


def _send_order_email(order_id, status):
    order = Order.objects.prefetch_related("items").get(pk=order_id)
    with translation.override(order.language):
        subject, text = ORDER_EMAILS[status]
        send(
            order.email, subject, text % {"order": order.pk, "total": number_format(order.total, 2)},
            reverse("catalog:order_detail", args=[order.pk]),
            [(item.full_title, item.quantity) for item in order.items.all()], list(_order_details(order, status)),
        )


def _send_return_email(return_id, status):
    request = ReturnRequest.objects.select_related("order").prefetch_related("items__order_item").get(pk=return_id)
    with translation.override(request.order.language):
        subject, text = RETURN_EMAILS[status]
        details = []
        if status != ReturnRequest.Status.REJECTED:
            details.append(_("Amount to refund: %(sum)s UAH") % {"sum": number_format(request.refund, 2)})
        if status in (ReturnRequest.Status.APPROVED, ReturnRequest.Status.REJECTED) and request.answer:
            details.append(_("Answer of the shop: %(answer)s") % {"answer": request.answer})
        send(
            request.order.email, subject, text % {"number": request.pk},
            reverse("catalog:order_detail", args=[request.order_id]),
            [(local(row.order_item, "title"), row.quantity) for row in request.items.all()], details,
        )


def order_changed(order, status):
    """E-mail the buyer after the commit; a mail failure is logged and does not undo the change."""
    transaction.on_commit(partial(_send_order_email, order.pk, status), robust=True)


def return_changed(request, status):
    """The same for a return; the buyer's own cancellation needs no e-mail."""
    if status in RETURN_EMAILS:
        transaction.on_commit(partial(_send_return_email, request.pk, status), robust=True)


def _send_refund_email(refund_id):
    refund = Refund.objects.select_related("order").get(pk=refund_id)
    with translation.override(refund.order.language):
        send(
            refund.order.email, _("Money refunded"),
            _("We have refunded %(sum)s UAH for order No. %(order)s.")
            % {"sum": number_format(refund.amount, 2), "order": refund.order_id},
            reverse("catalog:order_detail", args=[refund.order_id]),
            details=[_("The bank may need up to 10 business days to show the money on your card.")]
            if refund.stripe_refund_id else [],
        )


def refund_made(refund):
    transaction.on_commit(partial(_send_refund_email, refund.pk), robust=True)


def _send_birthday_email(bonus_id):
    bonus = Bonus.objects.select_related("user").get(pk=bonus_id)
    # The account has no language of its own; the last order knows which one the customer used.
    language = bonus.user.order_set.values_list("language", flat=True).first() or settings.LANGUAGE_CODE
    with translation.override(language):
        send(
            bonus.user.email, _("A birthday gift from the bookstore"),
            _("We give you %(sum)s UAH for your birthday. You can pay with them for a part of an order until %(date)s.")
            % {
                "sum": number_format(bonus.amount, 2),
                "date": date_format(timezone.localtime(bonus.expires_at), "d.m.Y"),
            },
            reverse("accounts:discount"),
        )


def birthday_bonus_given(bonus):
    if bonus.user.email:
        transaction.on_commit(partial(_send_birthday_email, bonus.pk), robust=True)


def send_back_in_stock(alert):
    with translation.override(alert.language):
        send(
            alert.user.email, _("Back in stock: %(title)s") % {"title": local(alert.book, "title")},
            _("“%(title)s” is in stock again. Price: %(price)s UAH.")
            % {"title": local(alert.book, "title"), "price": number_format(alert.book.sale_price, 2)},
            reverse("catalog:book_detail", args=[alert.book_id]),
        )
