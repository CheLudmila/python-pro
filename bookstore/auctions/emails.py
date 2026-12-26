"""E-mails to the participants of auctions, each in the language the participant used when entering."""

import logging
from functools import partial
from smtplib import SMTPRecipientsRefused

from django.db import transaction
from django.utils import timezone, translation
from django.utils.formats import date_format, number_format
from django.utils.translation import gettext as _

from catalog.emails import send
from catalog.localized import local

logger = logging.getLogger(__name__)


def _money(amount):
    return number_format(amount, 2)


def _time(moment):
    return date_format(timezone.localtime(moment), "d.m.Y H:i")


def _write(lot, participants, compose):
    """Send ``compose(participant, title) -> (subject, text, details)`` to each; one bad address skips only itself."""
    for participant in participants:
        with translation.override(participant.language):
            subject, text, details = compose(participant, local(lot.book, "title"))
            try:
                send(participant.user.email, subject, text, lot.get_absolute_url(), details=details)
            except SMTPRecipientsRefused:
                logger.warning("The mail server refused the address of participant %s", participant.pk)


def _after_commit(lot, participants, compose):
    # Read now: by the time of the commit the book may be offered to somebody else.
    participants = [participant for participant in participants if participant.user.email]
    transaction.on_commit(partial(_write, lot, participants, compose), robust=True)


def _everyone(lot):
    return lot.participants.select_related("user")


def bidding_started(lot):
    price, step, ends_at = lot.top_bid.amount, lot.step, lot.ends_at

    def compose(participant, title):
        return _("The bidding has started: %(title)s") % {"title": title}, _(
            "The bidding for “%(title)s” has started. You can raise the price until %(date)s.",
        ) % {"title": title, "date": _time(ends_at)}, [
            _("Starting price: %(sum)s UAH") % {"sum": _money(price)},
            _("Bid step: %(sum)s UAH") % {"sum": _money(step)},
        ]

    _after_commit(lot, _everyone(lot), compose)


def _to_buyer(lot, make_subject, make_text):
    buyer, pay_until = lot.offered_to, lot.pay_until
    price = buyer.best_amount

    def compose(participant, title):
        return make_subject() % {"title": title}, make_text() % {"title": title, "sum": _money(price)}, [
            _("Choose the delivery and pay until %(date)s. After that you lose the right to buy the book.")
            % {"date": _time(pay_until)},
        ]

    _after_commit(lot, [buyer], compose)


def lot_won(lot):
    _to_buyer(
        lot, lambda: _("You have won the auction: %(title)s"),
        lambda: _("Your bid for “%(title)s” is the highest: %(sum)s UAH."),
    )


def lot_passed_on(lot):
    _to_buyer(
        lot, lambda: _("You can buy the book: %(title)s"),
        lambda: _("The winner has not bought “%(title)s”. You can buy it at the price of your bid: %(sum)s UAH."),
    )


def lot_lost(lot):
    winner, price = lot.offered_to, lot.offered_to.best_amount

    def compose(participant, title):
        return _("The auction is over: %(title)s") % {"title": title}, _(
            "The auction for “%(title)s” is over. The winner is participant %(number)s with a bid of %(sum)s UAH.",
        ) % {"title": title, "number": winner.number, "sum": _money(price)}, [_("Thank you for taking part!")]

    _after_commit(lot, _everyone(lot).exclude(pk=winner.pk), compose)


def purchase_missed(lot):
    def compose(participant, title):
        return _("The time to buy has expired: %(title)s") % {"title": title}, _(
            "You have not bought “%(title)s” in time, so it is no longer reserved for you.",
        ) % {"title": title}, []

    _after_commit(lot, [lot.offered_to], compose)


def lot_cancelled(lot):
    def compose(participant, title):
        return _("The auction is cancelled: %(title)s") % {"title": title}, _(
            "The shop has cancelled the auction for “%(title)s”. Your bids are no longer valid.",
        ) % {"title": title}, []

    _after_commit(lot, _everyone(lot), compose)
