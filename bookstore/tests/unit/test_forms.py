"""Labels and validation of forms that need no data from the database."""

import pytest
from django.http import QueryDict
from django.utils import translation

from accounts.forms import RegistrationForm
from catalog.checkout import CheckoutForm, QuantityForm
from catalog.forms import BookFilterForm


@pytest.mark.parametrize("lang, label", [("uk", "Електронна пошта"), ("en", "Email address")])
def test_registration_form_label_is_translated(lang, label):
    with translation.override(lang):
        assert str(RegistrationForm().fields["email"].label) == label


@pytest.mark.parametrize("lang, empty", [("uk", "Усі категорії"), ("en", "All categories")])
def test_book_filter_empty_label_is_translated(lang, empty):
    with translation.override(lang):
        assert BookFilterForm().fields["category"].empty_label == empty


@pytest.mark.parametrize("value, valid", [
    ("1", True), ("5", True), ("0", False), ("-2", False), ("x", False), ("", False),
])
def test_quantity_form(value, valid):
    assert QuantityForm({"quantity": value}).is_valid() is valid


@pytest.mark.parametrize("email, valid", [("a@b.com", True), ("bad", False), ("", False)])
def test_checkout_form(email, valid):
    assert CheckoutForm({"email": email}).is_valid() is valid


@pytest.mark.parametrize(("lang", "labels"), [
    ("uk", ["від 99,5 грн", "до 200 грн"]), ("en", ["from 99.5 UAH", "to 200 UAH"]),
])
def test_price_filters_are_shown_in_the_format_of_the_language(lang, labels):
    with translation.override(lang):
        form = BookFilterForm(QueryDict("price_min=99.5&price_max=200"))
        assert [str(row["label"]) for row in form.active()] == labels
