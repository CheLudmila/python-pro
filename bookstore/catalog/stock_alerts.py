""""Notify me when available": one e-mail when a sold-out book is back, then the subscription ends."""

import logging
from functools import partial
from smtplib import SMTPRecipientsRefused

from django.conf import settings
from django.db import transaction
from django.utils.translation import get_language
from django.utils.translation import gettext as _

from .emails import send_back_in_stock
from .models import StockAlert

logger = logging.getLogger(__name__)


class AlertError(Exception):
    """The user cannot subscribe; the message is meant for them."""


def subscribe(user, book):
    """Subscribe the user to a sold-out book; a repeated call returns the same subscription."""
    if book.stock:
        raise AlertError(_("This book is already in stock."))
    if not user.email:
        raise AlertError(_("Add an email address to your profile first."))
    return StockAlert.objects.get_or_create(
        user=user, book=book, defaults={"language": get_language() or settings.LANGUAGE_CODE},
    )[0]


def send_stock_alerts(book_id=None):
    """E-mail everyone who waits for a book that is in stock now; return the number of e-mails.

    A subscription is deleted only after its e-mail has been sent, so the next run repeats a failed one.
    """
    waiting = StockAlert.objects.filter(book__stock__gt=0, user__is_active=True).exclude(user__email="")
    if book_id:
        waiting = waiting.filter(book_id=book_id)
    sent = 0
    for pk in list(waiting.values_list("pk", flat=True)):
        try:
            with transaction.atomic():
                # Parallel runs skip each other's rows, so nobody gets the e-mail twice.
                alert = (
                    waiting.select_for_update(skip_locked=True, of=("self",))
                    .select_related("user", "book").filter(pk=pk).first()
                )
                if alert:
                    send_back_in_stock(alert)
                    alert.delete()
                    sent += 1
        except SMTPRecipientsRefused:
            logger.warning("The mail server refused the address of stock alert %s", pk)
        except OSError:  # the mail server does not work, so the others would fail too
            logger.exception("Could not send stock alerts")
            break
    return sent


def stock_moved(sender, instance, created, raw=False, **kwargs):
    """Signal handler: a cancelled order, a return or an editor has added copies of a book."""
    if created and not raw and instance.change > 0:  # ``raw``: an import, not a real movement
        transaction.on_commit(partial(send_stock_alerts, instance.book_id), robust=True)
