from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import PasswordChangeView, RedirectURLMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views import View
from django.views.decorators.debug import sensitive_post_parameters
from django.views.generic import CreateView, ListView, TemplateView, UpdateView

from catalog.bonuses import balance, first_order_percent
from catalog.ebooks import library
from catalog.loyalty import loyalty_of
from catalog.models import Bonus, Book, LoyaltyTier, Order

from .forms import AddressForm, ProfileForm, StyledPasswordChangeForm
from .models import Address, User


@method_decorator(sensitive_post_parameters("current_password"), name="dispatch")
class ProfileView(LoginRequiredMixin, SuccessMessageMixin, UpdateView):
    """Name and email of the current user."""

    form_class = ProfileForm
    template_name = "accounts/profile.html"
    success_url = reverse_lazy("accounts:profile")
    success_message = gettext_lazy("Your profile has been saved.")

    def get_object(self, queryset=None):
        # A separate instance: rejected values must not leak into ``request.user`` in the page header.
        return User.objects.get(pk=self.request.user.pk)


class ChangePasswordView(SuccessMessageMixin, PasswordChangeView):
    form_class = StyledPasswordChangeForm
    template_name = "accounts/password_change.html"
    success_url = reverse_lazy("accounts:profile")
    success_message = gettext_lazy("Your password has been changed.")


class OwnAddressesMixin(LoginRequiredMixin):
    """Someone else's address answers 404."""

    model = Address
    form_class = AddressForm
    template_name = "accounts/address_form.html"
    success_url = reverse_lazy("accounts:addresses")

    def get_queryset(self):
        return Address.objects.filter(user=self.request.user)


class AddressListView(OwnAddressesMixin, ListView):
    template_name = "accounts/addresses.html"
    context_object_name = "addresses"


class AddressCreateView(RedirectURLMixin, OwnAddressesMixin, CreateView):
    """``?next=`` returns the buyer to the checkout."""

    next_page = "accounts:addresses"

    def form_valid(self, form):
        form.instance.user = self.request.user
        return super().form_valid(form)


class AddressUpdateView(OwnAddressesMixin, UpdateView):
    pass


class AddressDeleteView(OwnAddressesMixin, View):
    http_method_names = ["post"]

    def post(self, request, pk):
        get_object_or_404(self.get_queryset(), pk=pk).delete()
        messages.info(request, _("The address has been deleted."))
        return redirect(self.success_url)


class AddressDefaultView(OwnAddressesMixin, View):
    http_method_names = ["post"]

    def post(self, request, pk):
        address = get_object_or_404(self.get_queryset(), pk=pk)
        address.is_default = True
        address.save()
        return redirect(self.success_url)


class MyOrdersView(LoginRequiredMixin, ListView):
    """Orders of the current user, newest first; ``?status=`` narrows the list."""

    template_name = "accounts/orders.html"
    context_object_name = "orders"
    paginate_by = 10

    def get_queryset(self):
        orders = Order.objects.filter(user=self.request.user).prefetch_related("items").order_by("-created_at", "pk")
        self.status = self.request.GET.get("status")
        if self.status not in Order.Status.values:
            self.status = ""
        return orders.filter(status=self.status) if self.status else orders

    def get_context_data(self, **kwargs):
        return super().get_context_data(statuses=Order.Status.choices, current_status=self.status, **kwargs)


class MyEbooksView(LoginRequiredMixin, ListView):
    """Every paid e-book of the current user with a download link."""

    template_name = "accounts/ebooks.html"
    context_object_name = "items"
    paginate_by = 20

    def get_queryset(self):
        return library(self.request.user)


class DiscountView(LoginRequiredMixin, TemplateView):
    """The loyalty discount and the bonuses of the current user."""

    template_name = "accounts/discount.html"

    def get_context_data(self, **kwargs):
        user = self.request.user
        return super().get_context_data(
            balance=balance(user),  # first: it may give a birthday bonus
            bonuses=Bonus.objects.with_left().filter(user=user).select_related("book"),
            first_order_percent=first_order_percent(user), rules=settings,
            loyalty=loyalty_of(user), tiers=LoyaltyTier.objects.all(), **kwargs,
        )


class WishlistView(LoginRequiredMixin, ListView):
    template_name = "accounts/wishlist.html"
    context_object_name = "books"
    paginate_by = 12

    def get_queryset(self):
        books = Book.objects.with_related().filter(wishlist_items__user=self.request.user)
        return books.order_by("-wishlist_items__created_at", "pk")
