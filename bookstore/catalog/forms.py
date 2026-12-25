from django import forms
from django.db.models import F
from django.utils.translation import gettext_lazy as _

from .models import Author, Book, Category, Publisher


class BookFilterForm(forms.Form):
    SORT_ORDERS = {
        "price": [F("price").asc()],
        "-price": [F("price").desc()],
        "-year": [F("year").desc(nulls_last=True)],
        "newest": [F("pk").desc()],
        "rating": [F("average_rating").desc(nulls_last=True), F("review_count").desc()],
    }

    q = forms.CharField(
        label=_("Title or author"), required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    category = forms.ModelChoiceField(
        label=_("Category"), queryset=Category.objects.all(), to_field_name="slug",
        required=False, empty_label=_("All categories"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    author = forms.ModelChoiceField(
        label=_("Author"), queryset=Author.objects.all(), required=False, empty_label=_("All authors"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    publisher = forms.ModelChoiceField(
        label=_("Publisher"), queryset=Publisher.objects.all(), required=False,
        empty_label=_("All publishers"), widget=forms.Select(attrs={"class": "form-select"}),
    )
    language = forms.ChoiceField(
        label=_("Language"), required=False, choices=[("", _("All languages")), *Book.Language.choices],
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    price_min = forms.DecimalField(
        label=_("Price from"), required=False, min_value=0,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )
    price_max = forms.DecimalField(
        label=_("Price to"), required=False, min_value=0,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )
    sort = forms.ChoiceField(
        label=_("Sort by"), required=False, widget=forms.Select(attrs={"class": "form-select"}),
        choices=[
            ("", _("Title")), ("price", _("Price: low to high")), ("-price", _("Price: high to low")),
            ("-year", _("Publication year")), ("newest", _("Recently added")),
            ("rating", _("Rating")),
        ],
    )
    in_stock = forms.BooleanField(
        label=_("In stock only"), required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def apply(self, books):
        """Narrow and order a book queryset by the cleaned data; ``q`` is handled by ``search_books``."""
        data = self.cleaned_data
        for field, lookup in {
            "category": "category", "author": "authors", "publisher": "publisher", "language": "language",
            "price_min": "price__gte", "price_max": "price__lte",
        }.items():
            if data[field] not in (None, ""):
                books = books.filter(**{lookup: data[field]})
        if data["in_stock"]:
            books = books.filter(stock__gt=0)
        if data["sort"]:
            books = books.order_by(*self.SORT_ORDERS[data["sort"]], "title", "pk")
        return books


class CurrentStockMixin:
    """Keep copies sold while the form was open: an untouched stock field does not overwrite the stock."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Sends the value the editor saw along with the form, so changed_data compares with it.
        if "stock" in self.fields:  # absent for admin users who may only view books
            self.fields["stock"].show_hidden_initial = True

    def clean(self):
        data = super().clean()
        if self.instance.pk and "stock" in self.cleaned_data and "stock" not in self.changed_data:
            self.cleaned_data["stock"] = self.instance.stock
            self.instance.keep_stock = True
        return data


class BookAdminForm(CurrentStockMixin, forms.ModelForm):
    pass


class BookForm(CurrentStockMixin, forms.ModelForm):
    new_authors = forms.CharField(
        label=_("New authors"), required=False,
        help_text=_("Names separated by commas, if they are not in the list."),
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )

    class Meta:
        model = Book
        fields = (
            "title", "authors", "new_authors", "publisher", "category", "isbn", "year", "language", "pages",
            "cover", "price", "stock", "description",
        )
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control"}),
            "authors": forms.SelectMultiple(attrs={"class": "form-select", "size": 6}),
            "publisher": forms.Select(attrs={"class": "form-select"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "isbn": forms.TextInput(attrs={"class": "form-control"}),
            "year": forms.NumberInput(attrs={"class": "form-control"}),
            "language": forms.Select(attrs={"class": "form-select"}),
            "pages": forms.NumberInput(attrs={"class": "form-control"}),
            "cover": forms.ClearableFileInput(attrs={"class": "form-control"}),
            "price": forms.NumberInput(attrs={"class": "form-control", "min": 0}),
            "stock": forms.NumberInput(attrs={"class": "form-control", "min": 0}),
            "description": forms.Textarea(attrs={"class": "form-control", "rows": 5}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["authors"].required = False  # a new author may be typed instead, see clean()

    def clean_new_authors(self):
        names = [" ".join(name.split()) for name in self.cleaned_data["new_authors"].split(",")]
        max_length = Author._meta.get_field("name").max_length
        if any(len(name) > max_length for name in names):
            raise forms.ValidationError(
                _("An author's name must not be longer than %(max)s characters."), params={"max": max_length},
            )
        return [name for name in names if name]

    def clean(self):
        super().clean()
        data = self.cleaned_data
        if not data.get("authors") and not data.get("new_authors") and "new_authors" not in self.errors:
            self.add_error("authors", _("Choose an author or enter a new one."))
        return data

    def _save_m2m(self):
        super()._save_m2m()
        for name in self.cleaned_data["new_authors"]:
            author = Author.objects.filter(name__iexact=name).first() or Author.objects.create(name=name)
            self.instance.authors.add(author)
