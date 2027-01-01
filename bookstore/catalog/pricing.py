"""What an order costs: goods, discount and delivery. Used by the website and the API.

Every book gets the best of the sale, the loyalty percent and the promo code; these are not added up.
The first-order discount is taken off what is left after them, and bonuses pay for a part of the rest.
"""

from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from django.conf import settings
from django.utils import timezone
from django.utils.formats import number_format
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
    discount: Decimal  # everything together: also for the first order and the bonuses
    delivery: Decimal
    promo: PromoCode | None = None
    loyalty_percent: int = 0
    parts: tuple = ()  # the discount of every row
    first_order_discount: Decimal = Decimal("0.00")
    bonus_used: Decimal = Decimal("0.00")

    @property
    def base_discount(self):
        """The part given by the promo code or the loyalty percent."""
        return self.discount - self.first_order_discount - self.bonus_used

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
            "promo_code", _("This promo code works for orders from %(sum)s UAH.") % {
                "sum": number_format(promo.min_total, 2),
            },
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


def _share(amount, totals):
    """Divide ``amount`` in proportion to ``totals``, never above any of them; the last takes the rounding rest."""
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


def _fixed_parts(rows, amount):
    """A fixed amount goes to the books that are not on sale."""
    return _share(amount, [Decimal("0.00") if book.sale_percent else book.price * quantity for book, quantity in rows])


def make_quote(rows, method=None, promo=None, loyalty_percent=0, first_order_percent=0, bonuses=Decimal("0")):
    """Price ``(book, quantity)`` rows; an ``Ebook`` stands for the electronic edition.

    A promo code that is not better than the loyalty discount is not used up.

    ``bonuses`` is what the buyer has; ``bonus_used`` of the answer is what the order takes.

    Free delivery depends on the price of the paper books after the discounts. Bonuses are a way to pay,
    so using them does not make the delivery dearer.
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
    if not sum(parts):
        loyalty_percent = 0
    left = [book.sale_price * quantity - part for (book, quantity), part in zip(rows, parts, strict=True)]
    first = [(price * first_order_percent / 100).quantize(Decimal("0.01"), ROUND_HALF_UP) for price in left]
    left = [price - part for price, part in zip(left, first, strict=True)]
    paper = sum((price for (book, _quantity), price in zip(rows, left, strict=True) if not book.electronic),
                Decimal("0.00"))
    delivery = method.price_for(paper) if method else Decimal("0.00")
    limit = (sum(left) * settings.BONUS_MAX_PERCENT / 100).quantize(Decimal("0.01"), ROUND_DOWN) if left else 0
    by_bonus = _share(min(bonuses, limit), left)
    parts = tuple(map(sum, zip(parts, first, by_bonus, strict=True)))
    return Quote(
        goods, sum(parts, Decimal("0.00")), delivery, promo, loyalty_percent, parts,
        sum(first, Decimal("0.00")), sum(by_bonus, Decimal("0.00")),
    )
