from django.shortcuts import get_object_or_404
from urllib.parse import urlparse

from django.conf import settings
from rest_framework import generics, serializers, status
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.vendors.models import VendorProfile

from .models import CustomRequest, Measurement
from .serializers import (
    MeasurementSerializer,
    CustomRequestCreateSerializer,
    CustomRequestReadSerializer,
    VendorQuoteSerializer,
    VendorRejectSerializer,
    CustomerAcceptQuoteSerializer,
    VendorProductionStatusSerializer,
)
from .services import (
    accept_custom_quote,
    get_eligible_vendor,
    reject_custom_request,
    require_customer,
    submit_quote,
    update_production_status,
)


class MeasurementListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = MeasurementSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        if self.request.user.role != User.Role.CUSTOMER:
            raise PermissionDenied("Only customers can manage measurements.")
        return Measurement.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        require_customer(self.request.user)
        serializer.save(user=self.request.user)


class MeasurementDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = MeasurementSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        require_customer(self.request.user)
        return Measurement.objects.filter(user=self.request.user)


class CustomRequestListCreateAPIView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user

        if user.role == User.Role.CUSTOMER:
            return CustomRequest.objects.filter(
                customer=user
            ).select_related("vendor", "measurement", "payment", "order")

        if user.role == User.Role.VENDOR:
            vendor = get_eligible_vendor(user)
            return CustomRequest.objects.filter(
                vendor=vendor
            ).select_related("customer", "measurement", "payment", "order")

        raise PermissionDenied(
            "Only customers and eligible vendors can access these requests."
        )

    def get_serializer_class(self):
        if self.request.method == "POST":
            return CustomRequestCreateSerializer
        return CustomRequestReadSerializer

    def perform_create(self, serializer):
        require_customer(self.request.user)
        serializer.save()


class CustomRequestDetailAPIView(generics.RetrieveAPIView):
    serializer_class = CustomRequestReadSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        if user.role == User.Role.CUSTOMER:
            return CustomRequest.objects.filter(customer=user)
        if user.role == User.Role.VENDOR:
            vendor = get_eligible_vendor(user)
            return CustomRequest.objects.filter(vendor=vendor)
        raise PermissionDenied("You cannot access custom design requests.")


class VendorQuoteAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=VendorQuoteSerializer,
        responses={200: CustomRequestReadSerializer},
    )
    def post(self, request, pk):
        serializer = VendorQuoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        custom_request = submit_quote(
            request_id=pk,
            vendor_user=request.user,
            **serializer.validated_data,
        )
        return Response(
            CustomRequestReadSerializer(
                custom_request, context={"request": request}
            ).data,
            status=status.HTTP_200_OK,
        )


class VendorRejectCustomRequestAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=VendorRejectSerializer,
        responses={200: CustomRequestReadSerializer},
    )
    def post(self, request, pk):
        serializer = VendorRejectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        custom_request = reject_custom_request(
            request_id=pk,
            vendor_user=request.user,
            **serializer.validated_data,
        )
        return Response(
            CustomRequestReadSerializer(
                custom_request, context={"request": request}
            ).data
        )


class CustomerAcceptQuoteAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=CustomerAcceptQuoteSerializer,
        responses={200: CustomRequestReadSerializer},
    )
    def post(self, request, pk):
        require_customer(request.user)
        serializer = CustomerAcceptQuoteSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        custom_request = accept_custom_quote(
            request_id=pk,
            customer=request.user,
            delivery_method=data["delivery_method"],
            address=data.get("address"),
        )
        return Response(
            CustomRequestReadSerializer(
                custom_request, context={"request": request}
            ).data
        )


class VendorProductionStatusAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=VendorProductionStatusSerializer,
        responses={200: CustomRequestReadSerializer},
    )
    def post(self, request, pk):
        serializer = VendorProductionStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        custom_request = update_production_status(
            request_id=pk,
            vendor_user=request.user,
            new_status=serializer.validated_data["status"],
        )
        return Response(
            CustomRequestReadSerializer(
                custom_request, context={"request": request}
            ).data
        )



class CustomDesignCheckoutAPIView(APIView):
    """
    Start or reuse SSLCommerz checkout for an accepted custom-design quote.
    Custom-design payments do not reserve catalog stock.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="custom_design_checkout",
        request=None,
        responses={
            201: inline_serializer(
                name="CustomDesignCheckoutCreatedResponse",
                fields={
                    "payment_id": serializers.IntegerField(),
                    "transaction_id": serializers.CharField(),
                    "amount": serializers.CharField(),
                    "currency": serializers.CharField(),
                    "status": serializers.CharField(),
                    "gateway_url": serializers.URLField(),
                },
            ),
            200: inline_serializer(
                name="CustomDesignCheckoutReusedResponse",
                fields={
                    "payment_id": serializers.IntegerField(),
                    "transaction_id": serializers.CharField(),
                    "amount": serializers.CharField(),
                    "currency": serializers.CharField(),
                    "status": serializers.CharField(),
                    "gateway_url": serializers.URLField(),
                },
            ),
            502: inline_serializer(
                name="CustomDesignCheckoutGatewayErrorResponse",
                fields={
                    "detail": serializers.CharField(),
                    "payment_id": serializers.IntegerField(),
                    "transaction_id": serializers.CharField(),
                    "status": serializers.CharField(),
                },
            ),
        },
    )
    def post(self, request, pk):
        require_customer(request.user)

        if not request.user.email:
            raise ValidationError("A valid email is required.")

        if not request.user.phone_number:
            raise ValidationError(
                "A valid phone number is required for payment."
            )

        if not request.user.phone_verified:
            raise ValidationError(
                "Verify your phone number before starting payment."
            )

        # Validate SSLCommerz configuration before creating a Payment.
        callback_base = (
            settings.SSLCOMMERZ_CALLBACK_BASE_URL or ""
        ).rstrip("/")

        if not callback_base:
            raise ValidationError(
                "SSLCommerz callback URL is not configured."
            )

        parsed_callback = urlparse(callback_base)

        if (
            parsed_callback.scheme != "https"
            or not parsed_callback.hostname
            or parsed_callback.username
            or parsed_callback.password
            or parsed_callback.query
            or parsed_callback.fragment
        ):
            raise ValidationError(
                "SSLCommerz callback URL must be a valid HTTPS URL."
            )

        if (
            not settings.SSLCOMMERZ_STORE_ID
            or not settings.SSLCOMMERZ_STORE_PASSWORD
        ):
            raise ValidationError(
                "SSLCommerz credentials are not configured."
            )

        from apps.payments.models import Payment
        from apps.payments.services import (
            create_custom_design_payment,
            create_sslcommerz_session,
        )

        payment = create_custom_design_payment(
            custom_request_id=pk,
            customer=request.user,
        )

        snapshot = payment.checkout_data
        delivery_method = snapshot["delivery_method"]
        delivery_address = snapshot["delivery_address"]

        customer_name = (
            request.user.get_full_name()
            or request.user.email
        )

        payload = {
            "store_id": settings.SSLCOMMERZ_STORE_ID,
            "store_passwd": settings.SSLCOMMERZ_STORE_PASSWORD,
            "total_amount": str(payment.amount),
            "currency": payment.currency,
            "tran_id": payment.transaction_id,

            "success_url": (
                f"{callback_base}/api/payments/callback/success/"
            ),
            "fail_url": (
                f"{callback_base}/api/payments/callback/fail/"
            ),
            "cancel_url": (
                f"{callback_base}/api/payments/callback/cancel/"
            ),
            "ipn_url": (
                f"{callback_base}/api/payments/ipn/"
            ),

            "cus_name": customer_name,
            "cus_email": request.user.email,
            "cus_add1": (
                delivery_address[:250]
                if delivery_method == "delivery"
                else "Store Pickup"
            ),
            "cus_city": "Dhaka",
            "cus_postcode": "0000",
            "cus_country": "Bangladesh",
            "cus_phone": request.user.phone_number,

            "shipping_method": (
                "YES"
                if delivery_method == "delivery"
                else "NO"
            ),
            "product_name": "RONGORA Custom Design",
            "product_category": "clothing",
            "product_profile": "physical-goods",
            "num_of_item": "1",
            "product_amount": str(payment.amount),
            "discount_amount": "0.00",
            "value_a": str(payment.pk),
        }

        session_result = create_sslcommerz_session(
            payment=payment,
            payload=payload,
        )

        if session_result["status"] == "FAILED":
            return Response(
                {
                    "detail": session_result["detail"],
                    "payment_id": payment.pk,
                    "transaction_id": payment.transaction_id,
                    "status": Payment.Status.FAILED,
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if session_result["status"] != "SUCCESS":
            return Response(
                {
                    "detail": session_result["detail"],
                    "payment_id": payment.pk,
                    "transaction_id": payment.transaction_id,
                    "status": Payment.Status.PENDING,
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response(
            {
                "payment_id": payment.pk,
                "transaction_id": payment.transaction_id,
                "amount": str(payment.amount),
                "currency": payment.currency,
                "status": payment.status,
                "gateway_url": session_result["GatewayPageURL"],
            },
            status=(
                status.HTTP_200_OK
                if session_result.get("reused")
                else status.HTTP_201_CREATED
            ),
        )


class VendorCompleteCustomPickupAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={200: CustomRequestReadSerializer})
    def post(self, request, pk):
        from .services import complete_custom_pickup
        from .serializers import CustomRequestReadSerializer

        custom_request = complete_custom_pickup(
            request_id=pk,
            vendor_user=request.user,
        )
        return Response(
            CustomRequestReadSerializer(custom_request).data,
            status=status.HTTP_200_OK,
        )


class CustomRequestReferenceImageAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(self, request, pk):
        import os

        from django.http import FileResponse
        from rest_framework.exceptions import NotFound, PermissionDenied

        from .models import CustomRequest
        from .services import get_eligible_vendor

        custom_request = get_object_or_404(
            CustomRequest.objects.select_related(
                "customer",
                "vendor",
                "vendor__user",
            ),
            pk=pk,
        )

        if not request.user.is_active:
            raise PermissionDenied("Inactive accounts cannot access files.")

        is_customer_owner = custom_request.customer_id == request.user.pk
        is_assigned_vendor = False

        if request.user.role == "vendor":
            vendor_profile = get_eligible_vendor(request.user)
            is_assigned_vendor = custom_request.vendor_id == vendor_profile.pk

        if not (is_customer_owner or is_assigned_vendor):
            # Do not reveal whether another user's request exists.
            raise NotFound("Reference image not found.")

        document = custom_request.reference_image
        if not document:
            raise NotFound("Reference image is not available.")

        try:
            document.open("rb")
            response = FileResponse(
                document,
                as_attachment=True,
                filename=os.path.basename(document.name),
                content_type="application/octet-stream",
            )
        except (OSError, ValueError):
            raise NotFound("Reference image file is unavailable.")

        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response
