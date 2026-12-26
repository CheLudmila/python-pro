"""Auctions in the REST API; the rules are the same as on the website, see ``auctions.rules``."""

from django.utils.translation import gettext as _
from django_filters import rest_framework as filters
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from auctions import rules
from auctions.models import Bid, Lot, Participant, check_periods
from catalog.models import Book, DeliveryMethod
from catalog.orders import OrderError
from catalog.pricing import CheckoutError

from .exceptions import Conflict
from .permissions import PublicReadModelWrite, needs
from .serializers import BookBriefSerializer, DefaultsSerializer, OrderSerializer, OwnAddressField

MONEY = {"max_digits": 10, "decimal_places": 2}


class BidSerializer(serializers.ModelSerializer):
    participant = serializers.IntegerField(source="participant.number", help_text="Number of the participant.")

    class Meta:
        model = Bid
        fields = ("participant", "amount", "created_at")


class MyEntrySerializer(serializers.Serializer):
    number = serializers.IntegerField()
    best_amount = serializers.DecimalField(**MONEY)
    leading = serializers.BooleanField(help_text="Always false until the bidding starts.")
    can_buy = serializers.BooleanField(help_text="The book is offered to you until ``pay_until``.")
    order = serializers.UUIDField(allow_null=True)


class LotSerializer(DefaultsSerializer):
    book = BookBriefSerializer(read_only=True)
    book_id = serializers.PrimaryKeyRelatedField(source="book", queryset=Book.objects.all(), write_only=True)
    step = serializers.DecimalField(**MONEY, read_only=True, help_text="The least raise in UAH.")
    participants = serializers.IntegerField(source="participant_count", read_only=True, default=0)
    current_price = serializers.SerializerMethodField(help_text="null until the bidding starts: entries are secret.")
    next_amount = serializers.SerializerMethodField(help_text="The least bid accepted now; null if none is.")
    leader = serializers.SerializerMethodField(help_text="Number of the participant with the highest bid.")

    class Meta:
        model = Lot
        fields = (
            "id", "book", "book_id", "text", "text_en", "min_bid", "step_kind", "step_value", "step", "entries_from",
            "entries_until", "starts_at", "ends_at", "status", "participants", "current_price", "next_amount",
            "leader",
        )
        read_only_fields = ("status",)

    def validate(self, data):
        errors = check_periods({
            name: data.get(name, getattr(self.instance, name, None))
            for name in ("entries_from", "entries_until", "starts_at", "ends_at")
        })
        if errors:
            raise serializers.ValidationError({name: [message] for name, message in errors.items()})
        return data

    @extend_schema_field(serializers.DecimalField(**MONEY, allow_null=True))
    def get_current_price(self, lot):
        return f"{lot.top_bid.amount:.2f}" if lot.shows_bids and lot.top_bid else None

    @extend_schema_field(serializers.DecimalField(**MONEY, allow_null=True))
    def get_next_amount(self, lot):
        return f"{lot.next_amount:.2f}" if lot.takes_entries or lot.takes_raises else None

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_leader(self, lot):
        return lot.top_bid.participant.number if lot.shows_bids and lot.top_bid else None


class LotDetailSerializer(LotSerializer):
    bids = serializers.SerializerMethodField(help_text="The highest first; empty until the bidding starts.")
    my_entry = serializers.SerializerMethodField(help_text="null if you do not take part.")
    pay_until = serializers.DateTimeField(read_only=True, help_text="How long the present buyer may pay.")

    class Meta(LotSerializer.Meta):
        fields = (*LotSerializer.Meta.fields, "pay_until", "bids", "my_entry")

    @extend_schema_field(BidSerializer(many=True))
    def get_bids(self, lot):
        return BidSerializer(lot.bids()[:100], many=True).data if lot.shows_bids else []

    @extend_schema_field(MyEntrySerializer(allow_null=True))
    def get_my_entry(self, lot):
        user = self.context["request"].user
        me = lot.participants.filter(user=user).first() if user.is_authenticated else None
        if me is None:
            return None
        return MyEntrySerializer({
            "number": me.number, "best_amount": me.best_amount, "order": me.order_id,
            "leading": bool(lot.shows_bids and lot.top_bid.participant_id == me.pk),
            "can_buy": lot.status == Lot.Status.PAYMENT and lot.offered_to_id == me.pk,
        }).data


class BidCreateSerializer(serializers.Serializer):
    amount = serializers.DecimalField(**MONEY)


class LotBuySerializer(serializers.Serializer):
    """The profile email is used if ``email`` is not sent."""

    email = serializers.EmailField(required=False)
    delivery_method = serializers.PrimaryKeyRelatedField(
        queryset=DeliveryMethod.objects.filter(is_active=True), required=False, allow_null=True,
    )
    address = OwnAddressField(queryset=DeliveryMethod.objects.none(), required=False, allow_null=True)


class LotFilter(filters.FilterSet):
    running = filters.BooleanFilter(method="filter_running", help_text="Lots that take bids now or will take them.")
    mine = filters.BooleanFilter(method="filter_mine", help_text="Auctions you take part in.")

    class Meta:
        model = Lot
        fields = ("status", "book", "running", "mine")

    def filter_running(self, queryset, name, value):
        running = Lot.objects.running().values("pk")
        return queryset.filter(pk__in=running) if value else queryset.exclude(pk__in=running)

    def filter_mine(self, queryset, name, value):
        # Not through ``participants__user``: for a guest it would mean lots without participants.
        mine = Participant.objects.filter(user_id=self.request.user.pk).values("lot")
        return queryset.filter(pk__in=mine) if value else queryset.exclude(pk__in=mine)


class LotViewSet(viewsets.ModelViewSet):
    """Auctions of rare books. Everybody sees the published lots; managing them needs a permission.

    A new lot is a draft. After ``publish`` only its description can be changed.
    """

    queryset = Lot.objects.all()
    permission_classes = [PublicReadModelWrite]
    filterset_class = LotFilter
    search_fields = ("book__title", "book__title_en", "text", "text_en")
    ordering_fields = ("starts_at", "ends_at", "min_bid")

    def get_serializer_class(self):
        return LotSerializer if self.action == "list" else LotDetailSerializer

    def get_queryset(self):
        lots = Lot.objects if self.request.user.has_perm("auctions.view_lot") else Lot.objects.public()
        return lots.with_details().order_by("-starts_at", "-pk")

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        rules.tick()  # after the checks of the token and the limits

    def perform_update(self, serializer):
        if serializer.instance.status != Lot.Status.DRAFT and set(serializer.validated_data) - {"text", "text_en"}:
            raise Conflict(_("Only the description of a published lot can be changed."))
        serializer.save()

    def perform_destroy(self, instance):
        if instance.status != Lot.Status.DRAFT:
            raise Conflict(_("Only a draft can be deleted. Cancel the lot instead."))
        instance.delete()

    def _answer(self, change, *args):
        """Run a rule: a wrong choice is a 400, a wrong moment is a 409."""
        lot = self.get_object()
        try:
            return lot, change(lot, *args)
        except CheckoutError as error:
            raise ValidationError({error.field: [str(error)]}) from error
        except OrderError as error:
            raise Conflict(str(error)) from error

    def _changed(self, change, *args):
        lot, _result = self._answer(change, *args)
        return Response(self.get_serializer(self.get_queryset().get(pk=lot.pk)).data)

    @extend_schema(request=BidCreateSerializer, responses=LotDetailSerializer)
    @action(detail=True, methods=["post"], permission_classes=[IsAuthenticated])
    def bid(self, request, pk=None):
        """Make or change an entry; once the bidding has started, raise the price. 409 if it is not accepted."""
        data = BidCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        return self._changed(rules.place_bid, request.user, data.validated_data["amount"])

    @extend_schema(request=LotBuySerializer, responses={201: OrderSerializer})
    @action(detail=True, methods=["post"], permission_classes=[IsAuthenticated])
    def buy(self, request, pk=None):
        """Create an order for the book you have won; then pay for it like for any other order."""
        data = LotBuySerializer(data=request.data, context=self.get_serializer_context())
        data.is_valid(raise_exception=True)
        email = data.validated_data.get("email") or request.user.email
        if not email:
            raise ValidationError({"email": [_("Enter an email address for the confirmation.")]})
        _lot, order = self._answer(
            rules.buy, request.user, email, data.validated_data.get("delivery_method"),
            data.validated_data.get("address"),
        )
        return Response(
            OrderSerializer(order, context=self.get_serializer_context()).data, status=status.HTTP_201_CREATED,
        )

    @extend_schema(request=None, responses=LotDetailSerializer)
    @action(detail=True, methods=["post"], permission_classes=[IsAuthenticated])
    def decline(self, request, pk=None):
        """Give up the book you have won."""
        return self._changed(rules.decline, request.user)

    @extend_schema(request=None, responses=LotDetailSerializer)
    @action(detail=True, methods=["post"], permission_classes=[needs("auctions.change_lot")])
    def publish(self, request, pk=None):
        """Show a draft to customers and take its copy off the stock (needs a permission)."""
        return self._changed(rules.publish)

    @extend_schema(request=None, responses=LotDetailSerializer)
    @action(detail=True, methods=["post"], permission_classes=[needs("auctions.change_lot")])
    def cancel(self, request, pk=None):
        """Withdraw a lot and return its copy to the stock (needs a permission)."""
        return self._changed(rules.cancel)
