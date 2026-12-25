from django import forms
from django.contrib.auth.forms import (
    AuthenticationForm, PasswordChangeForm, PasswordResetForm, SetPasswordForm, UserCreationForm,
)
from django.utils.translation import gettext_lazy as _

from .models import EMAIL_TAKEN, Address, User


class StyledFormMixin:
    """Add Bootstrap classes to the widgets of any form."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            css = "form-select" if isinstance(field.widget, forms.Select) else "form-control"
            field.widget.attrs.setdefault("class", css)


class UniqueEmailMixin:
    def clean_email(self):
        email = self.cleaned_data["email"]
        if email and User.email_taken(email, exclude_pk=self.instance.pk):
            raise forms.ValidationError(EMAIL_TAKEN, code="unique")
        return email


class RegistrationForm(StyledFormMixin, UniqueEmailMixin, UserCreationForm):
    email = forms.EmailField(label=_("Email address"))

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")


class ProfileForm(StyledFormMixin, UniqueEmailMixin, forms.ModelForm):
    """The password is asked for only when the email changes: the email can restore access."""

    email = forms.EmailField(label=_("Email address"))
    current_password = forms.CharField(
        label=_("Current password"), required=False, strip=False,
        help_text=_("Needed only to change the email address."),
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )

    class Meta:
        model = User
        fields = ("first_name", "last_name", "birth_date", "email")
        widgets = {"birth_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["birth_date"]
        field.disabled = bool(self.instance.birth_date)  # otherwise the gift could be taken again and again
        field.help_text = (
            _("Only the shop can change it.") if field.disabled
            else _("For a birthday bonus. You can enter it only once.")
        )

    def clean(self):
        super().clean()
        if "email" in self.changed_data and "email" in self.cleaned_data:
            # ``instance`` keeps the stored password hash; the form never writes it.
            if not self.instance.check_password(self.cleaned_data.get("current_password") or ""):
                self.add_error("current_password", _("Enter your current password to change the email address."))


class AddressForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Address
        fields = ("recipient", "phone", "city", "street", "postal_code")


class StyledLoginForm(StyledFormMixin, AuthenticationForm):
    pass


class StyledPasswordChangeForm(StyledFormMixin, PasswordChangeForm):
    pass


class StyledPasswordResetForm(StyledFormMixin, PasswordResetForm):
    pass


class StyledSetPasswordForm(StyledFormMixin, SetPasswordForm):
    pass
