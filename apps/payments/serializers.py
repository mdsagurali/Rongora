
from rest_framework import serializers

from apps.orders.models import Order


class CheckoutSerializer(serializers.Serializer):
    delivery_method = serializers.ChoiceField(
        choices=Order.DeliveryMethod.choices,
    )
    address_id = serializers.IntegerField(
        required=False,
        allow_null=True,
    )
    tip_amount = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=0,
        default="0.00",
    )
    coupon_code = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=50,
    )

    def validate(self, attrs):
        delivery_method = attrs["delivery_method"]
        address_id = attrs.get("address_id")

        if (
            delivery_method == Order.DeliveryMethod.DELIVERY
            and not address_id
        ):
            raise serializers.ValidationError({
                "address_id": "Address is required for delivery."
            })

        if (
            delivery_method == Order.DeliveryMethod.PICKUP
            and address_id
        ):
            raise serializers.ValidationError({
                "address_id": "Address is not required for pickup."
            })

        return attrs


class EventCheckoutSerializer(CheckoutSerializer):
    invitation_token = serializers.UUIDField()
    variant_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=99)



from .models import Refund


class RefundRequestSerializer(serializers.Serializer):
    return_request_id = serializers.IntegerField(min_value=1)


class RefundReviewSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(
        choices=("approve", "reject")
    )
    reason = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=5000,
    )


class RefundSerializer(serializers.ModelSerializer):
    transaction_id = serializers.CharField(
        source="payment.transaction_id",
        read_only=True,
    )
    return_request_id = serializers.IntegerField(

        read_only=True,
    )

    class Meta:
        model = Refund
        fields = (
            "id",
            "payment",
            "transaction_id",
            "return_request_id",
            "amount",
            "reason",
            "status",
            "refund_trans_id",
            "gateway_status",
            "gateway_refund_id",
            "failure_reason",
            "reviewed_by",
            "reviewed_at",
            "processed_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields
