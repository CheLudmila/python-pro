from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.paginator import Paginator
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils.translation import gettext as _
from django.views.generic import CreateView, DeleteView, DetailView, ListView, UpdateView

from .community import ReviewForm
from .ebooks import ordered_ebooks
from .forms import BookForm, BookFilterForm
from .localized import local_order
from .models import Author, Book, Publisher, Review, StockAlert, WishlistItem
from .queries import authors_with_book_count, publishers_with_book_count, search_books
from .recommendations import recommendations


class BookListView(ListView):
    """Public paginated catalog (12 per page) filtered and sorted by ``BookFilterForm``."""

    model = Book
    context_object_name = "books"
    paginate_by = 12

    def get_queryset(self):
        """Apply the valid filter fields from the query string; invalid filters are ignored."""
        self.filters = BookFilterForm(self.request.GET)
        self.found = Book.objects.with_related()
        if not self.filters.is_valid():
            return self.found
        if term := self.filters.cleaned_data["q"]:
            self.found = search_books(term)
        return self.filters.apply(self.found)

    def get_context_data(self, **kwargs):
        """Add the bound filter form, the options with book counts and the filters in use."""
        return super().get_context_data(
            filter_form=self.filters, facets=self.filters.facets(self.found), active_filters=self.filters.active(),
            **kwargs,
        )


class BookDetailView(DetailView):
    """Public detail page of one book (404 if missing)."""

    queryset = Book.objects.with_related()

    def get_context_data(self, **kwargs):
        """Add other books to offer, a page of reviews and, for a customer who may review the book, the form."""
        reviews = Review.objects.filter(book=self.object, is_visible=True).select_related("user")
        page = Paginator(reviews, 10).get_page(self.request.GET.get("page"))
        lot = self.object.lots.running().order_by("ends_at").first()
        context = {"lot": lot, "page_obj": page, "paginator": page.paginator, "is_paginated": page.has_other_pages()}
        context |= recommendations(self.object)
        user = self.request.user
        if user.is_authenticated:
            own = Review.objects.filter(book=self.object, user=user).first()
            context["own_review"] = own
            context["in_wishlist"] = WishlistItem.objects.filter(book=self.object, user=user).exists()
            context["has_stock_alert"] = StockAlert.objects.filter(book=self.object, user=user).exists()
            context["ebook_ordered"] = self.object.has_ebook and self.object.pk in ordered_ebooks(user)
            if own or Review.allowed(user, self.object):
                context["review_form"] = ReviewForm(instance=own)
        return super().get_context_data(**context, **kwargs)


class AuthorListView(ListView):
    """Public paginated list of authors with the number of their books."""

    template_name = "catalog/author_list.html"
    context_object_name = "authors"
    paginate_by = 24

    def get_queryset(self):
        return authors_with_book_count().order_by(local_order("name"), "pk")


class PublisherListView(ListView):
    """Public paginated list of publishers with the number of their books."""

    template_name = "catalog/publisher_list.html"
    context_object_name = "publishers"
    paginate_by = 24

    def get_queryset(self):
        return publishers_with_book_count().order_by(local_order("name"), "pk")


class OwnedBooksView(ListView):
    """Shared base: one object (404 if missing) and a paginated list of its books."""

    context_object_name = "books"
    paginate_by = 12
    owner_model = None

    def get_queryset(self):
        self.owner = get_object_or_404(self.owner_model, pk=self.kwargs["pk"])
        return self.owner.books.with_related().order_by(local_order("title"), "pk")

    def get_context_data(self, **kwargs):
        return super().get_context_data(owner=self.owner, **kwargs)


class AuthorDetailView(OwnedBooksView):
    """Public author page: biography and books."""

    owner_model = Author
    template_name = "catalog/author_detail.html"


class PublisherDetailView(OwnedBooksView):
    """Public publisher page: description, website and books."""

    owner_model = Publisher
    template_name = "catalog/publisher_detail.html"


class BookWriteMixin(PermissionRequiredMixin):
    """Shared base for book write views: login + model permission required (403 if logged in without it)."""

    model = Book


class BookCreateView(BookWriteMixin, CreateView):
    """Create a book; needs ``catalog.add_book``. Redirects to the new book's page."""

    permission_required = "catalog.add_book"
    form_class = BookForm

    def get_success_url(self):
        """Go to the detail page of the saved book."""
        return reverse("catalog:book_detail", args=[self.object.pk])


class BookUpdateView(BookWriteMixin, UpdateView):
    """Edit a book; needs ``catalog.change_book``. Redirects to the book's page."""

    permission_required = "catalog.change_book"
    form_class = BookForm

    def get_success_url(self):
        return reverse("catalog:book_detail", args=[self.object.pk])


class BookDeleteView(BookWriteMixin, DeleteView):
    """Confirm and delete a book; needs ``catalog.delete_book``. Redirects to the catalog."""

    permission_required = "catalog.delete_book"
    success_url = reverse_lazy("catalog:book_list")

    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except ProtectedError:
            messages.error(self.request, _("A book that has been put up for auction cannot be deleted."))
            return redirect("catalog:book_detail", self.object.pk)
