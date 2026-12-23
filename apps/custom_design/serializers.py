from rest_framework import serializers

from apps.accounts.models import Address
from apps.vendors.models import VendorProfile

from .models import CustomRequest, Measurement


class MeasurementSerializer(serializers.ModelSerializer):
    class Meta:
        model = Measurement
        exclude = ("user",)
        read_only_fields = ("id", "created_at", "updated_at")


class CustomRequestCreateSerializer(serializers.ModelSerializer):
    reference_image = serializers.ImageField(write_only=True)
    vendor_id = serializers.IntegerField(write_only=True)
    measurement_id = serializers.IntegerField(write_only=True)

    class Meta:
        model = CustomRequest
        fields = (
            "id", "vendor_id", "measurement_id",
            "reference_image", "description", "status",
            "quote_amount", "estimated_completion_days",
            "vendor_note", "rejection_reason",
            "delivery_method", "delivery_address",
            "payment", "order", "created_at", "updated_at",
        )
        read_only_fields = (
            "id", "status", "quote_amount",
            "estimated_completion_days", "vendor_note",
            "rejection_reason", "delivery_method",
            "delivery_address", "payment", "order",
            "created_at", "updated_at",
        )

    def validate_vendor_id(self, value):
        vendor = VendorProfile.objects.filter(
            pk=value,
            application_status=VendorProfile.ApplicationStatus.APPROVED,
            kyc_status=VendorProfile.KYCStatus.VERIFIED,
            user__role="vendor",
            user__is_active=True,
        ).first()
        if vendor is None:
            raise serializers.ValidationError(
                "Selected vendor is not eligible for custom design requests."
            )
        return value

    def validate_measurement_id(self, value):
        user = self.context["request"].user
        if not Measurement.objects.filter(pk=value, user=user).exists():
            raise serializers.ValidationError(
                "Measurement not found in your account."
            )
        return value

    def create(self, validated_data):
        vendor_id = validated_data.pop("vendor_id")
        measurement_id = validated_data.pop("measurement_id")
        return CustomRequest.objects.create(
            customer=self.context["request"].user,
            vendor_id=vendor_id,
            measurement_id=measurement_id,
            **validated_data,
        )


class CustomRequestReadSerializer(serializers.ModelSerializer):
    has_reference_image = serializers.SerializerMethodField()

    def get_has_reference_image(self, obj) -> bool:
        return bool(obj.reference_image)

    vendor_name = serializers.CharField(
        source="vendor.business_name", read_only=True
    )
    measurement_name = serializers.CharField(
        source="measurement.name", read_only=True
    )
    payment_id = serializers.IntegerField(
        read_only=True, allow_null=True
    )
    order_number = serializers.UUIDField(
        source="order.order_number", read_only=True, allow_null=True
    )

    class Meta:
        model = CustomRequest
        fields = (
            "id", "customer", "vendor", "vendor_name",
            "measurement", "measurement_name",
            'has_reference_image', "description", "status",
            "quote_amount", "estimated_completion_days",
            "vendor_note", "rejection_reason",
            "delivery_method", "delivery_address",
            "payment_id", "order_number",
            "created_at", "updated_at",
        )
        read_only_fields = fields


class VendorQuoteSerializer(serializers.Serializer):
    quote_amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=10
    )
    estimated_completion_days = serializers.IntegerField(min_value=1)
    vendor_note = serializers.CharField(required=False, allow_blank=True)


class VendorRejectSerializer(serializers.Serializer):
    rejection_reason = serializers.CharField(
        min_length=3, max_length=2000
    )


class CustomerAcceptQuoteSerializer(serializers.Serializer):
    delivery_method = serializers.ChoiceField(
        choices=CustomRequest.DeliveryMethod.choices
    )
    address_id = serializers.IntegerField(required=False)

    def validate(self, attrs):
        method = attrs["delivery_method"]
        address_id = attrs.get("address_id")
        user = self.context["request"].user

        if method == CustomRequest.DeliveryMethod.DELIVERY:
            if not address_id:
                raise serializers.ValidationError({
                    "address_id": "An address is required for delivery."
                })
            address = Address.objects.filter(
                pk=address_id, user=user
            ).first()
            if address is None:
                raise serializers.ValidationError({
                    "address_id": "Address not found in your account."
                })
            if not user.phone_verified:
                raise serializers.ValidationError(
                    "Verify your phone number before choosing delivery."
                )
            if address.phone_number != user.phone_number:
                raise serializers.ValidationError({
                    "address_id": (
                        "Address phone number must match your verified "
                        "account phone number."
                    )
                })
            attrs["address"] = address
        elif address_id:
            raise serializers.ValidationError({
                "address_id": "Pickup does not require a delivery address."
            })

        return attrs


class VendorProductionStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=(
        CustomRequest.Status.IN_PROGRESS,
        CustomRequest.Status.READY_FOR_DELIVERY,
        CustomRequest.Status.READY_FOR_PICKUP,
    ))
