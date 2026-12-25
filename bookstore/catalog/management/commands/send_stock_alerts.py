"""Repeat "back in stock" e-mails that could not be sent at once: ``python manage.py send_stock_alerts``."""

from django.core.management.base import BaseCommand

from catalog.stock_alerts import send_stock_alerts


class Command(BaseCommand):
    help = "E-mail customers who wait for books that are in stock now."

    def handle(self, *args, **options):
        self.stdout.write(f"Stock alerts sent: {send_stock_alerts()}.")
