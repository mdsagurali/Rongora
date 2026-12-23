
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import Invitation


MAX_EMAIL_ATTEMPTS = 5
RETRY_DELAYS_MINUTES = [1, 5, 15, 60, 180]


def deliver_invitation_email(invitation_id):
    now = timezone.now()

    with transaction.atomic():
        invitation = (
            Invitation.objects.select_for_update()
            .select_related("event")
            .filter(pk=invitation_id)
            .first()
        )

        if not invitation:
            return {"status": "not_found"}

        if invitation.email_status == Invitation.EmailStatus.SENT:
            return {"status": "already_sent"}

        if invitation.email_status == Invitation.EmailStatus.SENDING:
            return {"status": "already_sending"}

        if invitation.email_attempts >= MAX_EMAIL_ATTEMPTS:
            return {"status": "max_attempts_reached"}

        if (
            invitation.email_next_attempt_at
            and invitation.email_next_attempt_at > now
        ):
            return {"status": "not_due"}

        invitation.email_status = Invitation.EmailStatus.SENDING
        invitation.email_attempts += 1
        invitation.email_last_error = ""
        invitation.save(update_fields=[
            "email_status",
            "email_attempts",
            "email_last_error",
            "updated_at",
        ])

        event = invitation.event
        token = str(invitation.token)
        recipient = invitation.email

    accept_url = (
        f"{settings.RONGORA_API_BASE_URL}"
        f"/api/events/invitations/{token}/accept/"
    )
    decline_url = (
        f"{settings.RONGORA_API_BASE_URL}"
        f"/api/events/invitations/{token}/decline/"
    )

    message = (
        f"You have been invited to {event.title}.\n\n"
        f"Invitation token: {token}\n\n"
        f"Accept invitation (POST): {accept_url}\n"
        f"Decline invitation (POST): {decline_url}\n\n"
        "Log in using the invited email address and send an "
        "authenticated POST request to the appropriate endpoint.\n"
    )

    try:
        sent = send_mail(
            subject=f"You're invited to {event.title}",
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[recipient],
            fail_silently=False,
        )

        if sent != 1:
            raise RuntimeError("Email backend did not confirm delivery.")

    except Exception as exc:
        with transaction.atomic():
            invitation = Invitation.objects.select_for_update().get(
                pk=invitation_id
            )
            invitation.email_status = Invitation.EmailStatus.FAILED
            invitation.email_last_error = str(exc)[:2000]

            if invitation.email_attempts < MAX_EMAIL_ATTEMPTS:
                delay = RETRY_DELAYS_MINUTES[
                    min(invitation.email_attempts - 1,
                        len(RETRY_DELAYS_MINUTES) - 1)
                ]
                invitation.email_next_attempt_at = (
                    timezone.now() + timedelta(minutes=delay)
                )
            else:
                invitation.email_next_attempt_at = None

            invitation.save(update_fields=[
                "email_status",
                "email_last_error",
                "email_next_attempt_at",
                "updated_at",
            ])

        return {"status": "failed", "error": str(exc)}

    Invitation.objects.filter(pk=invitation_id).update(
        email_status=Invitation.EmailStatus.SENT,
        email_sent_at=timezone.now(),
        email_next_attempt_at=None,
        email_last_error="",
    )

    return {"status": "sent"}
