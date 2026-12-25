from django.db.models import Sum

from .cart import SessionCart
from .models import CartItem


def cart(request):
    """Number of copies in the cart for the menu; counted only when a template shows it."""
    def count():
        if request.user.is_authenticated:
            return CartItem.objects.filter(cart__user=request.user).aggregate(total=Sum("quantity"))["total"] or 0
        return sum(SessionCart(request.session).quantities().values())

    return {"cart_count": count}
