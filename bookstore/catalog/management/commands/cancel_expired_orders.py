"""Return books held by abandoned orders: ``python manage.py cancel_expired_orders``."""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from catalog.models import Order
from catalog.orders import PAYMENT_EXPIRED, OrderError, cancel_order


class Command(BaseCommand):
    help = "Cancel orders that were not paid within ORDER_RESERVATION_HOURS and return their books to the stock."

    def handle(self, *args, **options):
        deadline = timezone.now() - timedelta(hours=settings.ORDER_RESERVATION_HOURS)
        cancelled = 0
        # Auctions have their own time to pay, see ``auctions.rules``.
        for order in Order.objects.filter(status=Order.Status.NEW, created_at__lt=deadline, auction_entry=None):
            try:
                cancel_order(order, note=PAYMENT_EXPIRED)
                cancelled += 1
            except OrderError as error:
                self.stderr.write(f"{order.pk}: {error}")
        self.stdout.write(f"Expired orders cancelled: {cancelled}.")
