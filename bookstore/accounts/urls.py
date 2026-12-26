from django.contrib.auth.views import (
    LoginView, LogoutView, PasswordResetCompleteView, PasswordResetConfirmView, PasswordResetDoneView,
    PasswordResetView,
)
from django.urls import path, reverse_lazy
from django.views.decorators.debug import sensitive_post_parameters
from django.views.generic import CreateView

from auctions.views import MyAuctionsView

from . import views
from .forms import RegistrationForm, StyledLoginForm, StyledPasswordResetForm, StyledSetPasswordForm

app_name = "accounts"

urlpatterns = [
    path("login/", LoginView.as_view(
        template_name="accounts/login.html", authentication_form=StyledLoginForm,
    ), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("register/", sensitive_post_parameters("password1", "password2")(CreateView.as_view(
        form_class=RegistrationForm,
        template_name="accounts/register.html",
        success_url=reverse_lazy("accounts:login"),
    )), name="register"),
    path("profile/", views.ProfileView.as_view(), name="profile"),
    path("password/", views.ChangePasswordView.as_view(), name="password_change"),
    path("orders/", views.MyOrdersView.as_view(), name="orders"),
    path("auctions/", MyAuctionsView.as_view(template_name="accounts/auctions.html"), name="auctions"),
    path("ebooks/", views.MyEbooksView.as_view(), name="ebooks"),
    path("discount/", views.DiscountView.as_view(), name="discount"),
    path("wishlist/", views.WishlistView.as_view(), name="wishlist"),
    path("addresses/", views.AddressListView.as_view(), name="addresses"),
    path("addresses/add/", views.AddressCreateView.as_view(), name="address_create"),
    path("addresses/<int:pk>/edit/", views.AddressUpdateView.as_view(), name="address_update"),
    path("addresses/<int:pk>/delete/", views.AddressDeleteView.as_view(), name="address_delete"),
    path("addresses/<int:pk>/default/", views.AddressDefaultView.as_view(), name="address_default"),
    path("password-reset/", PasswordResetView.as_view(
        form_class=StyledPasswordResetForm,
        template_name="accounts/password_reset.html",
        email_template_name="accounts/password_reset_email.txt",
        subject_template_name="accounts/password_reset_subject.txt",
        success_url=reverse_lazy("accounts:password_reset_done"),
    ), name="password_reset"),
    path("password-reset/sent/", PasswordResetDoneView.as_view(
        template_name="accounts/password_reset_done.html",
    ), name="password_reset_done"),
    path("password-reset/<uidb64>/<token>/", PasswordResetConfirmView.as_view(
        form_class=StyledSetPasswordForm,
        template_name="accounts/password_reset_confirm.html",
        success_url=reverse_lazy("accounts:password_reset_complete"),
    ), name="password_reset_confirm"),
    path("password-reset/complete/", PasswordResetCompleteView.as_view(
        template_name="accounts/password_reset_complete.html",
    ), name="password_reset_complete"),
]
