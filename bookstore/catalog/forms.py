from django import forms
from django.db.models import Count, F
from django.utils.formats import number_format
from django.utils.translation import gettext_lazy as _

from .localized import local_order
from .models import Author, Book, Category, Publisher


class BookFilterForm(forms.Form):
    SORT_ORDERS = {
        "price": [F("final_price").asc()],
        "-price": [F("final_price").desc()],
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
        widget=forms.NumberInput(attrs={
            "class": "form-control", "placeholder": _("from"), "aria-label": _("Price from"),
        }),
    )
    price_max = forms.DecimalField(
        label=_("Price to"), required=False, min_value=0,
        widget=forms.NumberInput(attrs={
            "class": "form-control", "placeholder": _("to"), "aria-label": _("Price to"),
        }),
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
        widget=forms.CheckboxInput(attrs={"class": "form-check-input", "role": "switch"}),
    )

    on_sale = forms.BooleanField(
        label=_("On sale only"), required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input", "role": "switch"}),
    )

    ebook = forms.BooleanField(
        label=_("Available as an e-book"), required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input", "role": "switch"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("category", "author", "publisher"):
            field = self.fields[name]
            field.queryset = field.queryset.order_by(local_order("name"), "pk")

    def apply(self, books, skip=None):
        """Narrow and order a book queryset by the cleaned data; ``q`` is handled by ``search_books``.

        ``skip`` names a field to ignore: the number of books in the other categories does not depend on the chosen one.
        """
        data = self.cleaned_data
        for field, lookup in {
            "category": "category", "author": "authors", "publisher": "publisher", "language": "language",
            "price_min": "final_price__gte", "price_max": "final_price__lte",
        }.items():
            if field != skip and data[field] not in (None, ""):
                books = books.filter(**{lookup: data[field]})
        if data["in_stock"]:
            books = books.filter(stock__gt=0)
        if data["on_sale"]:
            books = books.filter(sale__gt=0)
        if data["ebook"]:
            books = books.with_ebook()
        return books.order_by(*self.SORT_ORDERS.get(data["sort"], []), local_order("title"), "pk")

    def facets(self, books):
        """Options of the category and language filters with the number of books each of them would show."""
        categories = [(category.slug, str(category)) for category in self.fields["category"].queryset]
        return {
            "category": self._options(books, "category", "category__slug", categories),
            "language": [
                option for option in self._options(books, "language", "language", Book.Language.choices)
                if option["count"] or option["checked"]
            ],
        }

    def _options(self, books, name, lookup, choices):
        if self.is_valid():
            books = self.apply(books, skip=name)
        found = Book.objects.filter(pk__in=books.order_by().values("pk")).order_by().values_list(lookup)
        counts = dict(found.annotate(Count("pk")))
        current = self.data.get(name, "")
        options = [{"value": "", "label": self.fields[name].empty_label if name == "category" else _("All languages"),
                    "count": sum(counts.values())}]
        options += [{"value": value, "label": label, "count": counts.get(value, 0)} for value, label in choices]
        for option in options:
            option["checked"] = option["value"] == current
        return options

    def active(self):
        """Filters in use: a label and the query string that remains when the filter is removed."""
        if not self.is_valid():
            return []
        data, result = self.cleaned_data, []
        labels = {
            "q": f"«{data['q']}»", "category": data["category"], "author": data["author"],
            "publisher": data["publisher"],
            "language": dict(Book.Language.choices).get(data["language"]),
            "price_min": _("from %(price)s UAH") % {"price": number_format(data["price_min"])},
            "price_max": _("to %(price)s UAH") % {"price": number_format(data["price_max"])},
            "in_stock": self.fields["in_stock"].label, "on_sale": self.fields["on_sale"].label,
            "ebook": self.fields["ebook"].label,
        }
        for name, label in labels.items():
            if data[name] not in (None, "", False):
                query = self.data.copy()
                for key in (name, "page"):
                    query.pop(key, None)
                result.append({"label": label, "query": query.urlencode()})
        return result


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
            "title", "title_en", "authors", "new_authors", "publisher", "category", "isbn", "year", "language",
            "pages", "cover", "price", "stock", "ebook_price", "ebook_file", "description", "description_en",
        )
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control"}),
            "title_en": forms.TextInput(attrs={"class": "form-control"}),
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
            "ebook_price": forms.NumberInput(attrs={"class": "form-control", "min": 0}),
            "ebook_file": forms.ClearableFileInput(attrs={"class": "form-control"}),
            "description": forms.Textarea(attrs={"class": "form-control", "rows": 5}),
            "description_en": forms.Textarea(attrs={"class": "form-control", "rows": 5}),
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
