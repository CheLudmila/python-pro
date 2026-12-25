from django.db.models import Sum

from .cart import SessionCart
from .localized import local_order
from .models import CartItem, Category, Offer, Promotion
from .news import open_news


def menu(request):
    """Cart size, categories and news for every page; the database is asked only when a template shows them."""
    def count():
        if request.user.is_authenticated:
            return CartItem.objects.filter(cart__user=request.user).aggregate(total=Sum("quantity"))["total"] or 0
        return sum(SessionCart(request.session).quantities().values())

    def categories():
        return list(Category.objects.filter(books__isnull=False).distinct().order_by(local_order("name"), "pk"))

    return {
        "cart_count": count, "menu_categories": categories, "menu_sale": Promotion.objects.running().exists,
        "menu_offers": Offer.objects.running().exists,
        "menu_news": lambda: list(open_news(request)),
    }
