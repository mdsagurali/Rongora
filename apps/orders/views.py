from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers

from .models import Order, OrderItem, ReturnRequest
from .serializers import (
    OrderSerializer,
    OrderItemSerializer,
    ReturnRequestSerializer,
    ReturnRequestReviewSerializer,
)

from .return_services import (
    review_return_request,
    receive_return_request,
    complete_return_request,
)
from .permissions import (
    IsOrderOwnerOrStaff,
    IsOrderItemOwnerOrVendor,
    IsReturnRequestOwnerOrStaff,
    is_active_admin,
)
from .services import update_order_item_status


class OrderListAPIView(generics.ListAPIView):
    serializer_class = OrderSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return (
            Order.objects.filter(user=self.request.user)
            .prefetch_related("items")
            .order_by("-created_at")
        )


class OrderDetailAPIView(generics.RetrieveAPIView):
    serializer_class = OrderSerializer
    permission_classes = [
        IsAuthenticated,
        IsOrderOwnerOrStaff,
    ]
    lookup_field = "order_number"

    def get_queryset(self):
        queryset = Order.objects.prefetch_related("items")

        if is_active_admin(self.request.user):
            return queryset

        return queryset.filter(user=self.request.user)


class VendorOrderItemListAPIView(generics.ListAPIView):
    serializer_class = OrderItemSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user

        if user.is_staff:
            return OrderItem.objects.select_related(
                "order", "product", "variant"
            ).order_by("-created_at")

        return OrderItem.objects.filter(
            product__vendor__user=user
        ).select_related(
            "order", "product", "variant"
        ).order_by("-created_at")


class VendorOrderItemStatusUpdateAPIView(generics.UpdateAPIView):
    serializer_class = OrderItemSerializer
    permission_classes = [
        IsAuthenticated,
        IsOrderItemOwnerOrVendor,
    ]
    http_method_names = ["patch"]

    def get_queryset(self):
        return OrderItem.objects.select_related(
            "order", "product", "variant", "product__vendor"
        )

    def update(self, request, *args, **kwargs):
        raise PermissionDenied(
            "Use the dedicated status update endpoint."
        )

    def partial_update(self, request, *args, **kwargs):
        order_item = self.get_object()

        if order_item.product.vendor.user_id != request.user.id:
            if not request.user.is_staff:
                raise PermissionDenied(
                    "You can only update your own products' order items."
                )

        new_status = request.data.get("status")

        if not new_status:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({"status": "This field is required."})

        order_item = update_order_item_status(
            order_item=order_item,
            new_status=new_status,
        )

        return Response(
            self.get_serializer(order_item).data
        )


class ReturnRequestListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = ReturnRequestSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = ReturnRequest.objects.select_related(
            "order_item",
            "user",
            "reviewed_by",
            "received_by",
            "completed_by",
        ).order_by("-created_at")

        if is_active_admin(self.request.user):
            return queryset

        return queryset.filter(user=self.request.user)

    def perform_create(self, serializer):
        serializer.save()



class ReturnRequestDetailAPIView(generics.RetrieveAPIView):
    serializer_class = ReturnRequestSerializer
    permission_classes = [
        IsAuthenticated,
        IsReturnRequestOwnerOrStaff,
    ]

    def get_queryset(self):
        queryset = ReturnRequest.objects.select_related(
            "order_item",
            "user",
            "reviewed_by",
            "received_by",
            "completed_by",
        )

        if is_active_admin(self.request.user):
            return queryset

        return queryset.filter(user=self.request.user)


class ReturnAdminAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def require_admin(self, request):
        if not is_active_admin(request.user):
            raise PermissionDenied(
                "Only active administrators can perform this action."
            )


class ReturnRequestReviewAPIView(ReturnAdminAPIView):
    @extend_schema(
        operation_id="orders_return_request_review",
        request=ReturnRequestReviewSerializer,
        responses={200: ReturnRequestSerializer},
    )
    def post(self, request, pk):
        self.require_admin(request)

        decision = request.data.get("decision")

        if decision not in ("approved", "rejected"):
            raise ValidationError({
                "decision": "Choose either approved or rejected."
            })

        return_request = review_return_request(
            return_request_id=pk,
            reviewer=request.user,
            decision=decision,
        )

        return Response(
            ReturnRequestSerializer(return_request).data,
            status=status.HTTP_200_OK,
        )


class ReturnRequestReceiveAPIView(ReturnAdminAPIView):
    @extend_schema(
        operation_id="orders_return_request_receive",
        request=None,
        responses={200: ReturnRequestSerializer},
    )
    def post(self, request, pk):
        self.require_admin(request)

        return_request = receive_return_request(
            return_request_id=pk,
            receiver=request.user,
        )

        return Response(
            ReturnRequestSerializer(return_request).data,
            status=status.HTTP_200_OK,
        )


class ReturnRequestCompleteAPIView(ReturnAdminAPIView):
    @extend_schema(
        operation_id="orders_return_request_complete",
        request=None,
        responses={
            200: inline_serializer(
                name="ReturnRequestCompleteResponse",
                fields={
                    "return_request": ReturnRequestSerializer(),
                    "wallet_reversal": inline_serializer(
                        name="ReturnWalletReversalResponse",
                        fields={
                            "created": serializers.BooleanField(),
                            "no_earning": serializers.BooleanField(),
                        },
                    ),
                },
            ),
        },
    )
    def post(self, request, pk):
        self.require_admin(request)

        result = complete_return_request(
            return_request_id=pk,
            reviewer=request.user,
        )

        return Response(
            {
                "return_request": ReturnRequestSerializer(
                    result["return_request"]
                ).data,
                "wallet_reversal": {
                    "created": result["wallet_reversal"].get("created", False),
                    "no_earning": result["wallet_reversal"].get(
                        "no_earning", False
                    ),
                },
            },
            status=status.HTTP_200_OK,
        )