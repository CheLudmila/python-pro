"""The last birthday, also for those born on 29 February."""

from datetime import date

import pytest

from catalog import bonuses


@pytest.mark.parametrize("born, today, expected", [
    (date(1990, 5, 10), date(2026, 5, 10), date(2026, 5, 10)),
    (date(1990, 5, 10), date(2026, 5, 9), date(2025, 5, 10)),
    (date(1992, 2, 29), date(2026, 3, 1), date(2026, 2, 28)),
    (date(1992, 2, 29), date(2028, 2, 29), date(2028, 2, 29)),
])
def test_last_birthday(born, today, expected):
    assert bonuses.last_birthday(born, today) == expected
