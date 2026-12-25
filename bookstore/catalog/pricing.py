"""What an order costs: goods, discount and delivery. Used by the website and the API.

Discounts are not added up: every book gets the best of the sale, the loyalty percent and the promo code.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone
from django.utils.translation import gettext as _

from .models import DeliveryMethod, Order, PromoCode
from .orders import OrderError


class CheckoutError(OrderError):
    """A choice of the buyer that cannot be accepted; ``field`` names the form or API field."""

    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class Quote:
    goods: Decimal
    discount: Decimal
    delivery: Decimal
    promo: PromoCode | None = None
    loyalty_percent: int = 0
    parts: tuple = ()  # the discount of every row

    @property
    def total(self):
        return self.goods - self.discount + self.delivery


def find_promo(code, user, goods, lock=False):
    """Return the promo code or raise ``CheckoutError``.

    ``lock=True`` (inside ``atomic()``) makes parallel orders count the uses one after another.
    Cancelled orders do not count, so cancellation gives the use back.
    """
    promos = PromoCode.objects.select_for_update() if lock else PromoCode.objects
    promo = promos.filter(code=PromoCode.normalize(code)).first()
    now = timezone.now()
    if (
        promo is None or not promo.is_active
        or (promo.starts_at and promo.starts_at > now) or (promo.ends_at and promo.ends_at <= now)
    ):
        raise CheckoutError("promo_code", _("This promo code does not exist or is not valid now."))
    if goods < promo.min_total:
        raise CheckoutError(
            "promo_code", _("This promo code works for orders from %(sum)s UAH.") % {"sum": promo.min_total},
        )
    used = promo.orders.exclude(status=Order.Status.CANCELLED)
    if promo.max_uses is not None and used.count() >= promo.max_uses:
        raise CheckoutError("promo_code", _("This promo code has been used up."))
    if promo.once_per_user and used.filter(user=user).exists():
        raise CheckoutError("promo_code", _("You have already used this promo code."))
    return promo


def check_delivery(method, address):
    """A shop without active delivery methods sells without choosing one. Not called for e-books alone."""
    if method is None:
        if DeliveryMethod.objects.filter(is_active=True).exists():
            raise CheckoutError("delivery_method", _("Choose a delivery method."))
    elif method.needs_address and address is None:
        raise CheckoutError("address", _("Choose a delivery address."))


def _percent_parts(rows, percent):
    """What ``percent`` off the regular price saves in every row on top of the sale."""
    parts = []
    for book, quantity in rows:
        saved = (book.price * quantity * percent / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
        parts.append(max(saved - (book.price - book.sale_price) * quantity, Decimal("0.00")))
    return parts


def _fixed_parts(rows, amount):
    """Divide a fixed amount between the books that are not on sale; the last one takes the rounding rest."""
    totals = [Decimal("0.00") if book.sale_percent else book.price * quantity for book, quantity in rows]
    whole = sum(totals)
    left = amount = min(amount, whole)
    parts = []
    for total in totals:
        part = (amount * total / whole).quantize(Decimal("0.01"), ROUND_HALF_UP) if whole else Decimal("0.00")
        parts.append(min(part, left, total))
        left -= parts[-1]
    for index in reversed(range(len(parts))):
        extra = min(left, totals[index] - parts[index])
        parts[index] += extra
        left -= extra
    return parts


def make_quote(rows, method=None, promo=None, loyalty_percent=0):
    """Price ``(book, quantity)`` rows; an ``Ebook`` stands for the electronic edition.

    A promo code that is not better than the loyalty discount is not used up.

    Free delivery depends on what the buyer really pays for the paper books, i.e. after the discount.
    """
    goods = sum((book.sale_price * quantity for book, quantity in rows), Decimal("0.00"))
    parts = _percent_parts(rows, loyalty_percent)
    if promo:
        percent = promo.kind == PromoCode.Kind.PERCENT
        by_code = _percent_parts(rows, promo.value) if percent else _fixed_parts(rows, promo.value)
        if sum(by_code) > sum(parts):
            parts, loyalty_percent = by_code, 0
        else:
            promo = None
    discount = sum(parts, Decimal("0.00"))
    paper = sum(
        (book.sale_price * quantity - part for (book, quantity), part in zip(rows, parts, strict=True)
         if not book.electronic), Decimal("0.00"),
    )
    delivery = method.price_for(paper) if method else Decimal("0.00")
    return Quote(goods, discount, delivery, promo, loyalty_percent if discount else 0, tuple(parts))
