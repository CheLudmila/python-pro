"""Loyalty discount: it grows with everything the customer has bought and never expires."""

from dataclasses import dataclass
from decimal import Decimal

from django.db.models import F, Sum

from .models import LoyaltyTier, Order, OrderItem, ReturnRequest

COUNTED = (Order.Status.PAID, Order.Status.SHIPPED, Order.Status.DELIVERED)


@dataclass(frozen=True)
class Loyalty:
    spent: Decimal
    percent: int
    next_tier: LoyaltyTier | None

    @property
    def left(self):
        """How much is missing to the next tier."""
        return self.next_tier.min_total - self.spent if self.next_tier else None


def spent_by(user):
    """What the customer has paid for the books they kept: without delivery, cancelled orders and returned books."""
    def total(queryset, value):
        return queryset.aggregate(sum=Sum(value))["sum"] or Decimal("0")

    goods = total(
        OrderItem.objects.filter(order__user=user, order__status__in=COUNTED), F("unit_price") * F("quantity"),
    )
    discounts = total(Order.objects.filter(user=user, status__in=COUNTED), "discount")
    refunds = total(
        ReturnRequest.objects.filter(
            order__user=user, order__status__in=COUNTED, status=ReturnRequest.Status.RECEIVED,
        ), "refund",
    )
    return (goods - discounts - refunds).quantize(Decimal("0.01"))


def loyalty_of(user):
    tiers = list(LoyaltyTier.objects.order_by("min_total"))
    if not tiers:
        return Loyalty(spent_by(user), 0, None)
    spent = spent_by(user)
    reached = [tier for tier in tiers if tier.min_total <= spent]
    return Loyalty(
        spent, reached[-1].percent if reached else 0, tiers[len(reached)] if len(reached) < len(tiers) else None,
    )
