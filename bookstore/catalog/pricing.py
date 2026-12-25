"""What an order costs: goods, promo code discount and delivery. Used by the website and the API."""

from dataclasses import dataclass
from decimal import Decimal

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
    """A shop without active delivery methods sells without choosing one."""
    if method is None:
        if DeliveryMethod.objects.filter(is_active=True).exists():
            raise CheckoutError("delivery_method", _("Choose a delivery method."))
    elif method.needs_address and address is None:
        raise CheckoutError("address", _("Choose a delivery address."))


def make_quote(goods, method=None, promo=None):
    """Free delivery depends on what the buyer really pays for the books, i.e. after the discount."""
    discount = promo.discount_for(goods) if promo else Decimal("0.00")
    delivery = method.price_for(goods - discount) if method else Decimal("0.00")
    return Quote(goods, discount, delivery)
