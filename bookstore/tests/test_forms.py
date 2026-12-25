import pytest
from django.utils import translation

from accounts.forms import RegistrationForm
from catalog.checkout import CheckoutForm, QuantityForm
from catalog.forms import BookFilterForm, BookForm

from .factories import CategoryFactory, UserFactory

pytestmark = pytest.mark.django_db


def registration_data(**extra):
    data = {"username": "newbie", "email": "newbie@example.com",
            "password1": "Tr0ub4dor&3-long", "password2": "Tr0ub4dor&3-long"}
    data.update(extra)
    return data


def test_registration_form_valid_creates_unprivileged_user():
    form = RegistrationForm(registration_data())
    assert form.is_valid(), form.errors
    user = form.save()
    assert user.email == "newbie@example.com"
    assert not user.is_staff


def test_registration_form_requires_email():
    form = RegistrationForm(registration_data(email=""))
    assert not form.is_valid()
    assert "email" in form.errors


def test_registration_form_password_mismatch():
    form = RegistrationForm(registration_data(password2="different-Pass-123"))
    assert not form.is_valid()
    assert "password2" in form.errors


def test_registration_form_duplicate_username():
    UserFactory(username="newbie")
    assert not RegistrationForm(registration_data()).is_valid()


@pytest.mark.parametrize("lang, label", [("uk", "Електронна пошта"), ("en", "Email address")])
def test_registration_form_label_is_translated(lang, label):
    with translation.override(lang):
        assert str(RegistrationForm().fields["email"].label) == label


def test_book_form_valid_and_saves():
    category = CategoryFactory()
    form = BookForm({"title": "T", "new_authors": "A", "category": category.pk,
                     "price": "10.00", "stock": 3, "description": ""})
    assert form.is_valid(), form.errors
    assert form.save().category == category


@pytest.mark.parametrize("field, value", [("price", "-1"), ("stock", "-5"), ("title", "")])
def test_book_form_rejects_invalid_values(field, value):
    category = CategoryFactory()
    data = {"title": "T", "new_authors": "A", "category": category.pk, "price": "10", "stock": 1}
    data[field] = value
    form = BookForm(data)
    assert not form.is_valid()
    assert field in form.errors


def test_book_filter_form_is_optional_and_resolves_category_by_slug():
    category = CategoryFactory(slug="sci-fi")
    assert BookFilterForm({}).is_valid()
    form = BookFilterForm({"q": "dune", "category": "sci-fi", "in_stock": "on"})
    assert form.is_valid()
    assert form.cleaned_data["category"] == category
    assert form.cleaned_data["in_stock"] is True


def test_book_filter_form_unknown_category_is_invalid():
    assert not BookFilterForm({"category": "missing"}).is_valid()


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
