"""Marketing pages: when they are shown, which books and prices they have, the admin and the API."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from catalog.models import MAX_IMAGE_SIZE, Offer, Promotion, validate_image_size

from .factories import BookFactory, CategoryFactory, OfferFactory, StaffFactory

pytestmark = pytest.mark.django_db
PAGE, API = reverse("catalog:offer_list"), "/api/v1/offers/"


def days(count):
    return timezone.now() + timedelta(days=count)


def promote(*books, categories=(), **fields):
    promotion = Promotion.objects.create(name=f"Sale {Promotion.objects.count()}", percent=25, **fields)
    promotion.books.set(books)
    promotion.categories.set(categories)
    return promotion


@pytest.fixture
def manager():
    user = StaffFactory()
    user.groups.add(Group.objects.get(name="Order managers"))
    return user


@pytest.fixture
def offers():
    OfferFactory(slug="future", starts_at=days(1))
    OfferFactory(slug="off", is_active=False)
    OfferFactory(slug="ended", starts_at=days(-3), ends_at=days(-1))
    OfferFactory(slug="sale-ended", promotion=promote(starts_at=days(-3), ends_at=days(-1)))
    OfferFactory(slug="sale-off", promotion=promote(is_active=False))
    OfferFactory(slug="sale-future", promotion=promote(starts_at=days(1)))
    OfferFactory(slug="running", promotion=promote(starts_at=days(-1), ends_at=days(1)))


def test_list_has_only_running_offers(client, offers):
    assert [offer.slug for offer in client.get(PAGE).context["offers"]] == ["running"]


@pytest.mark.parametrize("slug, status, ended", [
    ("running", 200, False), ("ended", 200, True), ("sale-ended", 200, True), ("sale-off", 200, True),
    ("future", 404, None), ("off", 404, None), ("sale-future", 404, None), ("unknown", 404, None),
])
def test_page_depends_on_the_period(client, offers, slug, status, ended):
    response = client.get(reverse("catalog:offer_detail", args=[slug]))
    assert response.status_code == status
    if status == 200:
        assert ('id="offer-ended"' in response.content.decode()) is ended


def test_staff_can_preview_a_future_offer(client, manager, offers):
    client.force_login(manager)
    html = client.get(reverse("catalog:offer_detail", args=["future"])).content.decode()
    assert "Покупці ще не бачать" in html and 'id="offer-ended"' not in html


def test_page_shows_books_of_the_promotion_once_with_its_price(client):
    category = CategoryFactory()
    both = BookFactory(title="Both", price=Decimal("200"), category=category)
    BookFactory(title="By category", category=category)
    BookFactory(title="Other")
    offer = OfferFactory(promotion=promote(both, categories=[category]))
    response = client.get(offer.get_absolute_url())
    assert [book.title for book in response.context["books"]] == ["Both", "By category"]
    assert "150,00" in response.content.decode() and "−25%" in response.content.decode()


def test_ended_offer_shows_no_books(client):
    offer = OfferFactory(promotion=promote(BookFactory()), starts_at=days(-2), ends_at=days(-1))
    assert not client.get(offer.get_absolute_url()).context["books"]


def test_last_day_is_the_earlier_end():
    sale_end, offer_end = days(2), days(5)
    offer = OfferFactory(promotion=promote(ends_at=sale_end), ends_at=offer_end)
    assert offer.last_day == sale_end
    offer.promotion = None
    assert offer.last_day == offer_end
    assert OfferFactory().last_day is None


def test_menu_link_appears_with_a_running_offer(client):
    assert f'href="{PAGE}"' not in client.get("/").content.decode()
    OfferFactory()
    assert f'href="{PAGE}"' in client.get("/").content.decode()


def test_text_is_translated_and_escaped(client):
    offer = OfferFactory(title="Знижки", title_en="Sale", text="<script>x</script>")
    html = client.get(offer.get_absolute_url()).content.decode()
    assert "Знижки" in html and "<script>x" not in html
    client.cookies["django_language"] = "en"
    assert "<h1>Sale</h1>" in client.get(offer.get_absolute_url()).content.decode()


def test_large_picture_is_rejected():
    validate_image_size(SimpleUploadedFile("a.png", b"x"))
    with pytest.raises(ValidationError):
        validate_image_size(SimpleUploadedFile("a.png", b"x" * (MAX_IMAGE_SIZE + 1)))


def test_managers_write_offers_in_the_admin(client, manager):
    client.force_login(manager)
    data = {"title": "Нова", "slug": "nova", "text": "Текст", "starts_at_0": "02.01.2026", "starts_at_1": "10:00",
            "ends_at_0": "01.01.2026", "ends_at_1": "10:00", "is_active": "on"}
    url = reverse("admin:catalog_offer_add")
    assert "Кінець періоду" in client.post(url, data).content.decode()
    assert client.post(url, data | {"ends_at_0": "", "ends_at_1": ""}).status_code == 302
    assert "Нова" in client.get(reverse("admin:catalog_offer_changelist")).content.decode()


def test_api_for_visitors(offers):
    guest = APIClient()
    slugs = {row["slug"] for row in guest.get(API).data["results"]}
    assert slugs == {"ended", "sale-ended", "sale-off", "running"}
    running = guest.get(API, {"running": "true"}).data["results"]
    assert [(row["slug"], row["percent"]) for row in running] == [("running", 25)]
    assert guest.get(f"{API}{Offer.objects.get(slug='future').pk}/").status_code == 404
    assert guest.post(API, {}).status_code == 401


def test_api_finds_books_of_a_running_offer():
    book = BookFactory()
    BookFactory()
    offer = OfferFactory(promotion=promote(book))
    guest = APIClient()
    assert [row["id"] for row in guest.get("/api/v1/books/", {"offer": offer.pk}).data["results"]] == [book.pk]
    Offer.objects.update(is_active=False)
    assert guest.get("/api/v1/books/", {"offer": offer.pk}).data["count"] == 0


def test_api_for_staff(user, manager, offers):
    api = APIClient()
    api.force_authenticate(user)
    row = {"title": "Нова", "slug": "nova", "text": "Текст", "starts_at": "2026-01-02T10:00Z",
           "ends_at": "2026-01-01T10:00Z"}
    assert api.post(API, row).status_code == 403
    api.force_authenticate(manager)
    assert api.get(API).data["count"] == 7
    assert "ends_at" in api.post(API, row).data
    created = api.post(API, row | {"ends_at": "2026-01-03T10:00Z"})
    assert created.status_code == 201 and created.data["percent"] is None
    assert api.delete(f"{API}{created.data['id']}/").status_code == 204
