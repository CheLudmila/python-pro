"""Start and finish auctions on time: ``python manage.py run_auctions``."""

import time

from django.core.management.base import BaseCommand
from django.db import DatabaseError, close_old_connections

from auctions.rules import tick


class Command(BaseCommand):
    help = "Start and finish auctions, send their e-mails and pass unpaid lots on. Works until it is stopped."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Check the lots once and exit.")
        parser.add_argument("--interval", type=float, default=5, help="Seconds between the checks (5).")

    def handle(self, *args, **options):
        if options["once"]:
            self.stdout.write(f"Lots moved: {tick()}.")
            return
        self.stdout.write("Watching the auctions. Press Ctrl+C to stop.")
        try:
            while True:
                close_old_connections()
                try:
                    moved = tick()
                    if moved:
                        self.stdout.write(f"Lots moved: {moved}.")
                except DatabaseError as error:  # the database is restarting: try again later
                    self.stderr.write(str(error))
                time.sleep(options["interval"])
        except KeyboardInterrupt:
            self.stdout.write("Stopped.")
