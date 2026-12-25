"""Customer account: unique email, profile, addresses, own orders, password reset, shared cart."""

import re

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import Address, User
from catalog.models import CartItem, Order

from .factories import TEST_PASSWORD, BookFactory, OrderFactory, PaidOrderFactory, UserFactory

pytestmark = pytest.mark.django_db
PROFILE, ADDRESSES = "/api/v1/profile/", "/api/v1/addresses/"
NEW_PASSWORD = "An0ther-pass-for-tests"
ADDRESS = {
    "recipient": "Леся Українка", "phone": "+380 44 123 45 67", "city": "Київ",
    "street": "вул. Саксаганського, 97", "postal_code": "01032",
}


@pytest.fixture
def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def add_address(user, **fields):
    return Address.objects.create(user=user, **{**ADDRESS, **fields})


def defaults(user):
    return list(user.addresses.filter(is_default=True).values_list("pk", flat=True))


# Unique email


def test_registration_rejects_taken_email_in_any_case(client, user):
    response = client.post(reverse("accounts:register"), {
        "username": "other", "email": user.email.upper(), "password1": TEST_PASSWORD, "password2": TEST_PASSWORD,
    })
    assert response.context["form"].errors["email"] == ["Обліковий запис із цією адресою вже існує."]
    assert not User.objects.filter(username="other").exists()


def test_database_rejects_duplicate_email_but_allows_empty(user):
    UserFactory.create_batch(2, email="")
    with pytest.raises(IntegrityError), transaction.atomic():
        UserFactory(email=user.email.upper())


@pytest.mark.django_db(transaction=True)
def test_migration_names_accounts_with_the_same_email():
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    before = [("accounts", "0002_catalog_editors")]
    try:
        executor = MigrationExecutor(connection)
        executor.migrate(before)
        old_user = executor.loader.project_state(before).apps.get_model("accounts", "User")
        old_user.objects.create(username="first", email="Same@example.com")
        old_user.objects.create(username="second", email="same@example.com")
        with pytest.raises(RuntimeError, match="first, second"):
            MigrationExecutor(connection).migrate(latest)
        old_user.objects.filter(username="second").update(email="")
    finally:
        MigrationExecutor(connection).migrate(latest)
    assert User.objects.count() == 2


# Profile


@pytest.mark.parametrize("name", ["profile", "password_change", "orders", "addresses", "address_create"])
def test_account_pages_need_login(client, auth_client, name):
    url = reverse(f"accounts:{name}")
    assert client.get(url).url == f"{reverse('accounts:login')}?next={url}"
    assert auth_client.get(url).status_code == 200


def test_name_changes_without_password(auth_client, user):
    auth_client.post(reverse("accounts:profile"), {"first_name": "Леся", "last_name": "", "email": user.email})
    user.refresh_from_db()
    assert user.first_name == "Леся"


@pytest.mark.parametrize("password, changed", [(TEST_PASSWORD, True), ("wrong", False), ("", False)])
def test_email_changes_only_with_password(auth_client, api, user, password, changed):
    auth_client.post(reverse("accounts:profile"), {"email": "site@example.com", "current_password": password})
    user.refresh_from_db()
    assert (user.email == "site@example.com") is changed
    response = api.patch(PROFILE, {"email": "api@example.com", "current_password": password})
    assert response.status_code == (200 if changed else 400)
    user.refresh_from_db()
    assert (user.email == "api@example.com") is changed
    assert user.check_password(TEST_PASSWORD)


def test_profile_rejects_foreign_email_and_keeps_own(auth_client, api, user):
    other = UserFactory()
    page = auth_client.post(
        reverse("accounts:profile"), {"email": other.email.upper(), "current_password": TEST_PASSWORD},
    )
    assert "email" in page.context["form"].errors
    assert "email" in api.patch(PROFILE, {"email": other.email, "current_password": TEST_PASSWORD}).data
    assert api.patch(PROFILE, {"email": user.email, "last_name": "Косач"}).data["last_name"] == "Косач"
    assert api.patch(PROFILE, {"username": "hacker", "is_staff": True}).data["username"] == user.username
    user.refresh_from_db()
    assert not user.is_staff


# Password


def test_password_change_keeps_session_and_revokes_api_tokens(client, user):
    client.force_login(user)
    api = APIClient()
    tokens = api.post("/api/v1/token/", {"username": user.username, "password": TEST_PASSWORD}).data
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    assert api.get(PROFILE).status_code == 200
    response = client.post(reverse("accounts:password_change"), {
        "old_password": TEST_PASSWORD, "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD,
    }, follow=True)
    assert "Пароль змінено." in response.content.decode()
    assert api.get(PROFILE).status_code == 401
    refreshed = APIClient().post("/api/v1/token/refresh/", {"refresh": tokens["refresh"]}).data
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {refreshed.get('access', '')}")
    assert api.get(PROFILE).status_code == 401


def test_password_reset_link_works_once(client, user, mailoutbox):
    response = client.post(reverse("accounts:password_reset"), {"email": user.email.upper()}, follow=True)
    assert response.status_code == 200
    mail, = mailoutbox
    assert (mail.to, mail.subject) == ([user.email], "Відновлення пароля · Книжковий магазин")
    link = re.search(r"http://testserver(/\S+)", mail.body).group(1)
    form = client.get(link, follow=True)
    data = {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD}
    assert client.post(form.redirect_chain[-1][0], data, follow=True).status_code == 200
    user.refresh_from_db()
    assert user.check_password(NEW_PASSWORD)
    assert "Посилання вже використано" in client.get(link, follow=True).content.decode()


def test_password_reset_does_not_reveal_unknown_email(client, mailoutbox):
    response = client.post(reverse("accounts:password_reset"), {"email": "nobody@example.com"})
    assert response.url == reverse("accounts:password_reset_done")
    assert not mailoutbox


# Addresses


def test_there_is_always_one_default_address(user):
    first, second, third = (add_address(user, city=city) for city in ("Київ", "Львів", "Одеса"))
    assert defaults(user) == [first.pk]
    second.is_default = True
    second.save()
    assert defaults(user) == [second.pk]
    second.is_default = False
    second.save()
    assert defaults(user) == [second.pk]
    second.delete()
    assert defaults(user) == [third.pk]
    user.addresses.get(pk=first.pk).delete()
    third.delete()
    assert not user.addresses.exists()


def test_addresses_on_the_site(auth_client, user):
    auth_client.post(reverse("accounts:address_create"), ADDRESS)
    auth_client.post(reverse("accounts:address_create"), ADDRESS | {"city": "Львів"})
    first = user.addresses.get(city="Київ")
    lviv = user.addresses.get(city="Львів")
    auth_client.post(reverse("accounts:address_default", args=[lviv.pk]))
    assert defaults(user) == [lviv.pk]
    auth_client.post(reverse("accounts:address_update", args=[first.pk]), ADDRESS | {"city": "Одеса"})
    page = auth_client.get(reverse("accounts:addresses")).content.decode()
    assert "Одеса" in page and "Львів" in page
    auth_client.post(reverse("accounts:address_delete", args=[lviv.pk]))
    assert list(user.addresses.values_list("city", "is_default")) == [("Одеса", True)]


@pytest.mark.parametrize("phone, valid", [
    ("+380441234567", True), ("(044) 123-45-67", True), ("12345", False), ("телефон", False),
    ("1234567890123456", False),
])
def test_phone_validation(api, phone, valid):
    assert api.post(ADDRESSES, ADDRESS | {"phone": phone}).status_code == (201 if valid else 400)


def test_foreign_addresses_are_invisible(auth_client, api):
    foreign = add_address(UserFactory())
    assert auth_client.get(reverse("accounts:address_update", args=[foreign.pk])).status_code == 404
    for name in ("address_delete", "address_default"):
        assert auth_client.post(reverse(f"accounts:{name}", args=[foreign.pk])).status_code == 404
    assert api.get(ADDRESSES).data["count"] == 0
    assert api.delete(f"{ADDRESSES}{foreign.pk}/").status_code == 404
    assert Address.objects.filter(pk=foreign.pk).exists()


def test_addresses_api(api, user):
    first = api.post(ADDRESSES, ADDRESS).data
    second = api.post(ADDRESSES, ADDRESS | {"is_default": True}).data
    assert (first["is_default"], second["is_default"]) == (True, True)
    assert defaults(user) == [second["id"]]
    assert api.patch(f"{ADDRESSES}{first['id']}/", {"is_default": True}).data["is_default"] is True
    assert defaults(user) == [first["id"]]
    assert APIClient().get(ADDRESSES).status_code == 401


# My orders


def test_my_orders_shows_only_own_and_filters_by_status(auth_client, user):
    own, paid, foreign = OrderFactory(user=user), PaidOrderFactory(user=user), OrderFactory()
    url = reverse("accounts:orders")
    assert set(auth_client.get(url).context["orders"]) == {own, paid}
    assert list(auth_client.get(url, {"status": "paid"}).context["orders"]) == [paid]
    assert set(auth_client.get(url, {"status": "nonsense"}).context["orders"]) == {own, paid}
    assert str(foreign.pk) not in auth_client.get(url).content.decode()


def test_my_orders_are_paginated(auth_client, user, django_assert_max_num_queries):
    OrderFactory.create_batch(11, user=user)
    with django_assert_max_num_queries(12):  # five are for the menu: cart size, categories, sales, offers, news
        assert len(auth_client.get(reverse("accounts:orders")).context["orders"]) == 10
    assert len(auth_client.get(reverse("accounts:orders"), {"page": 2}).context["orders"]) == 1


# One cart for the site and the API


def test_cart_is_shared_by_site_and_api(auth_client, api, book):
    auth_client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 2})
    assert api.get("/api/v1/cart/").data["items"][0]["quantity"] == 2
    api.post("/api/v1/cart/items/", {"book_id": book.pk, "quantity": 1})
    assert auth_client.get(reverse("catalog:cart")).context["items"][0]["quantity"] == 3
    api.delete("/api/v1/cart/clear/")
    assert auth_client.get(reverse("catalog:cart")).context["items"] == []


def test_guest_cart_joins_user_cart_after_login(client, user, book):
    other, sold_out = BookFactory(stock=2), BookFactory(stock=1)
    client.force_login(user)
    client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 4})
    client.logout()
    for item, quantity in ((book, 3), (other, 1), (sold_out, 1)):
        client.post(reverse("catalog:cart_add", args=[item.pk]), {"quantity": quantity})
    sold_out.stock = 0
    sold_out.save()
    client.post(reverse("accounts:login"), {"username": user.username, "password": TEST_PASSWORD})
    assert dict(CartItem.objects.values_list("book_id", "quantity")) == {book.pk: 5, other.pk: 1}
    client.logout()
    assert client.get(reverse("catalog:cart")).context["items"] == []


def test_order_is_not_created_from_a_cart_changed_elsewhere(auth_client, api, book):
    auth_client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 1})
    form = auth_client.get(reverse("catalog:cart")).context["form"].initial
    api.post("/api/v1/cart/items/", {"book_id": book.pk, "quantity": 2})
    page = auth_client.post(reverse("catalog:checkout"), form, follow=True)
    assert "Кошик змінився" in page.content.decode()
    assert not Order.objects.exists()
    assert auth_client.post(reverse("catalog:checkout"), page.context["form"].initial).status_code == 302
    assert Order.objects.get().items.get().quantity == 3
