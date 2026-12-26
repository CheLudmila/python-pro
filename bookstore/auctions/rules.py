"""Auction rules: the only place that changes a lot's status, takes bids and hands the book to the winner.

A published lot holds one copy: it is taken off the stock, so the catalog cannot sell it meanwhile. An order
of the winner takes that copy over and from then on lives like any other order.

Stages change by the clock. ``tick`` moves the lots that are due; the ``run_auctions`` command calls it every
few seconds, and so do the pages, so nobody sees an outdated stage even when the command is not running.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.translation import get_language
from django.utils.translation import gettext as _

from catalog.models import Book, Order, OrderItem, StockMovement
from catalog.orders import PAYMENT_EXPIRED, OrderError, cancel_order, register_order
from catalog.pricing import check_delivery

from . import emails
from .models import Bid, Lot, Participant

logger = logging.getLogger(__name__)

Status = Lot.Status
MAX_OFFERS = 2  # the winner and the second bidder
RETRY = timedelta(minutes=10)


class AuctionError(OrderError):
    """The auction does not allow it now; the message is meant for the user."""


def _lock(lot):
    return Lot.objects.select_for_update().get(pk=lot.pk)


def _move_stock(lot, change):
    Book.objects.filter(pk=lot.book_id).update(stock=F("stock") + change)
    StockMovement.objects.create(book_id=lot.book_id, change=change, reason=StockMovement.Reason.AUCTION)


def _reserve(lot):
    if not Book.objects.select_for_update().filter(pk=lot.book_id, stock__gt=0).exists():
        raise AuctionError(_("There are no copies of this book in stock."))
    _move_stock(lot, -1)


def _release(lot):
    _move_stock(lot, 1)


def publish(lot):
    """Show a draft to customers and take its copy off the stock."""
    with transaction.atomic():
        current = _lock(lot)
        if current.status != Status.DRAFT:
            raise AuctionError(_("Only a draft can be published."))
        if current.entries_until <= timezone.now():
            raise AuctionError(_("The time for entries is already over. Change the dates of the lot."))
        _reserve(current)
        current.status = Status.OPEN
        current.save(update_fields=["status"])
    lot.status = current.status


def cancel(lot):
    """Withdraw a lot that nobody is buying yet; its copy goes back on sale."""
    with transaction.atomic():
        current = _lock(lot)
        if current.status == Status.PAYMENT and current.offered_to.order_id:
            raise AuctionError(_("The winner has already made an order. Cancel the order first."))
        if current.status not in (Status.OPEN, Status.TRADING, Status.PAYMENT):
            raise AuctionError(_("This lot cannot be cancelled."))
        _release(current)
        current.status, current.offered_to, current.pay_until = Status.CANCELLED, None, None
        current.save(update_fields=["status", "offered_to", "pay_until"])
        emails.lot_cancelled(current)
    lot.status = current.status


def _enter(lot, user, amount):
    """The first bid makes the customer a participant; until the entries end it can be changed."""
    if not lot.takes_entries:
        raise AuctionError(_("Entries are not accepted now."))
    if amount < lot.min_bid:
        raise AuctionError(_("The bid must be at least %(sum)s UAH.") % {"sum": number_format(lot.min_bid, 2)})
    if not user.email:  # the start and the result come by e-mail
        raise AuctionError(_("Add an email address to your profile first."))
    participant = lot.participants.filter(user=user).first() or Participant.objects.create(
        lot=lot, user=user, number=lot.participants.count() + 1, language=get_language() or settings.LANGUAGE_CODE,
    )
    entry = participant.bids.filter(is_entry=True).first()
    if entry and entry.amount == amount:
        return entry  # a repeated submit must not lose the place among equal bids
    return Bid.objects.update_or_create(
        participant=participant, is_entry=True, defaults={"amount": amount, "created_at": timezone.now()},
    )[0]


def _raise(lot, user, amount):
    if not lot.takes_raises:
        raise AuctionError(_("The bidding is over."))
    participant = lot.participants.filter(user=user).first()
    if participant is None:
        raise AuctionError(_("Only those who have made an entry can bid."))
    if lot.top_bid.participant_id == participant.pk:
        raise AuctionError(_("Your bid is already the highest."))
    if amount < lot.next_amount:
        raise AuctionError(
            _("The bid must be at least %(sum)s UAH.") % {"sum": number_format(lot.next_amount, 2)},
        )
    return Bid.objects.create(participant=participant, amount=amount)


def place_bid(lot, user, amount):
    """An entry or, once the bidding has started, a raise. Parallel bids wait for each other on the lot."""
    advance(lot.pk)
    with transaction.atomic():
        current = _lock(lot)
        if current.status == Status.OPEN:
            return _enter(current, user, amount)
        return _raise(current, user, amount)


def _offer(lot, participant):
    lot.status, lot.offered_to = Status.PAYMENT, participant
    lot.pay_until = timezone.now() + timedelta(hours=settings.AUCTION_PAYMENT_HOURS)
    lot.save(update_fields=["status", "offered_to", "pay_until"])


def _start(lot):
    if lot.participants.exists():
        lot.status = Status.TRADING
        if lot.ends_at > timezone.now():  # otherwise nothing was running at the time and it is too late to call
            emails.bidding_started(lot)
    else:
        lot.status = Status.UNSOLD
        _release(lot)
    lot.save(update_fields=["status"])


def _finish(lot):
    _offer(lot, lot.top_bid.participant)
    emails.lot_won(lot)
    emails.lot_lost(lot)


def _pass_on(lot, reserved):
    """The present buyer has not bought the book: offer it to the second bidder or give up.

    ``reserved=False``: a cancelled order has already put the copy back into the stock.
    """
    buyer = lot.offered_to
    buyer.is_out = True
    buyer.save(update_fields=["is_out"])
    following = lot.bids().filter(participant__is_out=False).first()
    if following and lot.participants.filter(is_out=True).count() < MAX_OFFERS:
        if not reserved:
            _reserve(lot)
        _offer(lot, following.participant)
        emails.lot_passed_on(lot)
        return
    if reserved:
        _release(lot)
    lot.status, lot.offered_to, lot.pay_until = Status.UNSOLD, None, None
    lot.save(update_fields=["status", "offered_to", "pay_until"])


def advance(pk):
    """Move one lot to the stage it should be in by now; nothing happens if it is there already."""
    with transaction.atomic():
        lot = Lot.objects.due().select_for_update(of=("self",)).filter(pk=pk).first()
        if lot is None:
            return
        if lot.status == Status.OPEN:
            _start(lot)
        if lot.status == Status.TRADING and lot.ends_at <= timezone.now():
            _finish(lot)
        if lot.status != Status.PAYMENT or lot.pay_until > timezone.now():
            return
        order = lot.offered_to.order
        if order is None:
            emails.purchase_missed(lot)
            _pass_on(lot, reserved=True)
            return
    # Outside the transaction, because Stripe may have to be asked; ``order_status_changed`` does the rest.
    try:
        cancel_order(order, note=PAYMENT_EXPIRED)
    except OrderError as error:  # e.g. the bank is still working on the payment
        logger.warning("The unpaid order %s of lot %s was not cancelled: %s", order.pk, pk, error)
        Lot.objects.filter(pk=pk, status=Status.PAYMENT).update(pay_until=timezone.now() + RETRY)


def tick(pk=None):
    """Move every lot that is due, or only ``pk``; one broken lot does not stop the others."""
    lots = Lot.objects.due()
    moved = 0
    for lot_pk in list((lots.filter(pk=pk) if pk else lots).values_list("pk", flat=True)):
        try:
            advance(lot_pk)
            moved += 1
        except Exception:
            logger.exception("Could not move lot %s to its next stage", lot_pk)
    return moved


def _own_offer(lot, user):
    if lot.status != Status.PAYMENT or lot.offered_to.user_id != user.pk:
        raise AuctionError(_("This book is not offered to you now."))
    return lot.offered_to


def buy(lot, user, email, delivery_method=None, address=None):
    """Turn the won lot into an order at the price of the buyer's best bid; a repeated call returns the same order.

    Promo codes, bonuses and other discounts do not apply to auctions.
    """
    advance(lot.pk)
    with transaction.atomic():
        current = _lock(lot)
        buyer = _own_offer(current, user)
        if buyer.order_id:
            return buyer.order
        check_delivery(delivery_method, address)
        if delivery_method is None or not delivery_method.needs_address:
            address = None
        book, price = current.book, buyer.best_amount
        order = Order.objects.create(
            user=user, email=email, language=get_language() or settings.LANGUAGE_CODE,
            delivery_method=delivery_method,
            delivery_price=delivery_method.price_for(price) if delivery_method else 0,
            recipient=address.recipient if address else "", phone=address.phone if address else "",
            delivery_address=str(address) if address else "",
        )
        OrderItem.objects.create(order=order, book=book, title=book.title, title_en=book.title_en, quantity=1,
                                 unit_price=price)
        _release(current)  # the order takes the same copy over
        register_order(order, [(book, 1)])
        buyer.order = order
        buyer.save(update_fields=["order"])
    return order


def decline(lot, user):
    """The buyer gives the book up before making an order; later they cancel the order instead."""
    advance(lot.pk)
    with transaction.atomic():
        current = _lock(lot)
        if _own_offer(current, user).order_id:
            raise AuctionError(_("You have already made an order. Cancel the order instead."))
        _pass_on(current, reserved=True)


def order_status_changed(sender, instance, created, raw=False, **kwargs):
    """Signal handler: the order of a buyer is paid or cancelled. It runs in the transaction of that change."""
    if raw or not created or instance.status not in (Order.Status.PAID, Order.Status.CANCELLED):
        return
    lot = Lot.objects.select_for_update(of=("self",)).filter(offered_to__order=instance.order_id).first()
    if lot is None:
        return
    if instance.status == Order.Status.PAID:
        lot.status, lot.pay_until = Status.SOLD, None
        lot.save(update_fields=["status", "pay_until"])
    elif lot.status == Status.PAYMENT:
        _pass_on(lot, reserved=False)
    else:  # the shop has cancelled a paid order: the copy is back on sale
        lot.status = Status.CANCELLED
        lot.save(update_fields=["status"])
