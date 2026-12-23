from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from django.utils import timezone

from .models import ChatSession, AssistantUsage
from .serializers import ChatRequestSerializer, ChatSessionSerializer
from .services import send_message


class AssistantChatAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=ChatRequestSerializer,
        responses={
            200: inline_serializer(
                name="AssistantChatResponse",
                fields={
                    "session_id": serializers.IntegerField(),
                    "answer": serializers.CharField(),
                },
            ),
        },
    )

    def post(self, request):
        serializer = ChatRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        session_id = serializer.validated_data.get("session_id")

        if session_id:
            session = generics.get_object_or_404(
                ChatSession,
                pk=session_id,
                user=request.user,
                is_active=True,
            )
        else:
            session = ChatSession(user=request.user)

        answer = send_message(
            user=request.user,
            session=session,
            message=serializer.validated_data["message"],
        )

        if not session.pk:
            session.save()

        return Response(
            {
                "session_id": session.id,
                "answer": answer,
            },
            status=status.HTTP_200_OK,
        )


class AssistantSessionListAPIView(generics.ListAPIView):
    serializer_class = ChatSessionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return ChatSession.objects.filter(
            user=self.request.user,
            is_active=True,
        ).prefetch_related("messages")


class AssistantSessionDetailAPIView(generics.RetrieveAPIView):
    serializer_class = ChatSessionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return ChatSession.objects.filter(
            user=self.request.user,
        ).prefetch_related("messages")


class AssistantUsageAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={
            200: inline_serializer(
                name="AssistantUsageResponse",
                fields={
                    "daily_limit": serializers.IntegerField(),
                    "used": serializers.IntegerField(),
                    "remaining": serializers.IntegerField(),
                },
            ),
        },
    )

    def get(self, request):
        usage = AssistantUsage.objects.filter(
            user=request.user,
            usage_date=timezone.localdate(),
        ).first()

        used = usage.request_count if usage else 0

        from .services import DAILY_REQUEST_LIMIT

        return Response({
            "daily_limit": DAILY_REQUEST_LIMIT,
            "used": used,
            "remaining": max(DAILY_REQUEST_LIMIT - used, 0),
        })
