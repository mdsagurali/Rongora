from rest_framework import serializers
from drf_spectacular.utils import extend_schema_serializer
from .models import ChatSession, ChatMessage


class ChatRequestSerializer(serializers.Serializer):
    message = serializers.CharField(
        min_length=1,
        max_length=2000,
        trim_whitespace=True,
    )
    session_id = serializers.IntegerField(required=False, min_value=1)


@extend_schema_serializer(component_name="AssistantChatMessage")
class ChatMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChatMessage
        fields = ["id", "role", "content", "created_at"]
        read_only_fields = fields


class ChatSessionSerializer(serializers.ModelSerializer):
    messages = ChatMessageSerializer(many=True, read_only=True)

    class Meta:
        model = ChatSession
        fields = ["id", "title", "is_active", "created_at", "updated_at", "messages"]
        read_only_fields = fields
