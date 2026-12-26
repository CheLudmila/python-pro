"""The clock of the auctions: used by the ``run_auctions`` command and by the development server."""

import logging
import time

from django.db import DatabaseError, close_old_connections

from .rules import tick

logger = logging.getLogger(__name__)
INTERVAL = 5


def watch(interval=INTERVAL, report=lambda moved: None):
    """Check the lots for ever; a database that is not available now is tried again later."""
    problem = None
    while True:
        close_old_connections()
        try:
            moved = tick()
            problem = None
            if moved:
                report(moved)
        except DatabaseError as error:
            if str(error) != problem:  # the same trouble is not repeated every few seconds
                problem = str(error)
                logger.warning("The auctions wait for the database: %s", error)
        time.sleep(interval)
