"""Reviews, the wishlist and stock alerts on the website."""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.utils.formats import number_format
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from accounts.forms import StyledFormMixin

from .models import Bonus, Book, Review, StockAlert, WishlistItem
from .stock_alerts import AlertError, subscribe


class ReviewForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Review
        fields = ("rating", "text")
        widgets = {"text": forms.Textarea(attrs={"rows": 3})}


@login_required
@require_POST
def review_save(request, pk):
    """POST: add the user's review of a book they have received, or change the existing one."""
    book = get_object_or_404(Book, pk=pk)
    review = Review.objects.filter(book=book, user=request.user).first() or Review(book=book, user=request.user)
    if not review.pk and not Review.allowed(request.user, book):
        messages.error(request, _("You can review a book after you have received it."))
        return redirect("catalog:book_detail", pk=pk)
    form = ReviewForm(request.POST, instance=review)
    if form.is_valid():
        bonuses = Bonus.objects.filter(kind=Bonus.Kind.REVIEW, user=request.user, book=book)
        had_bonus = bonuses.exists()
        form.save()  # the first review of the book gives a bonus, see catalog.bonuses
        messages.info(request, _("Thank you for your review."))
        bonus = None if had_bonus else bonuses.first()
        if bonus:
            messages.success(request, _("You have received a bonus: %(sum)s UAH.") % {
                "sum": number_format(bonus.amount, 2),
            })
    else:
        messages.error(request, _("Choose a rating from 1 to 5; the text must not be longer than 2000 characters."))
    return redirect("catalog:book_detail", pk=pk)


@login_required
@require_POST
def review_delete(request, pk):
    get_object_or_404(Review, book_id=pk, user=request.user).delete()
    messages.info(request, _("Your review has been deleted."))
    return redirect("catalog:book_detail", pk=pk)


@login_required
@require_POST
def wishlist_toggle(request, pk):
    """POST ``add=1`` saves the book and ``add=0`` removes it, so a repeated click changes nothing."""
    book = get_object_or_404(Book, pk=pk)
    if request.POST.get("add") == "1":
        WishlistItem.objects.get_or_create(user=request.user, book=book)
        messages.success(request, _("The book is in your wishlist."))
    else:
        WishlistItem.objects.filter(user=request.user, book=book).delete()
        messages.success(request, _("The book has been removed from your wishlist."))
    return redirect("catalog:book_detail", pk=pk)


@login_required
@require_POST
def stock_alert_toggle(request, pk):
    """POST ``add=1`` subscribes to a sold-out book and ``add=0`` unsubscribes."""
    book = get_object_or_404(Book, pk=pk)
    if request.POST.get("add") == "1":
        try:
            subscribe(request.user, book)
            messages.info(
                request, _("We will write to %(email)s when the book is in stock.") % {"email": request.user.email},
            )
        except AlertError as error:
            messages.error(request, str(error))
    else:
        StockAlert.objects.filter(user=request.user, book=book).delete()
        messages.info(request, _("We will not write to you about this book."))
    return redirect("catalog:book_detail", pk=pk)
