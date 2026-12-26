"""Bonuses: money for a review or a birthday that pays for a part of an order, and the first-order discount.

A bonus is never changed when it is spent: ``BonusUse`` rows say how much went to which order, and the
rows of cancelled orders do not count. So a cancellation gives bonuses back with their old expiry date.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.utils import timezone

from .emails import birthday_bonus_given
from .models import Bonus, BonusUse, Order, Review


def first_order_percent(user):
    """The extra discount of a customer who has no orders yet; cancelled ones and auctions do not count."""
    if Order.objects.filter(user=user, auction_entry=None).exclude(status=Order.Status.CANCELLED).exists():
        return 0
    return settings.FIRST_ORDER_PERCENT


def last_birthday(born, today):
    """The latest birthday up to ``today``; 29 February is celebrated on the 28th in a common year."""
    def in_year(year):
        try:
            return born.replace(year=year)
        except ValueError:
            return date(year, 2, 28)

    birthday = in_year(today.year)
    return birthday if birthday <= today else in_year(today.year - 1)


def give_birthday_bonus(user):
    """Give this year's birthday bonus if it is due; return whether it has been given now.

    It works for ``BONUS_DAYS`` from the birthday, not from the day it was given.
    """
    if not user.birth_date or not settings.BIRTHDAY_BONUS:
        return False
    birthday = last_birthday(user.birth_date, timezone.localdate())
    expires_at = timezone.make_aware(datetime.combine(birthday + timedelta(days=settings.BONUS_DAYS), time.min))
    if birthday <= user.birth_date or expires_at <= timezone.now():
        return False
    bonus, created = Bonus.objects.get_or_create(
        user=user, kind=Bonus.Kind.BIRTHDAY, year=birthday.year,
        defaults={"amount": settings.BIRTHDAY_BONUS, "expires_at": expires_at},
    )
    if created:
        birthday_bonus_given(bonus)
    return created


def available(user, lock=False):
    """Bonuses the user can spend now, those that expire first go first; ``left`` is what remains of each."""
    give_birthday_bonus(user)
    bonuses = Bonus.objects.select_for_update() if lock else Bonus.objects
    return bonuses.with_left().filter(
        user=user, is_revoked=False, expires_at__gt=timezone.now(), left__gt=0,
    ).order_by("expires_at", "pk")


def balance(user, lock=False):
    return sum((bonus.left for bonus in available(user, lock)), Decimal("0.00"))


def spend(user, order, amount):
    """Take ``amount`` for the order. Call it in the transaction that has read ``balance(lock=True)``."""
    uses = []
    for bonus in available(user):
        part = min(bonus.left, amount)
        if part <= 0:
            break
        uses.append(BonusUse(bonus=bonus, order=order, amount=part))
        amount -= part
    BonusUse.objects.bulk_create(uses)


def _set_revoked(review, revoked):
    Bonus.objects.filter(kind=Bonus.Kind.REVIEW, user_id=review.user_id, book_id=review.book_id).update(
        is_revoked=revoked,
    )


def review_saved(sender, instance, created, raw=False, **kwargs):
    """Signal handler: one bonus for the first review of a book; a hidden review takes it back."""
    if raw:
        return
    if created and settings.REVIEW_BONUS:
        Bonus.objects.get_or_create(
            user_id=instance.user_id, kind=Bonus.Kind.REVIEW, book_id=instance.book_id,
            defaults={
                "amount": settings.REVIEW_BONUS,
                "expires_at": timezone.now() + timedelta(days=settings.BONUS_DAYS),
            },
        )
    _set_revoked(instance, not instance.is_visible)


def review_deleted(sender, instance, origin=None, **kwargs):
    """Signal handler: no review, no bonus. A review that went away together with its book does not matter."""
    if isinstance(origin, Review) or getattr(origin, "model", None) is Review:
        _set_revoked(instance, True)
