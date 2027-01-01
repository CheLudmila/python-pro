"""The bid step of a lot and the clock of the development server."""

from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.management import get_commands, load_command_class

from tests.factories import LotFactory


@pytest.mark.parametrize("kind, value, step", [
    ("percent", "5", "50.00"), ("percent", "0.01", "0.10"), ("fixed", "75.50", "75.50"),
])
def test_step(kind, value, step):
    assert LotFactory.build(book=None, step_kind=kind, step_value=Decimal(value)).step == Decimal(step)


def test_step_is_never_zero():
    assert LotFactory.build(book=None, min_bid=Decimal("0.01"), step_value=Decimal("1")).step == Decimal("0.01")


def test_development_server_keeps_the_time():
    command = load_command_class(get_commands()["runserver"], "runserver")
    with (
        patch("auctions.management.commands.runserver.watch") as watch,
        patch("django.contrib.staticfiles.management.commands.runserver.Command.inner_run") as serve,
    ):
        command.inner_run()
    assert watch.called and serve.called
