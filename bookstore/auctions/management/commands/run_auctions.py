"""Start and finish auctions on time: ``python manage.py run_auctions``."""

from django.core.management.base import BaseCommand

from auctions.rules import tick
from auctions.worker import INTERVAL, watch


class Command(BaseCommand):
    help = "Start and finish auctions, send their e-mails and pass unpaid lots on. Works until it is stopped."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Check the lots once and exit.")
        parser.add_argument("--interval", type=float, default=INTERVAL, help="Seconds between the checks.")

    def report(self, moved):
        self.stdout.write(f"Lots moved: {moved}.")

    def handle(self, *args, **options):
        if options["once"]:
            self.report(tick())
            return
        self.stdout.write("Watching the auctions. Press Ctrl+C to stop.")
        try:
            watch(options["interval"], self.report)
        except KeyboardInterrupt:
            self.stdout.write("Stopped.")
