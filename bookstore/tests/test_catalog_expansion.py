"""Authors, publishers, book details, covers, demo data and the author migration."""

from io import BytesIO

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.models import ProtectedError
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from catalog.fields import normalize_isbn, validate_isbn
from catalog.forms import BookForm
from catalog.models import MAX_COVER_SIZE, Author, Book, Category, Publisher, validate_cover_size
from catalog.queries import search_books

from .factories import AuthorFactory, BookFactory, CategoryFactory, PublisherFactory, AdminFactory, UserFactory

pytestmark = pytest.mark.django_db
BOOKS = "/api/v1/books/"


def png(name="cover.png"):
    buffer = BytesIO()
    Image.new("RGB", (4, 6), "red").save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


@pytest.fixture
def admin_api():
    client = APIClient()
    client.force_authenticate(AdminFactory())
    return client


@pytest.fixture
def form_data():
    return {"title": "T", "category": CategoryFactory().pk, "price": "10", "stock": 1}


# ISBN, year, cover


@pytest.mark.parametrize("raw", ["978-0-306-40615-7", "9780306406157", "0-306-40615-2", " 0306406152 "])
def test_isbn_is_stored_as_13_digits(raw):
    assert normalize_isbn(raw) == "9780306406157"
    assert Book.objects.get(pk=BookFactory(isbn=raw).pk).isbn == "9780306406157"


@pytest.mark.parametrize("value", ["9780306406158", "0306406153", "123", "abc", "1234567890128"])
def test_invalid_isbn_is_rejected(value):
    with pytest.raises(ValidationError):
        validate_isbn(normalize_isbn(value))


def test_isbn_form_accepts_hyphens_and_finds_duplicates(form_data):
    data = form_data | {"new_authors": "A", "isbn": "978-0-306-40615-7"}
    form = BookForm(data)
    assert form.is_valid(), form.errors
    form.save()
    assert "isbn" in BookForm(data | {"isbn": "0306406152"}).errors


def test_many_books_may_have_no_isbn(form_data):
    for _index in range(2):
        form = BookForm(form_data | {"new_authors": "A", "isbn": ""})
        assert form.is_valid(), form.errors
        assert form.save().isbn is None


@pytest.mark.parametrize("shift, valid", [(0, True), (1, True), (2, False)])
def test_publication_year_limit(form_data, shift, valid):
    year = timezone.localdate().year + shift
    assert ("year" not in BookForm(form_data | {"year": year}).errors) is valid


def test_cover_upload_and_display(client, editor, form_data):
    client.force_login(editor)
    client.post(reverse("catalog:book_create"), form_data | {"new_authors": "A", "cover": png()})
    book = Book.objects.get()
    assert book.cover.url in client.get("/").content.decode()
    bad = SimpleUploadedFile("x.png", b"not an image", content_type="image/png")
    assert "cover" in BookForm(form_data, {"cover": bad}).errors


def test_cover_size_limit():
    validate_cover_size(SimpleUploadedFile("a.png", b"x" * MAX_COVER_SIZE))
    with pytest.raises(ValidationError):
        validate_cover_size(SimpleUploadedFile("a.png", b"x" * (MAX_COVER_SIZE + 1)))


# Authors in the form


def test_form_reuses_existing_author_and_creates_new(form_data):
    existing = AuthorFactory(name="Леся Українка")
    form = BookForm(form_data | {"new_authors": " леся  українка , Новий Автор,"})
    assert form.is_valid(), form.errors
    assert set(form.save().authors.all()) == {existing, Author.objects.get(name="Новий Автор")}


def test_form_requires_an_author_and_limits_name_length(form_data):
    assert "authors" in BookForm(form_data).errors
    assert "new_authors" in BookForm(form_data | {"new_authors": "x" * 256}).errors


# Search, filters, sorting, pages


def test_search_ignores_case_in_ukrainian_and_does_not_duplicate():
    book = BookFactory(title="Кобзар", author="Тарас Шевченко")
    book.authors.add(AuthorFactory(name="Тарас Інший"))
    assert list(search_books("кобзар")) == [book]
    assert list(search_books("ТАРАС")) == [book]
    assert not search_books("100%").exists() and not search_books("К_бзар").exists()


@pytest.mark.parametrize("query, titles", [
    ({}, ["A", "B", "C"]),
    ({"sort": "price"}, ["C", "A", "B"]),
    ({"sort": "-price"}, ["B", "A", "C"]),
    ({"sort": "-year"}, ["C", "A", "B"]),
    ({"sort": "newest"}, ["C", "B", "A"]),
    ({"language": "en"}, ["B"]),
    ({"price_min": "20", "price_max": "30"}, ["A", "B"]),
    ({"price_min": "0", "price_max": "10"}, ["C"]),
])
def test_catalog_filters_and_sorting(client, query, titles):
    BookFactory(title="A", price="20", year=2000, language="uk")
    BookFactory(title="B", price="30", year=None, language="en")
    BookFactory(title="C", price="10", year=2020, language="uk")
    assert [book.title for book in client.get("/", query).context["books"]] == titles


def test_catalog_filters_by_author_and_publisher(client):
    book = BookFactory(author="One", publisher=PublisherFactory())
    BookFactory(author="Two")
    for query in ({"author": book.authors.get().pk}, {"publisher": book.publisher.pk}):
        assert list(client.get("/", query).context["books"]) == [book]


@pytest.mark.parametrize("kind", ["author", "publisher"])
def test_author_and_publisher_pages(client, kind):
    owner = {"author": AuthorFactory, "publisher": PublisherFactory}[kind](name="Owner name")
    book = BookFactory(title="Owned")
    book.authors.set([owner]) if kind == "author" else Book.objects.update(publisher=owner)
    BookFactory(title="Unrelated")
    assert "Owner name" in client.get(reverse(f"catalog:{kind}_list")).content.decode()
    page = client.get(reverse(f"catalog:{kind}_detail", args=[owner.pk]))
    assert list(page.context["books"]) == [book]
    assert client.get(reverse(f"catalog:{kind}_detail", args=[owner.pk + 100])).status_code == 404
    detail = client.get(reverse("catalog:book_detail", args=[book.pk])).content.decode()
    assert reverse(f"catalog:{kind}_detail", args=[owner.pk]) in detail


def test_catalog_query_count_does_not_grow(client, django_assert_max_num_queries):
    BookFactory.create_batch(12, publisher=PublisherFactory())
    with django_assert_max_num_queries(11):  # three are for the menu, two count the books of each category and language
        client.get("/")


# Deletion rules and admin


def test_author_and_publisher_with_books_are_protected(client, admin_api):
    book = BookFactory(author="Busy", publisher=PublisherFactory())
    author, publisher = book.authors.get(), book.publisher
    with pytest.raises(ProtectedError):
        publisher.delete()
    assert admin_api.delete(f"/api/v1/authors/{author.pk}/").status_code == 409
    assert admin_api.delete(f"/api/v1/publishers/{publisher.pk}/").status_code == 409
    assert admin_api.delete(f"/api/v1/authors/{AuthorFactory().pk}/").status_code == 204
    assert admin_api.delete(f"/api/v1/publishers/{PublisherFactory().pk}/").status_code == 204

    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    free = AuthorFactory()
    client.post(f"/admin/catalog/author/{author.pk}/delete/", {"post": "yes"})
    bulk = {"action": "delete_selected", "post": "yes"}
    client.post("/admin/catalog/author/", bulk | {"_selected_action": [author.pk]})
    client.post("/admin/catalog/author/", bulk | {"_selected_action": [free.pk]})
    assert list(Author.objects.all()) == [author]
    assert client.get("/admin/catalog/publisher/").status_code == 200
    assert list(client.get("/admin/catalog/book/", {"q": "busy"}).context["cl"].queryset) == [book]


# REST API


def test_api_book_with_details_and_cover(admin_api):
    first, second, publisher = AuthorFactory(name="Anna"), AuthorFactory(name="Bob"), PublisherFactory()
    data = {
        "title": "Full", "author_ids": [second.pk, first.pk], "publisher_id": publisher.pk, "price": "1.00",
        "isbn": "0-306-40615-2", "year": 2020, "language": "en", "pages": 10, "cover": png(),
        "category_id": CategoryFactory().pk,
    }
    created = admin_api.post(BOOKS, data)
    assert created.status_code == 201, created.data
    assert created.data["author"] == "Anna, Bob"
    assert created.data["authors"] == [
        {"id": first.pk, "name": "Anna", "name_en": ""}, {"id": second.pk, "name": "Bob", "name_en": ""},
    ]
    assert created.data["publisher"] == {"id": publisher.pk, "name": publisher.name, "name_en": ""}
    assert created.data["isbn"] == "9780306406157"
    assert created.data["cover"].startswith("http://testserver/media/covers/")
    duplicate = admin_api.post(BOOKS, data | {"cover": png(), "isbn": "978-0-306-40615-7"})
    assert duplicate.status_code == 400 and "isbn" in duplicate.data
    url = f"{BOOKS}{created.data['id']}/"
    assert admin_api.patch(url, {"author_ids": [first.pk]}).data["author"] == "Anna"
    assert admin_api.patch(url, {"author_ids": []}, format="json").status_code == 400
    assert admin_api.patch(url, {"isbn": ""}).data["isbn"] is None


@pytest.mark.parametrize("params", [
    {"author": "ann"}, {"language": "en"}, {"year_min": 2010}, {"search": "ANNA"}, {"search": "9780306406157"},
])
def test_api_new_filters(params):
    book = BookFactory(title="Hit", author="Anna", language="en", year=2015, isbn="9780306406157")
    book.authors.add(AuthorFactory(name="Hanna"))
    BookFactory(title="Miss", author="Bob", language="uk", year=2000)
    assert [item["title"] for item in APIClient().get(BOOKS, params).data["results"]] == ["Hit"]


@pytest.mark.parametrize("path, model", [("authors", Author), ("publishers", Publisher)])
def test_api_authors_and_publishers_permissions(admin_api, path, model):
    url = f"/api/v1/{path}/"
    assert APIClient().post(url, {"name": "New"}).status_code == 401
    assert admin_api.post(url, {"name": "New"}).status_code == 201
    result = APIClient().get(url).data["results"][0]
    assert (result["name"], result["book_count"]) == ("New", 0)
    assert model.objects.count() == 1


# Demo data and migration


def test_seed_demo_is_valid_and_repeatable(client):
    call_command("seed_demo", verbosity=0)
    assert Book.objects.count() == 52
    assert Book.objects.filter(category__slug="self-development").exclude(cover="").count() == 27
    for book in Book.objects.all():
        book.full_clean()
    for model, field in ((Author, "name"), (Book, "title"), (Category, "name")):
        texts = model.objects.values_list(field, f"{field}_en")
        assert [text for text, translated in texts if not (translated or text.isascii())] == []
    assert not Book.objects.filter(description_en="").exists()
    Book.objects.filter(title="Кобзар").update(price="1.00", title_en="The Kobzar")
    counts = Book.objects.count(), Author.objects.count(), Publisher.objects.count()
    call_command("seed_demo", verbosity=0)
    assert counts == (Book.objects.count(), Author.objects.count(), Publisher.objects.count())
    kobzar = Book.objects.get(title="Кобзар")
    assert kobzar.price == 1 and kobzar.title_en == "The Kobzar"
    assert client.get("/").context["paginator"].num_pages == 5


@pytest.mark.django_db(transaction=True)
def test_migration_moves_text_authors_and_back():
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        executor = MigrationExecutor(connection)
        executor.migrate([("catalog", "0004_cart_cartitem")])
        apps = executor.loader.project_state([("catalog", "0004_cart_cartitem")]).apps
        category = apps.get_model("catalog", "Category").objects.create(name="C", slug="c")
        old_book = apps.get_model("catalog", "Book")
        for title, author in (("1", "Анна"), ("2", " Анна "), ("3", "Богдан"), ("4", " ")):
            old_book.objects.create(title=title, author=author, price=1, category=category)

        MigrationExecutor(connection).migrate(latest)
        assert [book.author_names for book in Book.objects.all()] == ["Анна", "Анна", "Богдан", ""]
        assert Author.objects.count() == 2

        MigrationExecutor(connection).migrate([("catalog", "0004_cart_cartitem")])
        assert list(old_book.objects.values_list("author", flat=True)) == ["Анна", "Анна", "Богдан", ""]
    finally:
        MigrationExecutor(connection).migrate(latest)
