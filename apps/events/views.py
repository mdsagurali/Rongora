from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from .models import Event, Invitation
from .serializers import (
    EventSerializer,
    InvitationCreateSerializer,
    InvitationSerializer,
)
from .services import create_invitation, respond_to_invitation


class EventListCreateAPIView(generics.ListCreateAPIView):
    serializer_class = EventSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Event.objects.filter(
            organizer=self.request.user,
        ).select_related(
            "organizer",
            "selected_product",
            "selected_product__vendor",
        ).order_by("-created_at")


class EventDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = EventSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Event.objects.filter(
            organizer=self.request.user,
        ).select_related(
            "organizer",
            "selected_product",
            "selected_product__vendor",
        )


class InvitationListCreateAPIView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = InvitationSerializer

    def get_event(self):
        return generics.get_object_or_404(
            Event.objects.filter(organizer=self.request.user),
            pk=self.kwargs["event_pk"],
        )

    def get_queryset(self):
        return Invitation.objects.filter(
            event=self.get_event(),
        ).select_related(
            "event",
            "invited_user",
        ).order_by("-created_at")

    def create(self, request, *args, **kwargs):
        event = self.get_event()

        input_serializer = InvitationCreateSerializer(
            data=request.data,
        )
        input_serializer.is_valid(raise_exception=True)

        invitation = create_invitation(
            event=event,
            email=input_serializer.validated_data["email"],
        )

        output_serializer = self.get_serializer(invitation)

        return Response(
            output_serializer.data,
            status=status.HTTP_201_CREATED,
        )


class InvitationAcceptAPIView(APIView):
    permission_classes = [IsAuthenticated]
    @extend_schema(
        request=None,
        responses={
            200: InvitationSerializer,
            400: inline_serializer(
                name="InvitationExpiredResponse",
                fields={"detail": serializers.CharField()},
            ),
        },
    )
    def post(self, request, token):
        invitation, expired = respond_to_invitation(
            token=token,
            user=request.user,
            accepted=True,
        )

        if expired:
            return Response(
                {"detail": "This invitation has expired."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            InvitationSerializer(invitation).data,
            status=status.HTTP_200_OK,
        )


class InvitationDeclineAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=None,
        responses={
            200: InvitationSerializer,
            400: inline_serializer(
                name="InvitationDeclineExpiredResponse",
                fields={"detail": serializers.CharField()},
            ),
        },
    )
    def post(self, request, token):
        invitation, expired = respond_to_invitation(
            token=token,
            user=request.user,
            accepted=False,
        )

        if expired:
            return Response(
                {"detail": "This invitation has expired."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            InvitationSerializer(invitation).data,
            status=status.HTTP_200_OK,
        )
