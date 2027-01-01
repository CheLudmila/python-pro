from datetime import date

from django.db import transaction
from django.db.models import Prefetch, ProtectedError, Q
from django.utils.translation import gettext as _
from drf_spectacular.helpers import forced_singular_serializer
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, mixins, status, views, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated, IsAuthenticatedOrReadOnly
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.views import TokenObtainPairView

from accounts.models import Address, User
from auctions.models import Participant
from catalog.cart import UserCart
from catalog.checkout import place_order, quote_cart
from catalog.demo_payment import DemoCardForm, PaymentDeclined, pay_with_demo_card
from catalog.ebooks import ebook_response
from catalog.loyalty import loyalty_of
from catalog.models import (
    Bonus, Book, Cart, CartItem, DeliveryMethod, News, Offer, Order, PromoCode, Promotion, Refund, ReturnRequest,
    Review, StockAlert, WishlistItem,
)
from catalog.bonuses import balance, first_order_percent
from catalog.news import close, with_closed
from catalog.orders import OrderError, cancel_order, change_status, return_stock
from catalog.pricing import CheckoutError
from catalog.queries import authors_with_book_count, category_statistics, publishers_with_book_count
from catalog.recommendations import recommendations
from catalog.refunds import RefundError, mark_refunded, retry_refund
from catalog.reports import PeriodForm, sales_report
from catalog.returns import change_return, create_return

from .exceptions import Conflict, PaymentRequired
from .filters import BookFilter, NewsFilter, OfferFilter, OrderFilter, RefundFilter, ReturnFilter
from .permissions import IsOwnerOrReadOnly, ModelPermissions, PublicReadModelWrite, needs
from .serializers import (
    AddressSerializer, AuthorSerializer, BookSerializer, CartItemSerializer, CartItemUpdateSerializer,
    CartSerializer, CategorySerializer, CheckoutChoicesSerializer, DeliveryMethodSerializer,
    BonusesSerializer, LoyaltySerializer, NewsSerializer, OfferSerializer,
    DemoPaymentSerializer, OrderCreateSerializer, OrderSerializer, ProfileSerializer, PromoCodeSerializer,
    PromotionSerializer, PublisherSerializer, QuoteSerializer, RecommendationsSerializer, RefundSerializer,
    ReturnAnswerSerializer, ReturnCreateSerializer,
    ReturnSerializer,
    ReviewSerializer, SalesReportSerializer, ShipSerializer, StockAlertSerializer, WishlistItemSerializer,
)

# Books nested into other objects, with their authors and sale prices.
BOOKS = Prefetch("book", Book.objects.with_sale().prefetch_related("authors"))


class LoginView(TokenObtainPairView):
    """Exchange a username and password for an access and a refresh token."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"


class ProfileView(generics.RetrieveUpdateAPIView):
    """The current user's profile. Changing the email needs ``current_password``."""

    serializer_class = ProfileSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "patch", "head", "options"]

    def get_object(self):
        return User.objects.get(pk=self.request.user.pk)


class AddressViewSet(viewsets.ModelViewSet):
    """Delivery addresses of the current user. The first one becomes the default."""

    queryset = Address.objects.all()
    serializer_class = AddressSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = []
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return super().get_queryset().filter(user_id=self.request.user.pk)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class CategoryViewSet(viewsets.ModelViewSet):
    """Book categories. A category that still contains books cannot be deleted (409)."""

    permission_classes = [PublicReadModelWrite]
    # Aggregation drops the default ordering of the model, and pagination needs one.
    queryset = category_statistics().order_by("name", "pk")
    serializer_class = CategorySerializer
    filterset_fields = ("slug",)
    search_fields = ("name", "name_en", "slug")
    ordering_fields = ("name", "book_count")

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError as error:
            raise Conflict(_("A category that contains books cannot be deleted.")) from error


class AuthorViewSet(viewsets.ModelViewSet):
    """Authors. An author who still has books cannot be deleted (409)."""

    permission_classes = [PublicReadModelWrite]
    queryset = authors_with_book_count()
    serializer_class = AuthorSerializer
    search_fields = ("name", "name_en")
    ordering_fields = ("name", "book_count")

    def perform_destroy(self, instance):
        # The database would allow it and leave the books without this author.
        if instance.books.exists():
            raise Conflict(_("An author who has books cannot be deleted."))
        instance.delete()


class PublisherViewSet(viewsets.ModelViewSet):
    """Publishers. A publisher that still has books cannot be deleted (409)."""

    permission_classes = [PublicReadModelWrite]
    queryset = publishers_with_book_count()
    serializer_class = PublisherSerializer
    search_fields = ("name", "name_en")
    ordering_fields = ("name", "book_count")

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError as error:
            raise Conflict(_("A publisher that has books cannot be deleted.")) from error


class BookViewSet(viewsets.ModelViewSet):
    """Book catalog with filters, search by title, author or ISBN, and ordering.

    Send ``multipart/form-data`` to upload a cover or an e-book. The file of an e-book is never returned here.
    """

    permission_classes = [PublicReadModelWrite]
    queryset = Book.objects.with_related()
    serializer_class = BookSerializer
    filterset_class = BookFilter
    search_fields = ("title", "title_en", "authors__name", "authors__name_en", "isbn")
    ordering_fields = ("title", "price", "final_price", "stock", "year", "average_rating")

    def perform_update(self, serializer):
        serializer.instance.keep_stock = "stock" not in serializer.validated_data
        serializer.save()

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError as error:
            raise Conflict(_("A book that has been put up for auction cannot be deleted.")) from error

    @extend_schema(responses=RecommendationsSerializer)
    @action(detail=True, filter_backends=[], pagination_class=None)
    def recommendations(self, request, pk=None):
        """Books bought together with this one and similar books, up to three of each. Only books on sale."""
        data = recommendations(self.get_object())
        return Response(RecommendationsSerializer(data, context=self.get_serializer_context()).data)


class ReviewViewSet(viewsets.ModelViewSet):
    """Reviews. Everyone reads the visible ones; a customer who received the book writes one review.

    Hidden reviews are seen by employees and their authors.
    """

    queryset = Review.objects.select_related("user")
    serializer_class = ReviewSerializer
    permission_classes = [IsAuthenticatedOrReadOnly, IsOwnerOrReadOnly]
    filterset_fields = ("book", "rating")
    ordering_fields = ("created_at", "rating")
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        queryset, user = super().get_queryset(), self.request.user
        if user.has_perm("catalog.view_review"):
            return queryset
        return queryset.filter(Q(is_visible=True) | Q(user_id=user.pk))

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)

    def _set_visible(self, visible):
        review = self.get_object()
        review.is_visible = visible
        review.save(update_fields=["is_visible"])
        return Response(self.get_serializer(review).data)

    @extend_schema(request=None, responses=ReviewSerializer)
    @action(detail=True, methods=["post"], permission_classes=[needs("catalog.change_review")])
    def hide(self, request, pk=None):
        """Hide a review and stop counting it in the rating (needs a permission)."""
        return self._set_visible(False)

    @extend_schema(request=None, responses=ReviewSerializer)
    @action(detail=True, methods=["post"], permission_classes=[needs("catalog.change_review")])
    def show(self, request, pk=None):
        """Show a hidden review again (needs a permission)."""
        return self._set_visible(True)


class WishlistViewSet(
    mixins.ListModelMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet,
):
    """The current user's wishlist. Adding a book twice returns the same item."""

    queryset = WishlistItem.objects.prefetch_related(BOOKS)
    serializer_class = WishlistItemSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = []

    def get_queryset(self):
        return super().get_queryset().filter(user_id=self.request.user.pk)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class StockAlertViewSet(
    mixins.ListModelMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet,
):
    """Sold-out books the current user waits for. The subscription ends when the e-mail is sent."""

    queryset = StockAlert.objects.prefetch_related(BOOKS)
    serializer_class = StockAlertSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = []

    def get_queryset(self):
        return super().get_queryset().filter(user_id=self.request.user.pk)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


def _checkout(function, *args, **kwargs):
    """Run a checkout function and turn its refusal into a 400 with the name of the field."""
    try:
        return function(*args, **kwargs)
    except CheckoutError as error:
        raise ValidationError({error.field: [str(error)]}) from error
    except OrderError as error:
        raise ValidationError(str(error)) from error


class DeliveryMethodViewSet(viewsets.ModelViewSet):
    """Delivery methods. Customers see only active ones; one used by orders cannot be deleted (409)."""

    permission_classes = [PublicReadModelWrite]
    queryset = DeliveryMethod.objects.all()
    serializer_class = DeliveryMethodSerializer
    filter_backends = []

    def get_queryset(self):
        queryset = super().get_queryset()
        return (
            queryset if self.request.user.has_perm("catalog.view_deliverymethod")
            else queryset.filter(is_active=True)
        )

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError as error:
            raise Conflict(_("It is used by orders. Make it inactive instead.")) from error


class PromoCodeViewSet(viewsets.ModelViewSet):
    """Promo codes (needs a permission). A used one cannot be deleted (409)."""

    queryset = PromoCode.objects.all()
    serializer_class = PromoCodeSerializer
    permission_classes = [ModelPermissions]
    filterset_fields = ("is_active", "kind")
    search_fields = ("code",)
    perform_destroy = DeliveryMethodViewSet.perform_destroy


class PromotionViewSet(viewsets.ModelViewSet):
    """Sales of books and categories (needs a permission). Customers see their result in the prices of the books."""

    queryset = Promotion.objects.prefetch_related("books", "categories")
    serializer_class = PromotionSerializer
    permission_classes = [ModelPermissions]
    filterset_fields = ("is_active",)
    search_fields = ("name", "name_en")


class NewsViewSet(viewsets.ModelViewSet):
    """Shop news. Visitors see the published ones; writing and reading the others needs a permission."""

    queryset = News.objects.all()
    serializer_class = NewsSerializer
    permission_classes = [PublicReadModelWrite]
    filterset_class = NewsFilter
    search_fields = ("title", "title_en", "text", "text_en")
    ordering_fields = ("starts_at",)

    def get_queryset(self):
        user = self.request.user
        return with_closed(News.objects.all() if user.has_perm("catalog.view_news") else News.objects.published(), user)

    @extend_schema(request=None, responses={204: None})
    @action(detail=True, methods=["post"], url_path="close", permission_classes=[IsAuthenticated])
    def close_news(self, request, pk=None):
        """Do not show this news to the current user any more; it may be repeated."""
        close(request.user, self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)


class OfferViewSet(viewsets.ModelViewSet):
    """Marketing pages. Visitors see the published ones; their books are at ``/api/v1/books/?offer=<id>``."""

    queryset = Offer.objects.select_related("promotion")
    serializer_class = OfferSerializer
    permission_classes = [PublicReadModelWrite]
    filterset_class = OfferFilter
    search_fields = ("title", "title_en", "text", "text_en")
    ordering_fields = ("starts_at",)

    def get_queryset(self):
        if self.request.user.has_perm("catalog.view_offer"):
            return super().get_queryset()
        return Offer.objects.published()


class LoyaltyView(views.APIView):
    """The current user's loyalty discount and what is left to the next one."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses=LoyaltySerializer)
    def get(self, request):
        return Response(LoyaltySerializer(loyalty_of(request.user)).data)


class BonusView(views.APIView):
    """The current user's bonuses and first-order discount."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses=BonusesSerializer)
    def get(self, request):
        user = request.user
        return Response(BonusesSerializer({
            "balance": balance(user), "first_order_percent": first_order_percent(user),
            "bonuses": Bonus.objects.with_left().filter(user=user),
        }).data)


class CartViewSet(viewsets.GenericViewSet):
    """The current user's cart."""

    serializer_class = CartSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None
    filter_backends = []

    @extend_schema(responses=forced_singular_serializer(CartSerializer))
    def list(self, request):
        """Return the cart with its items and total."""
        cart, _created = Cart.objects.prefetch_related(
            Prefetch("items", CartItem.objects.prefetch_related(BOOKS)),
        ).get_or_create(user=request.user)
        return Response(self.get_serializer(cart).data)

    @extend_schema(request=CheckoutChoicesSerializer, responses=QuoteSerializer)
    @action(detail=False, methods=["post"], serializer_class=CheckoutChoicesSerializer)
    def quote(self, request):
        """Calculate the cost of the cart with delivery and a promo code without creating an order."""
        choices = self.get_serializer(data=request.data)
        choices.is_valid(raise_exception=True)
        return Response(QuoteSerializer(_checkout(quote_cart, request.user, **choices.validated_data)).data)

    @extend_schema(request=None, responses={204: None})
    @action(detail=False, methods=["delete"])
    def clear(self, request):
        """Remove every item from the cart."""
        UserCart(request.user).clear()
        return Response(status=status.HTTP_204_NO_CONTENT)


class CartItemViewSet(viewsets.ModelViewSet):
    """Items of the current user's cart. PATCH changes the quantity only."""

    queryset = CartItem.objects.prefetch_related(BOOKS)
    permission_classes = [IsAuthenticated]
    filter_backends = []
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return super().get_queryset().filter(cart__user_id=self.request.user.pk)

    def get_serializer_class(self):
        return CartItemUpdateSerializer if self.action == "partial_update" else CartItemSerializer

    def perform_create(self, serializer):
        with transaction.atomic():
            # The row lock keeps parallel requests from adding the same book twice.
            cart, _created = Cart.objects.select_for_update().get_or_create(user=self.request.user)
            serializer.save(cart=cart)
            cart.touch()

    def perform_update(self, serializer):
        serializer.save()
        serializer.instance.cart.touch()

    def perform_destroy(self, instance):
        instance.delete()
        instance.cart.touch()


class OrderViewSet(viewsets.ModelViewSet):
    """Orders of the current user; employees may read everyone's orders.

    POST turns the cart into an order. Prices and titles are copied, so later catalog changes
    do not affect it. The books are written off the stock and return when the order is cancelled.
    """

    queryset = (
        Order.objects.select_related("user", "delivery_method", "promo_code").prefetch_related(
            "items", "history", "refunds",
        )
    )
    serializer_class = OrderSerializer
    permission_classes = [IsAuthenticated, IsOwnerOrReadOnly]
    filterset_class = OrderFilter
    search_fields = ("email", "items__title")
    ordering_fields = ("created_at", "paid_at")
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        return queryset if user.has_perm("catalog.view_order") else queryset.filter(user_id=user.pk)

    @extend_schema(request=OrderCreateSerializer, responses={201: OrderSerializer})
    def create(self, request):
        data = OrderCreateSerializer(data=request.data, context=self.get_serializer_context())
        data.is_valid(raise_exception=True)
        choices = dict(data.validated_data)
        email = choices.pop("email", "") or request.user.email
        if not email:
            raise ValidationError({"email": [_("Enter an email address for the confirmation.")]})
        order = _checkout(place_order, request.user, email, **choices)
        order = self.get_queryset().get(pk=order.pk)
        return Response(self.get_serializer(order).data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        if serializer.instance.status != Order.Status.NEW:
            raise Conflict(_("Only an order that awaits payment can be changed."))
        serializer.save()

    def perform_destroy(self, instance):
        # A buyer may still be paying in an open Stripe session, so the order has to stay.
        with transaction.atomic():
            order = Order.objects.select_for_update().filter(
                pk=instance.pk, paid_at__isnull=True, stripe_session_id__isnull=True,
            ).first()
            if order is None:
                raise Conflict(_("An order with a started payment cannot be deleted."))
            if Participant.objects.filter(order=order).exists():
                raise Conflict(_("An order of an auction cannot be deleted. Cancel it instead."))
            return_stock(order)
            order.delete()

    def _change(self, change):
        order = self.get_object()
        try:
            change(order)
        except OrderError as error:
            raise Conflict(str(error)) from error
        return Response(self.get_serializer(self.get_queryset().get(pk=order.pk)).data)

    @extend_schema(request=None, responses=OrderSerializer)
    @action(detail=True, methods=["post"], permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        """Cancel an unpaid order. Employees can also cancel a paid one; the money goes back automatically."""
        may_cancel_any = request.user.has_perm("catalog.cancel_order")

        def cancel(order):
            if order.user_id != request.user.pk and not may_cancel_any:
                raise PermissionDenied
            cancel_order(order, request.user, allow_paid=may_cancel_any)

        return self._change(cancel)

    @extend_schema(request=DemoPaymentSerializer, responses=OrderSerializer)
    @action(detail=True, methods=["post"], url_path="demo-payment", permission_classes=[IsAuthenticated])
    def demo_payment(self, request, pk=None):
        """Pay for your own order with a demo card: 402 if it is declined, 409 if the order cannot be paid."""
        data = DemoPaymentSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        form = DemoCardForm(data.validated_data)
        if not form.is_valid():
            raise ValidationError(form.errors)

        def pay(order):
            if order.user_id != request.user.pk:
                raise PermissionDenied
            try:
                pay_with_demo_card(order, request.user, form.cleaned_data["card_number"])
            except PaymentDeclined as error:
                raise PaymentRequired(str(error)) from error

        return self._change(pay)

    @extend_schema(responses={(200, "application/octet-stream"): OpenApiTypes.BINARY})
    @action(
        detail=True, url_path="ebooks/(?P<item_id>[0-9]+)", url_name="ebook", permission_classes=[IsAuthenticated],
    )
    def ebook(self, request, pk=None, item_id=None):
        """Download an e-book of your own paid order; the address is in ``items.download``."""
        return ebook_response(request.user, self.get_object().pk, item_id)

    @extend_schema(request=ShipSerializer, responses=OrderSerializer)
    @action(detail=True, methods=["post"], permission_classes=[needs("catalog.ship_order")])
    def ship(self, request, pk=None):
        """Mark a paid order as shipped (needs a permission) and, optionally, save its tracking number."""
        data = ShipSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        number = data.validated_data.get("tracking_number", "")

        def ship(order):
            with transaction.atomic():
                change_status(order, Order.Status.SHIPPED, request.user)
                if number:
                    Order.objects.filter(pk=order.pk).update(tracking_number=number)

        return self._change(ship)

    @extend_schema(request=None, responses=OrderSerializer)
    @action(detail=True, methods=["post"], permission_classes=[needs("catalog.ship_order")])
    def deliver(self, request, pk=None):
        """Mark a shipped order as delivered (needs a permission)."""
        return self._change(lambda order: change_status(order, Order.Status.DELIVERED, request.user))


class ReturnViewSet(viewsets.ReadOnlyModelViewSet):
    """Returns of the current user; employees may read everyone's returns.

    POST requests a return of books of your own delivered order within the return period.
    """

    queryset = ReturnRequest.objects.select_related("order__user", "payout").prefetch_related("items__order_item")
    serializer_class = ReturnSerializer
    permission_classes = [IsAuthenticated]
    filterset_class = ReturnFilter
    ordering_fields = ("created_at", "refund")

    def get_queryset(self):
        queryset, user = super().get_queryset(), self.request.user
        return queryset if user.has_perm("catalog.view_returnrequest") else queryset.filter(order__user_id=user.pk)

    def _answer(self, change, code=status.HTTP_200_OK):
        try:
            item = change()
        except CheckoutError as error:
            raise ValidationError({error.field: [str(error)]}) from error
        except OrderError as error:
            raise Conflict(str(error)) from error
        return Response(self.get_serializer(self.get_queryset().get(pk=item.pk)).data, status=code)

    @extend_schema(request=ReturnCreateSerializer, responses={201: ReturnSerializer})
    def create(self, request):
        data = ReturnCreateSerializer(data=request.data, context=self.get_serializer_context())
        data.is_valid(raise_exception=True)
        choice = data.validated_data
        quantities = {row["order_item"]: row["quantity"] for row in choice["items"]}
        return self._answer(
            lambda: create_return(choice["order"], choice["reason"], quantities, choice.get("comment", "")),
            status.HTTP_201_CREATED,
        )

    def _staff(self, new_status):
        data = ReturnAnswerSerializer(data=self.request.data)
        data.is_valid(raise_exception=True)
        item, answer = self.get_object(), data.validated_data.get("answer", "")
        return self._answer(lambda: change_return(item, new_status, self.request.user, answer))

    @extend_schema(request=None, responses=ReturnSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """Withdraw your own request that has not been answered yet."""
        item = self.get_object()
        if item.order.user_id != request.user.pk:
            raise PermissionDenied
        return self._answer(lambda: change_return(item, ReturnRequest.Status.CANCELLED))

    @extend_schema(request=ReturnAnswerSerializer, responses=ReturnSerializer)
    @action(detail=True, methods=["post"], permission_classes=[needs("catalog.decide_returnrequest")])
    def approve(self, request, pk=None):
        """Approve a request (needs a permission)."""
        return self._staff(ReturnRequest.Status.APPROVED)

    @extend_schema(request=ReturnAnswerSerializer, responses=ReturnSerializer)
    @action(detail=True, methods=["post"], permission_classes=[needs("catalog.decide_returnrequest")])
    def reject(self, request, pk=None):
        """Reject a request (needs a permission); ``answer`` is required."""
        return self._staff(ReturnRequest.Status.REJECTED)

    @extend_schema(request=None, responses=ReturnSerializer)
    @action(detail=True, methods=["post"], permission_classes=[needs("catalog.receive_returnrequest")])
    def receive(self, request, pk=None):
        """Confirm that the books have come back (needs a permission): the money goes back to the buyer."""
        return self._staff(ReturnRequest.Status.RECEIVED)


class RefundViewSet(viewsets.ReadOnlyModelViewSet):
    """Refunds of the current user; employees may read everyone's. They are created and sent automatically."""

    queryset = Refund.objects.all()
    serializer_class = RefundSerializer
    permission_classes = [IsAuthenticated]
    filterset_class = RefundFilter
    ordering_fields = ("created_at", "amount")

    def get_queryset(self):
        queryset, user = super().get_queryset(), self.request.user
        return queryset if user.has_perm("catalog.view_refund") else queryset.filter(order__user_id=user.pk)

    def _change(self, change):
        refund = self.get_object()
        try:
            change(refund)
        except RefundError as error:
            raise Conflict(str(error)) from error
        refund.refresh_from_db()
        return Response(self.get_serializer(refund).data)

    @extend_schema(request=None, responses=RefundSerializer)
    @action(detail=True, methods=["post"], permission_classes=[needs("catalog.handle_refund")])
    def retry(self, request, pk=None):
        """Send a failed refund again (needs a permission); 409 if it has not failed."""
        return self._change(retry_refund)

    @extend_schema(request=None, responses=RefundSerializer)
    @action(detail=True, methods=["post"], url_path="mark-refunded",
            permission_classes=[needs("catalog.handle_refund")])
    def mark_refunded(self, request, pk=None):
        """Note that the money of a failed refund was returned by hand (needs a permission)."""
        return self._change(mark_refunded)


class SalesReportView(views.APIView):
    """Paid orders of a period without cancelled ones. The default period is the last 30 days."""

    permission_classes = [needs("catalog.view_sales_report")]

    @extend_schema(
        parameters=[OpenApiParameter("date_from", date), OpenApiParameter("date_to", date)],
        responses=SalesReportSerializer,
    )
    def get(self, request):
        form = PeriodForm(request.query_params)
        if not form.is_valid():
            raise ValidationError(form.errors)
        report = sales_report(form.cleaned_data["date_from"], form.cleaned_data["date_to"])
        return Response(SalesReportSerializer(report).data)
