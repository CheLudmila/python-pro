import re

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

EMAIL_TAKEN = _("An account with this email address already exists.")


def validate_phone(value):
    """Allow the usual separators; what matters is 10 to 15 digits, with or without a leading plus."""
    if not re.fullmatch(r"\+?[\d\s()-]+", value) or not 10 <= len(re.sub(r"\D", "", value)) <= 15:
        raise ValidationError(_("Enter a phone number, for example +380 44 123 45 67."))


def validate_birth_date(value):
    if value > timezone.localdate() or value.year < 1900:
        raise ValidationError(_("Enter your real date of birth."))


class User(AbstractUser):
    birth_date = models.DateField(_("Date of birth"), null=True, blank=True, validators=[validate_birth_date])

    class Meta(AbstractUser.Meta):
        constraints = [
            # Accounts without an email are allowed: they are created by the admin or the command line.
            models.UniqueConstraint(
                Lower("email"), condition=~models.Q(email=""), name="user_unique_email",
                violation_error_message=EMAIL_TAKEN,
            ),
        ]

    @classmethod
    def email_taken(cls, email, exclude_pk=None):
        return cls.objects.filter(email__iexact=email).exclude(pk=exclude_pk).exists()


class Address(models.Model):
    """Delivery address. A user who has addresses always has exactly one default address."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="addresses", on_delete=models.CASCADE)
    recipient = models.CharField(_("Recipient"), max_length=200)
    phone = models.CharField(_("Phone"), max_length=25, validators=[validate_phone])
    city = models.CharField(_("City"), max_length=100)
    street = models.CharField(_("Street, building, apartment"), max_length=255)
    postal_code = models.CharField(_("Postal code"), max_length=10, blank=True)
    is_default = models.BooleanField(_("Default address"), default=False)

    class Meta:
        ordering = ["-is_default", "-pk"]
        verbose_name = _("Address")
        verbose_name_plural = _("Addresses")
        constraints = [
            models.UniqueConstraint(
                fields=["user"], condition=models.Q(is_default=True), name="address_one_default_per_user",
            ),
        ]

    def __str__(self):
        return ", ".join(filter(None, [self.postal_code, self.city, self.street]))

    def _lock_user(self):
        # Serializes changes of one user's addresses, so parallel requests cannot leave two defaults.
        User.objects.select_for_update().get(pk=self.user_id)

    def save(self, *args, **kwargs):
        with transaction.atomic():
            self._lock_user()
            others = Address.objects.filter(user_id=self.user_id, is_default=True).exclude(pk=self.pk)
            if self.is_default:
                others.update(is_default=False)
            elif not others.exists():
                self.is_default = True
            super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            self._lock_user()
            result = super().delete(*args, **kwargs)
            latest = Address.objects.filter(user_id=self.user_id).first()  # the default one goes first
            if latest and not latest.is_default:
                latest.save()
            return result
