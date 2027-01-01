"""Translation files, plural forms and names of models."""

from pathlib import Path

import polib
import pytest
from django.conf import settings
from django.utils import translation
from django.utils.translation import gettext, ngettext

from catalog.checkout import CheckoutForm
from catalog.models import Book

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


@pytest.mark.parametrize("lang, expected", [("uk", "- Оберіть варіант -"), ("en", "- Select an option -")])
def test_empty_choice_of_a_list_is_translated(lang, expected):
    with translation.override(lang):
        assert CheckoutForm.base_fields["delivery_method"].empty_label == expected


@pytest.mark.parametrize("n, expected", [
    (1, "Знайдено 1 книгу"), (2, "Знайдено 2 книги"), (5, "Знайдено 5 книг"),
    (11, "Знайдено 11 книг"), (21, "Знайдено 21 книгу"),
])
def test_ukrainian_plural_forms(n, expected):
    with translation.override("uk"):
        assert ngettext("%(counter)s book found", "%(counter)s books found", n) % {"counter": n} == expected


@pytest.mark.parametrize("lang, expected", [("uk", "Книга"), ("en", "Book")])
def test_model_verbose_names_are_translated(lang, expected):
    with translation.override(lang):
        assert str(Book._meta.verbose_name) == expected


@pytest.mark.parametrize("lang, expected", [("uk", "Ціна, грн"), ("en", "Price, UAH")])
def test_model_field_labels_are_translated(lang, expected):
    with translation.override(lang):
        assert str(Book._meta.get_field("price").verbose_name) == expected
