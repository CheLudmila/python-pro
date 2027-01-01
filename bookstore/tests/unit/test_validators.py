"""What is accepted as an ISBN, a cover and a picture."""

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile

from catalog.fields import normalize_isbn, validate_isbn
from catalog.models import MAX_COVER_SIZE, MAX_IMAGE_SIZE, validate_cover_size, validate_image_size


@pytest.mark.parametrize("value", ["9780306406158", "0306406153", "123", "abc", "1234567890128"])
def test_invalid_isbn_is_rejected(value):
    with pytest.raises(ValidationError):
        validate_isbn(normalize_isbn(value))


def test_cover_size_limit():
    validate_cover_size(SimpleUploadedFile("a.png", b"x" * MAX_COVER_SIZE))
    with pytest.raises(ValidationError):
        validate_cover_size(SimpleUploadedFile("a.png", b"x" * (MAX_COVER_SIZE + 1)))


def test_large_picture_is_rejected():
    validate_image_size(SimpleUploadedFile("a.png", b"x"))
    with pytest.raises(ValidationError):
        validate_image_size(SimpleUploadedFile("a.png", b"x" * (MAX_IMAGE_SIZE + 1)))
