from pathlib import Path

import polib
import pytest
from django.conf import settings
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext, ngettext

from .factories import BookFactory

pytestmark = pytest.mark.django_db
LOCALE = Path(settings.BASE_DIR) / "locale"


@pytest.mark.parametrize("lang", ["uk", "en"])
def test_po_and_mo_files_exist(lang):
    assert (LOCALE / lang / "LC_MESSAGES" / "django.po").is_file()
    assert (LOCALE / lang / "LC_MESSAGES" / "django.mo").is_file()


def test_uk_catalog_is_fully_translated_and_in_sync_with_mo():
    po = polib.pofile(str(LOCALE / "uk" / "LC_MESSAGES" / "django.po"))
    mo = polib.mofile(str(LOCALE / "uk" / "LC_MESSAGES" / "django.mo"))
    assert po.untranslated_entries() == []
    assert len(po) == len(mo)


def test_gettext_switches_between_languages():
    with translation.override("uk"):
        assert gettext("Cart") == "Кошик"
    with translation.override("en"):
        assert gettext("Cart") == "Cart"


@pytest.mark.parametrize("n, expected", [
    (1, "Знайдено 1 книгу"), (2, "Знайдено 2 книги"), (5, "Знайдено 5 книг"),
    (11, "Знайдено 11 книг"), (21, "Знайдено 21 книгу"),
])
def test_ukrainian_plural_forms(n, expected):
    with translation.override("uk"):
        assert ngettext("%(counter)s book found", "%(counter)s books found", n) % {"counter": n} == expected


def test_default_language_is_ukrainian(client):
    response = client.get(reverse("catalog:book_list"))
    assert response["Content-Language"] == "uk"
    assert 'lang="uk"' in response.content.decode()
    assert "Каталог книг" in response.content.decode()


def test_accept_language_header_selects_english(client):
    html = client.get(reverse("catalog:book_list"), headers={"accept-language": "en"}).content.decode()
    assert "Book catalog" in html and 'lang="en"' in html


def test_set_language_view_persists_choice_in_session_and_cookie(client):
    response = client.post(reverse("set_language"), {"language": "en", "next": "/"})
    assert response.status_code == 302
    assert response.cookies[settings.LANGUAGE_COOKIE_NAME].value == "en"
    assert "Book catalog" in client.get("/").content.decode()
    client.post(reverse("set_language"), {"language": "uk", "next": "/"})
    assert "Каталог книг" in client.get("/").content.decode()


def test_unsupported_language_falls_back_to_default(client):
    html = client.get("/", headers={"accept-language": "fr"}).content.decode()
    assert "Каталог книг" in html


def test_templates_render_plural_blocktranslate(client):
    BookFactory.create_batch(2)
    uk = client.get("/").content.decode()
    en = client.get("/", headers={"accept-language": "en"}).content.decode()
    assert "Знайдено 2 книги" in uk
    assert "2 books found" in en


def test_language_switcher_is_rendered(client):
    html = client.get("/").content.decode()
    assert 'name="language" value="en"' in html and 'name="language" value="uk"' in html


def test_form_errors_and_labels_follow_language(client):
    en = client.get(reverse("accounts:register"), headers={"accept-language": "en"}).content.decode()
    uk = client.get(reverse("accounts:register")).content.decode()
    assert "Email address" in en and "Електронна пошта" in uk


def test_cart_messages_are_translated(client, book):
    url = reverse("catalog:cart_add", args=[book.pk])
    en = client.post(url, {"quantity": 99}, follow=True, headers={"accept-language": "en"})
    assert "Not enough copies in stock." in en.content.decode()


def test_confirmation_email_is_translated(auth_client, book, mailoutbox, django_capture_on_commit_callbacks):
    auth_client.post(reverse("catalog:cart_add", args=[book.pk]), {"quantity": 1},
                     headers={"accept-language": "en"})
    with django_capture_on_commit_callbacks(execute=True):
        auth_client.post(reverse("catalog:checkout"), {"email": "x@example.com"},
                         headers={"accept-language": "en"})
    assert len(mailoutbox) == 1
    assert mailoutbox[0].subject == "Order created"
    assert "has been created" in mailoutbox[0].body
