from django.shortcuts import get_object_or_404

from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema, extend_schema_view

from .models import Ticket, ChatMessage, Dispute
from .permissions import IsCustomer, IsSupportStaff
from .serializers import (
    TicketSerializer,
    TicketCreateSerializer,
    TicketStaffUpdateSerializer,
    ChatMessageSerializer,
    DisputeSerializer,
    DisputeCreateSerializer,
    DisputeReviewSerializer,
)
from .services import (
    create_ticket,
    create_message,
    update_ticket,
    create_dispute,
    review_dispute,
)


class TicketListCreateAPIView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        if self.request.method == "POST":
            return TicketCreateSerializer
        return TicketSerializer

    def get_queryset(self):
        queryset = Ticket.objects.select_related(
            "user", "order", "assigned_to",
        ).prefetch_related("messages__sender")

        if IsSupportStaff().has_permission(self.request, self):
            queryset = queryset

            status_filter = self.request.query_params.get("status")
            if status_filter:
                if status_filter not in Ticket.Status.values:
                    return queryset.none()
                queryset = queryset.filter(status=status_filter)

            return queryset

        return queryset.filter(user=self.request.user)

    def create(self, request, *args, **kwargs):
        if request.user.role != "customer" or request.user.is_staff:
            raise PermissionDenied(
                "Only customer accounts can create support tickets."
            )

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        ticket = create_ticket(
            user=request.user,
            validated_data=serializer.validated_data,
        )

        return Response(
            TicketSerializer(ticket).data,
            status=status.HTTP_201_CREATED,
        )


class TicketDetailAPIView(generics.RetrieveAPIView):
    serializer_class = TicketSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = Ticket.objects.select_related(
            "user", "order", "assigned_to",
        ).prefetch_related("messages__sender")

        if IsSupportStaff().has_permission(self.request, self):
            return queryset

        return queryset.filter(user=self.request.user)


class TicketStaffUpdateAPIView(APIView):
    permission_classes = [IsAuthenticated, IsSupportStaff]

    @extend_schema(
        request=TicketStaffUpdateSerializer,
        responses={200: TicketSerializer},
    )
    def patch(self, request, pk):
        ticket = get_object_or_404(Ticket, pk=pk)

        serializer = TicketStaffUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        ticket = update_ticket(
            ticket=ticket,
            reviewer=request.user,
            validated_data=serializer.validated_data,
        )

        return Response(
            TicketSerializer(ticket).data,
            status=status.HTTP_200_OK,
        )


class ChatMessageCreateSerializer(ChatMessageSerializer):
    class Meta(ChatMessageSerializer.Meta):
        fields = ("message",)


@extend_schema_view(
    list=extend_schema(
        responses=ChatMessageSerializer(many=True),
    ),
    post=extend_schema(
        request=ChatMessageCreateSerializer,
        responses={201: ChatMessageSerializer},
    ),
)
class TicketMessageListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = ChatMessageSerializer
    permission_classes = [IsAuthenticated]

    def get_ticket(self):
        ticket = get_object_or_404(
            Ticket.objects.select_related("user", "assigned_to"),
            pk=self.kwargs["ticket_id"],
        )

        if not IsSupportStaff().has_permission(self.request, self):
            if ticket.user_id != self.request.user.id:
                raise PermissionDenied(
                    "You cannot access another user's ticket."
                )

        return ticket

    def get_queryset(self):
        ticket = self.get_ticket()
        return ChatMessage.objects.filter(
            ticket=ticket,
        ).select_related("sender")

    def create(self, request, *args, **kwargs):
        ticket = self.get_ticket()

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        message = create_message(
            ticket=ticket,
            sender=request.user,
            message=serializer.validated_data["message"],
        )

        response_serializer = ChatMessageSerializer(
            message,
            context=self.get_serializer_context(),
        )

        return Response(
            response_serializer.data,
            status=status.HTTP_201_CREATED,
        )

    def get_serializer_class(self):
        if self.request.method == "POST":
            return ChatMessageCreateSerializer
        return ChatMessageSerializer


class DisputeListCreateAPIView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        if self.request.method == "POST":
            return DisputeCreateSerializer
        return DisputeSerializer

    def get_queryset(self):
        queryset = Dispute.objects.select_related(
            "order", "raised_by", "assigned_to", "ticket",
        )

        if IsSupportStaff().has_permission(self.request, self):
            return queryset

        return queryset.filter(raised_by=self.request.user)

    def create(self, request, *args, **kwargs):
        if request.user.role != "customer" or request.user.is_staff:
            raise PermissionDenied(
                "Only customers can create order disputes."
            )

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        dispute = create_dispute(
            user=request.user,
            order=serializer.validated_data["order"],
            reason=serializer.validated_data["reason"],
        )

        return Response(
            DisputeSerializer(dispute).data,
            status=status.HTTP_201_CREATED,
        )


class DisputeDetailAPIView(generics.RetrieveAPIView):
    serializer_class = DisputeSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = Dispute.objects.select_related(
            "order", "raised_by", "assigned_to", "ticket",
        )

        if IsSupportStaff().has_permission(self.request, self):
            return queryset

        return queryset.filter(raised_by=self.request.user)


class DisputeStaffReviewAPIView(APIView):
    permission_classes = [IsAuthenticated, IsSupportStaff]

    @extend_schema(
        request=DisputeReviewSerializer,
        responses={200: DisputeSerializer},
    )
    def patch(self, request, pk):
        dispute = get_object_or_404(Dispute, pk=pk)

        serializer = DisputeReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        dispute = review_dispute(
            dispute=dispute,
            reviewer=request.user,
            validated_data=serializer.validated_data,
        )

        return Response(
            DisputeSerializer(dispute).data,
            status=status.HTTP_200_OK,
        )
