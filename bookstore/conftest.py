from decimal import Decimal

import pytest
from django.test import Client

from tests.factories import (
    TEST_PASSWORD, BookFactory, CategoryFactory, StaffFactory, UserFactory,
)


@pytest.fixture(autouse=True)
def _use_locmem_email(settings):
    settings.MAILERS = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}


@pytest.fixture(autouse=True)
def _no_first_order_discount(settings):
    """Tests of prices should not depend on the number of the order; test_bonuses.py turns it on."""
    settings.FIRST_ORDER_PERCENT = 0


@pytest.fixture(autouse=True)
def _temporary_media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.PRIVATE_ROOT = tmp_path / "private"


@pytest.fixture(autouse=True)
def _default_language():
    from django.utils import translation

    translation.activate("uk")
    yield
    translation.deactivate()


@pytest.fixture
def user(db):
    return UserFactory()


@pytest.fixture
def password():
    return TEST_PASSWORD


@pytest.fixture
def auth_client(user):
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def category(db):
    return CategoryFactory(name="Programming", slug="programming")


@pytest.fixture
def book(category):
    return BookFactory(title="Python 101", author="Guido", price=Decimal("42.50"), stock=5, category=category)


@pytest.fixture
def stripe_settings(settings):
    settings.STRIPE_SECRET_KEY = "sk_test_x"
    settings.STRIPE_WEBHOOK_SECRET = "whsec_example"
    return settings


@pytest.fixture
def editor(db):
    from django.contrib.auth.models import Permission

    user = StaffFactory()
    user.user_permissions.add(*Permission.objects.filter(
        content_type__app_label="catalog", codename__in=["add_book", "change_book", "delete_book"],
    ))
    return user


@pytest.fixture(autouse=True)
def _fast_password_hasher(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
