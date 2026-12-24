from decimal import Decimal
from urllib.parse import urlparse

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404

from rest_framework import serializers, status
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import Address

from .models import Payment
from .serializers import CheckoutSerializer, EventCheckoutSerializer
from .services import (
    create_checkout_payment,
    create_event_checkout_payment,
    create_sslcommerz_session,
    release_stock_reservation,
    process_successful_payment,
    reconcile_sslcommerz_transaction,
    verify_sslcommerz_ipn_signature,
)


class CheckoutAPIView(APIView):
    permission_classes = [IsAuthenticated]
    serializer_class = CheckoutSerializer

    def create_payment(self, *, user, data, delivery_address):
        return create_checkout_payment(
            user=user,
            delivery_method=data["delivery_method"],
            delivery_address=delivery_address,
            delivery_fee="0.00",
            tip_amount=data["tip_amount"],
            coupon_code=data.get("coupon_code", ""),
        )

    @extend_schema(operation_id="payments_checkout", request=CheckoutSerializer, responses={201: inline_serializer(name="CheckoutSuccessResponse", fields={"payment_id": serializers.IntegerField(), "transaction_id": serializers.CharField(), "amount": serializers.CharField(), "currency": serializers.CharField(), "status": serializers.CharField(), "gateway_url": serializers.URLField()}), 200: inline_serializer(name="CheckoutReusedResponse", fields={"payment_id": serializers.IntegerField(), "transaction_id": serializers.CharField(), "amount": serializers.CharField(), "currency": serializers.CharField(), "status": serializers.CharField(), "gateway_url": serializers.URLField()}), 502: inline_serializer(name="CheckoutGatewayErrorResponse", fields={"detail": serializers.CharField(), "payment_id": serializers.IntegerField(), "transaction_id": serializers.CharField(), "status": serializers.CharField()})})
    def post(self, request):
        if request.user.role != "customer":
            return Response(
                {"detail": "Only customers can checkout."},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data

        # Validate gateway configuration before creating a Payment.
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

        delivery_address = ""
        customer_address = None

        if data["delivery_method"] == "delivery":
            customer_address = get_object_or_404(
                Address,
                pk=data["address_id"],
                user=request.user,
            )

            delivery_address = ", ".join(
                value.strip()
                for value in [
                    customer_address.address_line,
                    customer_address.city,
                    customer_address.state,
                    customer_address.postal_code,
                ]
                if value and value.strip()
            )

            customer_name = customer_address.full_name
            customer_phone = customer_address.phone_number
            customer_city = customer_address.city

            if customer_phone != request.user.phone_number:
                raise ValidationError(
                    "Delivery address phone must match your verified account phone."
                )
            customer_postcode = (
                customer_address.postal_code or "0000"
            )

        else:
            customer_name = (
                request.user.get_full_name()
                or request.user.email
            )
            customer_phone = request.user.phone_number
            customer_city = "Dhaka"
            customer_postcode = "0000"

        if not request.user.email:
            raise ValidationError("A valid email is required.")

        if not customer_phone:
            raise ValidationError(
                "A valid phone number is required for payment."
            )

        if not request.user.phone_verified:
            raise ValidationError(
                "Verify your phone number before placing an order."
            )

        # Create payment and reserve stock.
        payment = self.create_payment(
            user=request.user,
            data=data,
            delivery_address=delivery_address,
        )

        # SSLCommerz amount limits.
        if not (
            Decimal("10.00")
            <= payment.amount
            <= Decimal("500000.00")
        ):
            with transaction.atomic():
                locked_payment = (
                    Payment.objects
                    .select_for_update()
                    .get(pk=payment.pk)
                )

                locked_payment.status = Payment.Status.FAILED
                locked_payment.save(
                    update_fields=["status", "updated_at"]
                )

                release_stock_reservation(
                    payment=locked_payment
                )

            raise ValidationError(
                "SSLCommerz supports transaction amounts "
                "between BDT 10.00 and BDT 500000.00."
            )

        checkout = payment.checkout_data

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
                customer_address.address_line
                if customer_address
                else "Store Pickup"
            ),
            "cus_city": customer_city,
            "cus_postcode": customer_postcode,
            "cus_country": "Bangladesh",
            "cus_phone": customer_phone,

            "shipping_method": (
                "YES" if customer_address else "NO"
            ),
            "product_name": "RONGORA Products",
            "product_category": "clothing",
            "product_profile": "physical-goods",

            "num_of_item": str(len(checkout["items"])),
            "product_amount": checkout["subtotal"],
            "discount_amount": checkout["discount_amount"],
            "value_a": str(payment.pk),
        }

        # Create and persist the SSLCommerz session.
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




class EventCheckoutAPIView(CheckoutAPIView):
    serializer_class = EventCheckoutSerializer
    @extend_schema(
        operation_id="payments_event_checkout",
        request=EventCheckoutSerializer,
        responses={
            200: OpenApiTypes.OBJECT,
            201: OpenApiTypes.OBJECT,
            502: OpenApiTypes.OBJECT,
        },
    )

    def post(self, request):
        return super().post(request)

    def create_payment(self, *, user, data, delivery_address):
        return create_event_checkout_payment(
            user=user,
            invitation_token=data["invitation_token"],
            variant_id=data["variant_id"],
            quantity=data["quantity"],
            delivery_method=data["delivery_method"],
            delivery_address=delivery_address,
            tip_amount=data["tip_amount"],
        )





class SSLCommerzCallbackBaseAPIView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get_payload(self, request):
        payload = {}

        for key in request.data:
            if hasattr(request.data, "getlist"):
                values = request.data.getlist(key)
                if len(values) != 1:
                    raise ValidationError(
                        f"Duplicate callback parameter: {key}"
                    )
                payload[key] = values[0]
            else:
                value = request.data[key]
                if not isinstance(value, str):
                    raise ValidationError(
                        f"Invalid callback parameter: {key}"
                    )
                payload[key] = value

        return payload

    def get_payment(self, payload):
        tran_id = payload.get("tran_id")

        if (
            not isinstance(tran_id, str)
            or not tran_id
            or len(tran_id) > 100
        ):
            raise ValidationError("Invalid transaction ID.")

        try:
            return Payment.objects.get(
                transaction_id=tran_id,
                gateway=Payment.Gateway.SSLCOMMERZ,
            )
        except Payment.DoesNotExist:
            raise ValidationError("Payment not found.")

    def result_response(self, payment, result):
        order = result.get("order")

        return Response(
            {
                "payment_id": payment.pk,
                "transaction_id": payment.transaction_id,
                "status": result["status"],
                "order_id": order.pk if order else None,
            },
            status=status.HTTP_200_OK,
        )


class SSLCommerzSuccessCallbackAPIView(SSLCommerzCallbackBaseAPIView):
    @extend_schema(operation_id="payments_sslcommerz_success_callback", request=inline_serializer(name="SSLCommerzSuccessCallbackRequest", fields={"tran_id": serializers.CharField(), "val_id": serializers.CharField(required=False), "value_a": serializers.CharField(required=False)}), responses={200: inline_serializer(name="SSLCommerzCallbackResponse", fields={"payment_id": serializers.IntegerField(), "transaction_id": serializers.CharField(), "status": serializers.CharField(), "order_id": serializers.IntegerField(allow_null=True)})}, auth=[])
    def post(self, request):
        payload = self.get_payload(request)
        payment = self.get_payment(payload)

        val_id = payload.get("val_id")

        if not val_id:
            result = reconcile_sslcommerz_transaction(
                payment=payment
            )
            return self.result_response(payment, result)

        order = process_successful_payment(
            payment_id=payment.pk,
            val_id=val_id,
        )

        return self.result_response(
            payment,
            {
                "status": (
                    "SUCCESS" if order else "REVIEW_REQUIRED"
                ),
                "order": order,
            },
        )


class SSLCommerzFailCallbackAPIView(SSLCommerzCallbackBaseAPIView):
    @extend_schema(operation_id="payments_sslcommerz_fail_callback", request=inline_serializer(name="SSLCommerzFailCallbackRequest", fields={"tran_id": serializers.CharField()}), responses={200: inline_serializer(name="SSLCommerzFailCallbackResponse", fields={"payment_id": serializers.IntegerField(), "transaction_id": serializers.CharField(), "status": serializers.CharField(), "order_id": serializers.IntegerField(allow_null=True)})}, auth=[])
    def post(self, request):
        payload = self.get_payload(request)
        payment = self.get_payment(payload)

        # Never trust the browser's failure redirect.
        result = reconcile_sslcommerz_transaction(
            payment=payment
        )

        return self.result_response(payment, result)


class SSLCommerzCancelCallbackAPIView(SSLCommerzCallbackBaseAPIView):
    @extend_schema(operation_id="payments_sslcommerz_cancel_callback", request=inline_serializer(name="SSLCommerzCancelCallbackRequest", fields={"tran_id": serializers.CharField()}), responses={200: inline_serializer(name="SSLCommerzCancelCallbackResponse", fields={"payment_id": serializers.IntegerField(), "transaction_id": serializers.CharField(), "status": serializers.CharField(), "order_id": serializers.IntegerField(allow_null=True)})}, auth=[])
    def post(self, request):
        payload = self.get_payload(request)
        payment = self.get_payment(payload)

        # Never trust the browser's cancellation redirect.
        result = reconcile_sslcommerz_transaction(
            payment=payment
        )

        return self.result_response(payment, result)


class SSLCommerzIPNAPIView(SSLCommerzCallbackBaseAPIView):
    @extend_schema(operation_id="payments_sslcommerz_ipn", request=inline_serializer(name="SSLCommerzIPNRequest", fields={"tran_id": serializers.CharField(), "val_id": serializers.CharField(required=False), "value_a": serializers.CharField(required=False), "status": serializers.CharField()}), responses={200: inline_serializer(name="SSLCommerzIPNResponse", fields={"payment_id": serializers.IntegerField(), "transaction_id": serializers.CharField(), "status": serializers.CharField(), "order_id": serializers.IntegerField(allow_null=True)}), 400: inline_serializer(name="SSLCommerzIPNErrorResponse", fields={"detail": serializers.CharField()})}, auth=[])
    def post(self, request):
        payload = self.get_payload(request)

        if not verify_sslcommerz_ipn_signature(payload):
            return Response(
                {"detail": "Invalid IPN signature."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payment = self.get_payment(payload)

        # value_a was sent as the local payment ID at checkout.
        value_a = payload.get("value_a")

        if "value_a" in payload and value_a != str(payment.pk):
            raise ValidationError("Payment reference mismatch.")

        gateway_status = str(
            payload.get("status", "")
        ).upper()

        if gateway_status not in {
            "VALID",
            "FAILED",
            "CANCELLED",
        }:
            raise ValidationError("Invalid IPN transaction status.")

        if gateway_status == "VALID":
            val_id = payload.get("val_id")

            if not val_id:
                raise ValidationError(
                    "IPN validation ID is missing."
                )

            order = process_successful_payment(
                payment_id=payment.pk,
                val_id=val_id,
            )

            result = {
                "status": (
                    "SUCCESS" if order else "REVIEW_REQUIRED"
                ),
                "order": order,
            }
        else:
            # Query SSLCommerz independently before changing state.
            result = reconcile_sslcommerz_transaction(
                payment=payment
            )

        return self.result_response(payment, result)



from .models import Refund
from .serializers import (
    RefundSerializer,
    RefundRequestSerializer,
    RefundReviewSerializer,
)
from .refund_services import (
    create_refund_request,
    approve_refund,
    reject_refund,
    reconcile_refund,
    _is_admin as _is_refund_admin,
)


class RefundListCreateAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="payments_refund_list",
        responses={200: RefundSerializer(many=True)},
    )
    def get(self, request):
        if _is_refund_admin(request.user):
            queryset = Refund.objects.all()
        elif (
            request.user.is_active
            and request.user.role == "customer"
        ):
            queryset = Refund.objects.filter(
                payment__user=request.user
            )
        else:
            return Response(
                {"detail": "You cannot access refunds."},
                status=status.HTTP_403_FORBIDDEN,
            )

        queryset = queryset.select_related(
            "payment",
            "return_request",
            "reviewed_by",
        ).order_by("-created_at")

        return Response(RefundSerializer(queryset, many=True).data)

    @extend_schema(
        operation_id="payments_refund_create",
        request=RefundRequestSerializer,
        responses={201: RefundSerializer},
    )
    def post(self, request):
        serializer = RefundRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        refund = create_refund_request(
            user=request.user,
            return_request_id=serializer.validated_data[
                "return_request_id"
            ],
        )

        return Response(
            RefundSerializer(refund).data,
            status=status.HTTP_201_CREATED,
        )


class RefundDetailAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="payments_refund_detail",
        responses={200: RefundSerializer},
    )
    def get(self, request, pk):
        refund = get_object_or_404(
            Refund.objects.select_related(
                "payment",
                "return_request",
                "reviewed_by",
            ),
            pk=pk,
        )

        if not (
            _is_refund_admin(request.user)
            or (
                request.user.is_active
                and request.user.role == "customer"
                and refund.payment.user_id == request.user.pk
            )
        ):
            return Response(
                {"detail": "You cannot access this refund."},
                status=status.HTTP_403_FORBIDDEN,
            )

        return Response(RefundSerializer(refund).data)


class RefundReviewAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="payments_refund_review",
        request=RefundReviewSerializer,
        responses={200: RefundSerializer},
    )
    def post(self, request, pk):
        serializer = RefundReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data

        if data["decision"] == "approve":
            refund = approve_refund(
                refund_id=pk,
                reviewer=request.user,
            )
        else:
            refund = reject_refund(
                refund_id=pk,
                reviewer=request.user,
                reason=data.get("reason", ""),
            )

        refund.refresh_from_db()

        return Response(RefundSerializer(refund).data)


class RefundReconcileAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="payments_refund_reconcile",
        request=None,
        responses={200: RefundSerializer},
    )
    def post(self, request, pk):
        refund = reconcile_refund(
            refund_id=pk,
            actor=request.user,
        )

        return Response(RefundSerializer(refund).data)
