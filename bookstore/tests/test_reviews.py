"""Reviews, the rating and the wishlist."""

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework.test import APIClient

from catalog.models import Book, Order, Review, WishlistItem

from .factories import AuthorFactory, BookFactory, OrderFactory, OrderItemFactory, AdminFactory, UserFactory

pytestmark = pytest.mark.django_db
REVIEWS, WISHLIST = "/api/v1/reviews/", "/api/v1/wishlist/"


def api_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def api(user):
    return api_for(user)


def deliver(user, book, status=Order.Status.DELIVERED):
    OrderItemFactory(order=OrderFactory(user=user, status=status), book=book)


def rate(book, *ratings, **fields):
    return [Review.objects.create(book=book, user=UserFactory(), rating=rating, **fields) for rating in ratings]


@pytest.mark.parametrize("status", Order.Status.values)
def test_only_delivered_order_allows_a_review(auth_client, api, user, book, status):
    deliver(user, book, status)
    allowed = status == Order.Status.DELIVERED
    page = auth_client.get(reverse("catalog:book_detail", args=[book.pk]))
    assert ("review_form" in page.context) is allowed
    auth_client.post(reverse("catalog:review_save", args=[book.pk]), {"rating": 5})
    assert Review.objects.exists() is allowed
    Review.objects.all().delete()
    assert api.post(REVIEWS, {"book": book.pk, "rating": 4}).status_code == (201 if allowed else 400)


def test_site_review_is_created_changed_and_deleted(auth_client, user, book):
    deliver(user, book)
    save, detail = (reverse(f"catalog:{name}", args=[book.pk]) for name in ("review_save", "book_detail"))
    auth_client.post(save, {"rating": 5, "text": "<b>Чудова</b>"})
    page = auth_client.get(detail).content.decode()
    assert "&lt;b&gt;Чудова" in page and "1 відгук" in page
    auth_client.post(save, {"rating": 2, "text": "Передумав"})
    assert Review.objects.get().rating == 2
    for bad in ({"rating": 6}, {"rating": 0}, {}, {"rating": 3, "text": "x" * 2001}):
        assert "Оберіть оцінку" in auth_client.post(save, bad, follow=True).content.decode()
    assert Review.objects.get().text == "Передумав"
    auth_client.post(reverse("catalog:review_delete", args=[book.pk]))
    assert not Review.objects.exists()


def test_api_review_rules(api, user, book):
    deliver(user, book)
    other_book = BookFactory()
    url = f"{REVIEWS}{api.post(REVIEWS, {'book': book.pk, 'rating': 5}).data['id']}/"
    assert "вже" in api.post(REVIEWS, {"book": book.pk, "rating": 1}).data["book"][0]
    assert api.patch(url, {"rating": 9}).status_code == 400
    assert api.patch(url, {"book": other_book.pk}).status_code == 400
    assert api.patch(url, {"rating": 3, "is_visible": False}).data["is_visible"] is True
    stranger = api_for(UserFactory())
    assert stranger.patch(url, {"rating": 1}).status_code == 403
    assert stranger.delete(url).status_code == 403
    assert APIClient().get(url).data["rating"] == 3
    assert APIClient().post(REVIEWS, {"book": book.pk, "rating": 5}).status_code == 401
    assert api.delete(url).status_code == 204


@pytest.mark.parametrize("rating", [0, 6])
def test_database_limits_rating_and_repeats(user, book, rating):
    with pytest.raises(IntegrityError), transaction.atomic():
        Review.objects.create(book=book, user=user, rating=rating)
    Review.objects.create(book=book, user=user, rating=1)
    with pytest.raises(IntegrityError), transaction.atomic():
        Review.objects.create(book=book, user=user, rating=2)


def test_hidden_review_leaves_rating_and_public_lists(client, api, user, book):
    rate(book, 5)
    own = Review.objects.create(book=book, user=user, rating=1, text="Спойлер")
    staff, hide = api_for(AdminFactory()), f"{REVIEWS}{own.pk}/hide/"
    book_url = f"/api/v1/books/{book.pk}/"
    assert (client.get(book_url).data["average_rating"], client.get(book_url).data["review_count"]) == (3.0, 2)
    assert api.post(hide).status_code == 403
    assert staff.post(hide).data["is_visible"] is False
    assert (client.get(book_url).data["average_rating"], client.get(book_url).data["review_count"]) == (5.0, 1)
    assert "Спойлер" not in client.get(reverse("catalog:book_detail", args=[book.pk])).content.decode()
    counts = [c.get(REVIEWS, {"book": book.pk}).data["count"] for c in (APIClient(), api, staff)]
    assert counts == [1, 2, 2]
    client.force_login(user)
    assert "Магазин приховав" in client.get(reverse("catalog:book_detail", args=[book.pk])).content.decode()
    staff.post(f"{REVIEWS}{own.pk}/show/")
    assert client.get(book_url).data["review_count"] == 2


def test_rating_with_several_authors_and_sorting(client):
    best, worst, unrated = BookFactory(title="A best"), BookFactory(title="B worst"), BookFactory(title="0 none")
    best.authors.add(AuthorFactory(name="Zed One"), AuthorFactory(name="Zed Two"))
    rate(best, 5, 4)
    rate(worst, 1)
    book = Book.objects.with_related().filter(authors__name__startswith="Zed").first()
    assert (book.average_rating, book.review_count) == (4.5, 2)
    assert list(client.get("/", {"sort": "rating"}).context["books"]) == [best, worst, unrated]
    titles = [row["title"] for row in client.get("/api/v1/books/", {"ordering": "average_rating"}).data["results"]
              if row["average_rating"]]
    assert titles == ["B worst", "A best"]


def test_reviews_are_paginated(client, book):
    rate(book, *[5] * 11)
    url = reverse("catalog:book_detail", args=[book.pk])
    assert len(client.get(url).context["page_obj"]) == 10
    assert len(client.get(url, {"page": 2}).context["page_obj"]) == 1


def test_admin_hides_but_does_not_write_reviews(client, book):
    review, = rate(book, 5)
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    url = "/admin/catalog/review/"
    assert client.get(f"{url}add/").status_code == 403
    client.post(url, {"form-TOTAL_FORMS": 1, "form-INITIAL_FORMS": 1, "form-0-id": review.pk, "_save": "1"})
    review.refresh_from_db()
    assert not review.is_visible


def test_wishlist_on_the_site(client, auth_client, user, book):
    url = reverse("catalog:wishlist_toggle", args=[book.pk])
    assert client.post(url, {"add": "1"}).url.startswith(reverse("accounts:login"))
    for _click in range(2):
        auth_client.post(url, {"add": "1"})
    assert list(auth_client.get(reverse("accounts:wishlist")).context["books"]) == [book]
    assert "Прибрати з обраного" in auth_client.get(reverse("catalog:book_detail", args=[book.pk])).content.decode()
    for _click in range(2):
        auth_client.post(url, {"add": "0"})
    assert not WishlistItem.objects.exists()


def test_wishlist_api(api, user, book):
    first, second = (api.post(WISHLIST, {"book_id": book.pk}) for _call in range(2))
    assert first.data["id"] == second.data["id"]
    assert api.get(WISHLIST).data["results"][0]["book"]["title"] == book.title
    stranger = api_for(UserFactory())
    assert stranger.get(WISHLIST).data["count"] == 0
    assert stranger.delete(f"{WISHLIST}{first.data['id']}/").status_code == 404
    assert api.delete(f"{WISHLIST}{first.data['id']}/").status_code == 204
    assert APIClient().get(WISHLIST).status_code == 401
