"""ISBN handling: every ISBN is stored as 13 digits, whatever way it was typed."""

import re

from django import forms
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _


def isbn13_check_digit(first12):
    total = sum(int(digit) * (3 if index % 2 else 1) for index, digit in enumerate(first12))
    return str(-total % 10)


def _is_isbn10(value):
    if not re.fullmatch(r"[0-9]{9}[0-9X]", value):
        return False
    return sum((10 - i) * (10 if char == "X" else int(char)) for i, char in enumerate(value)) % 11 == 0


def normalize_isbn(value):
    """Drop spaces and hyphens and convert a valid ISBN-10 to ISBN-13; leave anything else as is."""
    value = re.sub(r"[\s\-‐-―]", "", str(value)).upper()
    if _is_isbn10(value):
        first12 = "978" + value[:9]
        return first12 + isbn13_check_digit(first12)
    return value


def validate_isbn(value):
    if not re.fullmatch(r"97[89][0-9]{10}", value) or isbn13_check_digit(value[:12]) != value[12]:
        raise ValidationError(_("Enter a valid ISBN-10 or ISBN-13."), code="invalid_isbn")


class ISBNFormField(forms.CharField):
    def to_python(self, value):
        value = super().to_python(value)
        return normalize_isbn(value) if value else value


class ISBNField(models.CharField):
    default_validators = [validate_isbn]

    def to_python(self, value):
        value = super().to_python(value)
        return normalize_isbn(value) if value else value

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        return normalize_isbn(value) if value else value

    def formfield(self, **kwargs):
        field = super().formfield(**{"form_class": ISBNFormField, **kwargs})
        # Hyphens are typed too, so the browser must not cut the input at 13 characters.
        field.widget.attrs.pop("maxlength", None)
        return field
