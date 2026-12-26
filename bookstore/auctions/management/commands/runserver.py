"""The development server that also keeps the time of the auctions, so no second console is needed.

It replaces the command of ``staticfiles``, therefore ``auctions`` stands before it in ``INSTALLED_APPS``.
"""

from threading import Thread

from django.contrib.staticfiles.management.commands.runserver import Command as RunserverCommand

from auctions.worker import watch


class Command(RunserverCommand):
    def inner_run(self, *args, **options):
        Thread(target=watch, name="auctions", daemon=True).start()
        super().inner_run(*args, **options)
