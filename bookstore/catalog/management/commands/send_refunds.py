"""Send refunds that could not be sent at once and refresh unconfirmed ones: ``python manage.py send_refunds``."""

from django.core.management.base import BaseCommand

from catalog.refunds import send_waiting_refunds


class Command(BaseCommand):
    help = "Repeat refunds that Stripe has not received yet and check those that the bank has not confirmed."

    def handle(self, *args, **options):
        self.stdout.write(f"Refunds finished: {send_waiting_refunds()}.")
