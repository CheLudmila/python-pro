import pytest
from django.core.handlers.base import BaseHandler


@pytest.fixture(autouse=True)
def _no_requests(monkeypatch):
    """A unit test checks code directly. pytest-django closes the database to it, this closes the website."""
    def refuse(*args, **kwargs):
        raise RuntimeError("Unit tests must not open pages: move this test out of tests/unit/.")

    monkeypatch.setattr(BaseHandler, "get_response", refuse)
    monkeypatch.setattr(BaseHandler, "get_response_async", refuse)
