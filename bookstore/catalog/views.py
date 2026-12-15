from django.contrib.auth.mixins import PermissionRequiredMixin
from django.urls import reverse, reverse_lazy
from django.views.generic import CreateView, DeleteView, DetailView, ListView, UpdateView

from .forms import BookForm, BookFilterForm
from .models import Book
from .queries import search_books


class BookListView(ListView):
    """Public paginated catalog (12 per page) filtered by ``BookFilterForm`` (q, category, in_stock)."""

    model = Book
    context_object_name = "books"
    paginate_by = 12

    def get_queryset(self):
        """Apply the valid filter fields from the query string; invalid filters are ignored."""
        self.filters = BookFilterForm(self.request.GET)
        books = Book.objects.select_related("category")
        if self.filters.is_valid():
            data = self.filters.cleaned_data
            if data["q"]:
                books = search_books(data["q"])
            if data["category"]:
                books = books.filter(category=data["category"])
            if data["in_stock"]:
                books = books.filter(stock__gt=0)
        return books

    def get_context_data(self, **kwargs):
        """Add the bound filter form so the template can re-render the user's input."""
        return super().get_context_data(filter_form=self.filters, **kwargs)


class BookDetailView(DetailView):
    """Public detail page of one book (404 if missing)."""

    queryset = Book.objects.select_related("category")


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
