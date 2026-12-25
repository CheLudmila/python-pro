import re
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.urls import reverse

from catalog.models import Book, Order

from .factories import AuthorFactory, BookFactory, CategoryFactory, OrderFactory, OrderItemFactory, PaidOrderFactory

pytestmark = pytest.mark.django_db


# --- catalog -------------------------------------------------------------

def test_book_list_is_public_and_paginated(client):
    BookFactory.create_batch(13)
    response = client.get(reverse("catalog:book_list"))
    assert response.status_code == 200
    assert len(response.context["books"]) == 12
    assert client.get(reverse("catalog:book_list"), {"page": 2}).context["page_obj"].number == 2


def test_book_list_filters_by_query_category_and_stock(client):
    cat = CategoryFactory(slug="fic")
    BookFactory(title="Wanted", category=cat, stock=1)
    BookFactory(title="Wanted sold out", category=cat, stock=0)
    BookFactory(title="Wanted elsewhere", stock=1)
    response = client.get(reverse("catalog:book_list"), {"q": "wanted", "category": "fic", "in_stock": "on"})
    assert [b.title for b in response.context["books"]] == ["Wanted"]


def test_book_list_empty_state(client):
    assert "Книг не знайдено." in client.get(reverse("catalog:book_list")).content.decode()


def test_book_detail_shows_book_and_hides_add_form_when_sold_out(client):
    sold_out = BookFactory(stock=0)
    html = client.get(reverse("catalog:book_detail", args=[sold_out.pk])).content.decode()
    assert sold_out.title in html
    assert "До кошика" not in html


def test_book_detail_404(client):
    assert client.get(reverse("catalog:book_detail", args=[999])).status_code == 404


def test_book_create_requires_login_and_permission(client, user, category):
    url = reverse("catalog:book_create")
    assert client.get(url).status_code == 302
    client.force_login(user)
    assert client.get(url).status_code == 403


def test_editor_can_create_update_and_delete_book(client, editor, category):
    client.force_login(editor)
    response = client.post(reverse("catalog:book_create"), {
        "title": "New", "new_authors": "Me", "category": category.pk, "price": "9.99", "stock": 1,
    })
    book = Book.objects.get(title="New")
    assert response.status_code == 302 and response.url == reverse("catalog:book_detail", args=[book.pk])
    client.post(reverse("catalog:book_update", args=[book.pk]), {
        "title": "Renamed", "new_authors": "Me", "category": category.pk, "price": "9.99", "stock": 1,
    })
    book.refresh_from_db()
    assert book.title == "Renamed"
    client.post(reverse("catalog:book_delete", args=[book.pk]))
    assert not Book.objects.filter(pk=book.pk).exists()


def test_book_create_invalid_form_shows_errors(client, editor, category):
    client.force_login(editor)
    response = client.post(reverse("catalog:book_create"), {"title": "", "category": category.pk})
    assert response.status_code == 200
    assert response.context["form"].errors


# --- cart ----------------------------------------------------------------

def test_cart_add_and_remove(client, book):
    client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 2})
    response = client.get(reverse("catalog:cart"))
    assert response.context["total"] == book.price * 2
    client.post(reverse("catalog:cart_remove", args=[book.pk]))
    assert client.get(reverse("catalog:cart")).context["items"] == []


def test_cart_rejects_quantity_above_stock(client, book):
    response = client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 99}, follow=True)
    assert "На складі недостатньо примірників." in response.content.decode()
    assert response.context["items"] == []


def test_cart_rejects_invalid_quantity(client, book):
    response = client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": "abc"}, follow=True)
    assert "Введіть цілу кількість" in response.content.decode()


def test_cart_clear_and_get_not_allowed(client, book):
    client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 1})
    client.post(reverse("catalog:cart_clear"))
    assert client.get(reverse("catalog:cart")).context["items"] == []
    assert client.get(reverse("catalog:cart_add", args=[book.pk])).status_code == 405


def test_cart_marks_deleted_book_unavailable(client, book):
    client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 1})
    Book.objects.filter(pk=book.pk).delete()
    response = client.get(reverse("catalog:cart"))
    assert response.context["can_checkout"] is False
    assert "Книгу видалено з каталогу" in response.content.decode()


def cart_badge(response):
    region = re.search(r'id="cart-count" data-live-region>(.*?)</span></a>', response.content.decode(), re.S)[1]
    return re.sub(r"<[^>]+>", "", region).strip()


def test_filters_show_the_number_of_books(client):
    novels, poems = CategoryFactory(slug="novels"), CategoryFactory(slug="poems")
    BookFactory(category=novels, language="uk", price="100").authors.set([AuthorFactory(), AuthorFactory()])
    BookFactory(category=novels, language="en", price="300")
    BookFactory(category=poems, language="uk", price="300")
    response = client.get("/", {"category": "novels", "price_min": "200"})
    facets = {
        name: {option["value"]: option["count"] for option in options}
        for name, options in response.context["facets"].items()
    }
    assert facets == {"category": {"": 2, "novels": 1, "poems": 1}, "language": {"": 1, "en": 1}}
    assert [option["value"] for option in response.context["facets"]["category"] if option["checked"]] == ["novels"]


def test_filters_in_use_can_be_removed_one_by_one(client):
    category = CategoryFactory(slug="novels", name="Романи")
    BookFactory(category=category, title="Книга", price="300")
    response = client.get("/", {"q": "книга", "category": "novels", "price_min": "200", "in_stock": "on"})
    chips = {chip["label"]: chip["query"] for chip in response.context["active_filters"]}
    assert list(map(str, chips)) == ["«книга»", "Романи", "від 200 грн", "Лише в наявності"]
    left = client.get("/?" + chips[category]).context["filter_form"].cleaned_data
    assert left["category"] is None and left["price_min"] == 200 and left["q"] == "книга"
    assert client.get("/").context["active_filters"] == []


def test_catalog_with_an_invalid_filter_still_opens(client, book):
    response = client.get("/", {"price_min": "abc", "category": "missing"})
    assert response.status_code == 200
    assert response.context["active_filters"] == [] and list(response.context["books"]) == [book]


@pytest.mark.parametrize("signed_in", [False, True])
def test_menu_shows_the_number_of_copies(client, user, book, signed_in):
    if signed_in:
        client.force_login(user)
    other = BookFactory(stock=5)
    assert cart_badge(client.get("/")) == ""
    client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 2})
    response = client.post(reverse("catalog:cart_add", args=[other.pk]), {"quantity": 1}, follow=True)
    assert cart_badge(response) == cart_badge(client.get("/")) == "3"
    assert f"«{other.title}» у кошику." in response.content.decode()
    client.post(reverse("catalog:cart_clear"))
    assert cart_badge(client.get("/")) == ""


def menu_links(client, url="/"):
    html = client.get(url).content.decode()
    return re.findall(r'<a [^>]*href="([^"]+)"', html[:html.index("</header>")])


def test_menu_lists_categories_with_books(client):
    book = BookFactory(category=CategoryFactory(slug="novels"))
    CategoryFactory(slug="empty")
    links = menu_links(client, reverse("catalog:book_detail", args=[book.pk]))
    assert "/?category=novels" in links and "/?category=empty" not in links
    html = client.get("/", {"category": "novels"}).content.decode()
    assert re.search(r'href="/\?category=novels" aria-current="page"', html)


def test_menu_puts_the_ninth_category_under_more(client):
    for index in range(8):
        BookFactory(category=CategoryFactory(slug=f"c{index}", name=f"Категорія {index}"))
    html = client.get("/").content.decode()
    menu = html.index('id="categories-menu"')
    assert html.index("/?category=c7") < menu < html.index(reverse("catalog:author_list"))
    BookFactory(category=CategoryFactory(slug="c8", name="Категорія 8"))
    html = client.get("/").content.decode()
    assert html.index('id="categories-menu"') < html.index("/?category=c8")


def test_staff_links_are_only_in_the_menu_of_the_staff(client, user, admin_user):
    staff = {reverse("catalog:book_create"), reverse("catalog:sales_report"), reverse("admin:index")}
    assert not staff & set(menu_links(client)) and reverse("accounts:login") in menu_links(client)
    client.force_login(user)
    assert not staff & set(menu_links(client)) and reverse("accounts:orders") in menu_links(client)
    client.force_login(admin_user)
    assert staff <= set(menu_links(client))


@pytest.mark.parametrize("url, form", [("/", "filter-form"), ("/cart/", "search-form")])
def test_search_is_on_every_page_and_keeps_the_filters_of_the_catalog(client, url, form):
    html = client.get(url, {"q": "Франко"}).content.decode()
    field = re.search(r'<input type="search"[^>]*>', html)[0]
    assert f'form="{form}"' in field and 'value="Франко"' in field
    assert html.count('name="q"') == 1 and f'id="{form}"' in html


def test_theme_is_set_before_the_page_is_drawn(client):
    html = client.get("/").content.decode()
    head = html[:html.index("</head>")]
    script = re.search(r'<script src="[^"]*theme[^"]*\.js"[^>]*>', head)[0]
    assert "defer" not in script and "async" not in script
    assert 'id="theme-switch"' in html and 'aria-label="Темна тема"' in html


def test_pages_have_the_regions_store_js_replaces(auth_client, book):
    """store.js reloads the page when the answer has no region named in ``data-live``."""
    auth_client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 1})
    cart = auth_client.get(reverse("catalog:cart")).content.decode()
    detail = auth_client.post(
        reverse("catalog:wishlist_toggle", args=[book.pk]), {"add": "1"}, follow=True,
    ).content.decode()
    assert "Книга в обраному." in detail
    for html, region in ((cart, "cart"), (detail, "wishlist")):
        assert re.search(rf'<\w+[^>]*id="{region}"[^>]*data-live-region', html)
        assert 'id="messages"' in html and 'id="cart-count"' in html
    assert set(re.findall(r'data-live="(\w+)"', cart + detail)) == {"cart", "wishlist"}


# --- orders / payment (Stripe and e-mail mocked) -------------------------

def test_checkout_requires_login(client):
    assert client.post(reverse("catalog:checkout"), {"email": "a@b.com"}).status_code == 302


def test_checkout_invalid_email_rerenders_cart(auth_client, book):
    auth_client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 1})
    response = auth_client.post(reverse("catalog:checkout"), {"email": "bad"})
    assert response.status_code == 200
    assert response.context["form"].errors


@pytest.mark.parametrize("current, shown", [
    (1, ["1", "2", "…", "9"]), (5, ["1", "…", "4", "5", "6", "…", "9"]), (9, ["1", "…", "8", "9"]),
])
def test_page_numbers(client, category, current, shown):
    BookFactory.create_batch(12 * 8 + 1, category=category)
    html = client.get(reverse("catalog:book_list"), {"category": category.pk, "page": current}).content.decode()
    nav = html[html.index('<ul class="pagination'):]
    nav = nav[:nav.index("</ul>")]
    labels = re.findall(r'class="page-link"[^>]*>([^<]+)<', nav)
    assert labels == ["Назад", *shown, "Далі"]
    assert f'aria-current="page">{current}<' in nav
    # The filters stay in the links; there is nowhere to go back from the first page or on from the last one.
    links = re.findall(r'href="([^"]+)"', nav)
    assert links and all(f"category={category.pk}" in link for link in links)
    assert (f"page={current - 1}" in nav, f"page={current + 1}" in nav) == (current > 1, current < 9)


def test_checkout_empty_cart_redirects_with_error(auth_client):
    response = auth_client.post(reverse("catalog:checkout"), {"email": "a@b.com"}, follow=True)
    assert "Перевірте наявність книг" in response.content.decode()
    assert Order.objects.count() == 0


def test_checkout_sends_confirmation_email_via_mock(auth_client, book, django_capture_on_commit_callbacks):
    auth_client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 2})
    with patch("catalog.emails.send_mail") as send_mail:
        with django_capture_on_commit_callbacks(execute=True):
            auth_client.post(reverse("catalog:checkout"), {"email": "buyer@example.com"})
    send_mail.assert_called_once()
    subject, body, _sender, recipients = send_mail.call_args.args
    assert subject == "Замовлення створено"
    assert "85.00" in body and recipients == ["buyer@example.com"]


def test_order_detail_is_private_to_owner(auth_client):
    foreign = OrderFactory()
    assert auth_client.get(reverse("catalog:order_detail", args=[foreign.pk])).status_code == 404


def test_order_pay_without_stripe_keys_shows_message(auth_client, user, settings):
    settings.STRIPE_SECRET_KEY = ""
    settings.DEMO_PAYMENT = False
    order = OrderFactory(user=user)
    response = auth_client.post(reverse("catalog:order_pay", args=[order.pk]), follow=True)
    assert "Оплата Stripe поки недоступна." in response.content.decode()


def test_order_pay_creates_session_with_mocked_stripe(auth_client, user, stripe_settings):
    order = OrderFactory(user=user)
    OrderItemFactory(order=order, quantity=2, unit_price="12.34")
    session = SimpleNamespace(id="cs_1", url="https://checkout.stripe.com/pay/cs_1", status="open")
    with patch("stripe.checkout.Session.create", return_value=session) as create:
        response = auth_client.post(reverse("catalog:order_pay", args=[order.pk]))
    assert response.url == session.url
    assert create.call_args.kwargs["line_items"][0]["price_data"]["unit_amount"] == 1234
    order.refresh_from_db()
    assert order.stripe_session_id == "cs_1"


def test_order_pay_handles_stripe_error(auth_client, user, stripe_settings):
    import stripe

    order = OrderFactory(user=user)
    OrderItemFactory(order=order)
    with patch("stripe.checkout.Session.create", side_effect=stripe.APIConnectionError("boom")):
        response = auth_client.post(reverse("catalog:order_pay", args=[order.pk]), follow=True)
    assert "Не вдалося відкрити Stripe Checkout" in response.content.decode()


def test_order_pay_already_paid_redirects_without_stripe_call(auth_client, user, stripe_settings):
    order = PaidOrderFactory(user=user)
    with patch("stripe.checkout.Session.create") as create:
        response = auth_client.post(reverse("catalog:order_pay", args=[order.pk]))
    assert response.status_code == 302
    create.assert_not_called()


def test_webhook_without_secret_returns_503(client, settings):
    settings.STRIPE_WEBHOOK_SECRET = ""
    assert client.post(reverse("catalog:stripe_webhook"), "{}", content_type="application/json").status_code == 503


def test_webhook_marks_order_paid_with_mocked_event(client, stripe_settings):
    order = OrderFactory(stripe_session_id="cs_9")
    OrderItemFactory(order=order, quantity=1, unit_price="10.00")
    event = SimpleNamespace(type="checkout.session.completed", data=SimpleNamespace(object=SimpleNamespace(
        id="cs_9", payment_status="paid", currency="uah", amount_total=1000)))
    with patch("stripe.Webhook.construct_event", return_value=event):
        response = client.post(reverse("catalog:stripe_webhook"), "{}", content_type="application/json")
    assert response.status_code == 200
    order.refresh_from_db()
    assert order.paid_at is not None


def test_webhook_ignores_wrong_amount(client, stripe_settings):
    order = OrderFactory(stripe_session_id="cs_9")
    OrderItemFactory(order=order, quantity=1, unit_price="10.00")
    event = SimpleNamespace(type="checkout.session.completed", data=SimpleNamespace(object=SimpleNamespace(
        id="cs_9", payment_status="paid", currency="uah", amount_total=1)))
    with patch("stripe.Webhook.construct_event", return_value=event):
        client.post(reverse("catalog:stripe_webhook"), "{}", content_type="application/json")
    order.refresh_from_db()
    assert order.paid_at is None


def test_webhook_bad_signature_returns_400(client, stripe_settings):
    import stripe

    with patch("stripe.Webhook.construct_event", side_effect=stripe.SignatureVerificationError("x", "sig")):
        response = client.post(reverse("catalog:stripe_webhook"), "{}", content_type="application/json")
    assert response.status_code == 400
