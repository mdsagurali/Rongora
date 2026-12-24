from datetime import timedelta
from django.utils import timezone
from rest_framework import serializers

from apps.orders.models import Order, OrderItem, ReturnRequest


class OrderItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderItem
        fields = (
            "id",
            "product",
            "variant",
            "product_name",
            "variant_size",
            "quantity",
            "unit_price",
            "discount_percentage",
            "line_total",
            "status",
            "delivered_at",
            "created_at",
        )
        read_only_fields = fields


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)

    class Meta:
        model = Order
        fields = (
            "id",
            "order_number",
            "status",
            "delivery_method",
            "delivery_address",
            "coupon_code",
            "subtotal",
            "discount_amount",
            "delivery_fee",
            "tip_amount",
            "total_amount",
            "items",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class ReturnRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReturnRequest
        fields = (
            "id",
            "order_item",
            "reason",
            "status",
            "reviewed_by",
            "reviewed_at",
            "received_by",
            "received_at",
            "completed_by",
            "completed_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "status",
            "reviewed_by",
            "reviewed_at",
            "received_by",
            "received_at",
            "completed_by",
            "completed_at",
            "created_at",
            "updated_at",
        )

    def create(self, validated_data):
        from .return_services import create_return_request

        request = self.context["request"]

        return create_return_request(
            user=request.user,
            order_item_id=validated_data["order_item"].pk,
            reason=validated_data["reason"],
        )


class ReturnRequestReviewSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(
        choices=("approved", "rejected"),
    )
