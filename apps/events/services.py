from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.notifications.models import Notification
from .email_service import deliver_invitation_email
from .models import Event, Invitation

User = get_user_model()


def validate_event_data(attrs, instance=None):
    event_date = attrs.get(
        "event_date",
        instance.event_date if instance else None,
    )
    order_deadline = attrs.get(
        "order_deadline",
        instance.order_deadline if instance else None,
    )

    errors = {}

    if event_date and event_date < timezone.localdate():
        errors["event_date"] = "Event date cannot be in the past."

    if order_deadline and order_deadline <= timezone.now():
        errors["order_deadline"] = "Order deadline must be in the future."

    if event_date and order_deadline:
        if order_deadline.date() > event_date:
            errors["order_deadline"] = (
                "Order deadline cannot be after the event date."
            )

    if errors:
        raise ValidationError(errors)


def create_event(*, organizer, validated_data):
    return Event.objects.create(
        organizer=organizer,
        **validated_data,
    )


def update_event(*, event, validated_data):
    for field, value in validated_data.items():
        setattr(event, field, value)

    event.save()
    return event


def create_invitation(*, event, email):
    email = email.strip().lower()

    if not event.is_active:
        raise ValidationError(
            {"event": "Invitations are disabled for inactive events."}
        )

    if event.order_deadline <= timezone.now():
        raise ValidationError(
            {"event": "The invitation deadline has passed."}
        )

    invited_user = User.objects.filter(email__iexact=email).first()

    try:
        with transaction.atomic():
            invitation = Invitation.objects.create(
                event=event,
                email=email,
                invited_user=invited_user,
            )

            if invited_user:
                Notification.objects.create(
                    user=invited_user,
                    notification_type=Notification.NotificationType.SYSTEM,
                    title="Event invitation",
                    message=f"You have been invited to {event.title}.",
                )

            transaction.on_commit(
                lambda invitation_id=invitation.pk: (
                    deliver_invitation_email(invitation_id)
                )
            )

    except IntegrityError:
        raise ValidationError(
            {"email": "This email has already been invited to this event."}
        )

    return invitation


def respond_to_invitation(*, token, user, accepted):
    expired = False

    with transaction.atomic():
        try:
            invitation = (
                Invitation.objects.select_for_update()
                .select_related("event")
                .get(token=token)
            )
        except Invitation.DoesNotExist:
            raise ValidationError(
                {"token": "Invitation not found."}
            )

        if user.email.strip().lower() != invitation.email.lower():
            raise PermissionDenied(
                "This invitation belongs to another email address."
            )

        if invitation.status != Invitation.Status.PENDING:
            raise ValidationError(
                {"status": "This invitation has already been responded to."}
            )

        if (
            not invitation.event.is_active
            or invitation.event.order_deadline <= timezone.now()
        ):
            invitation.status = Invitation.Status.EXPIRED
            invitation.save(update_fields=["status", "updated_at"])
            expired = True
        else:
            invitation.invited_user = user
            invitation.status = (
                Invitation.Status.ACCEPTED
                if accepted
                else Invitation.Status.DECLINED
            )

            if accepted:
                invitation.accepted_at = timezone.now()

            invitation.save(
                update_fields=[
                    "invited_user",
                    "status",
                    "accepted_at",
                    "updated_at",
                ]
            )

    return invitation, expired
