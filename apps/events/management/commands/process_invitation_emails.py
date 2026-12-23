
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from apps.events.email_service import (
    MAX_EMAIL_ATTEMPTS,
    deliver_invitation_email,
)
from apps.events.models import Invitation


class Command(BaseCommand):
    help = "Process pending and failed invitation emails."

    def handle(self, *args, **options):
        now = timezone.now()

        # Recover stale sending records after an interrupted process.
        Invitation.objects.filter(
            email_status=Invitation.EmailStatus.SENDING,
            updated_at__lt=now - timedelta(minutes=15),
        ).update(
            email_status=Invitation.EmailStatus.FAILED,
            email_next_attempt_at=now,
            email_last_error="Recovered stale sending attempt.",
        )

        due = Invitation.objects.filter(
            email_attempts__lt=MAX_EMAIL_ATTEMPTS,
        ).filter(
            Q(email_status=Invitation.EmailStatus.PENDING)
            | Q(
                email_status=Invitation.EmailStatus.FAILED,
                email_next_attempt_at__lte=now,
            )
        ).order_by("created_at")

        processed = 0
        sent = 0
        failed = 0

        for invitation_id in due.values_list("pk", flat=True)[:500]:
            result = deliver_invitation_email(invitation_id)
            processed += 1

            if result["status"] == "sent":
                sent += 1
            elif result["status"] == "failed":
                failed += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Processed: {processed}, "
                f"Sent: {sent}, Failed: {failed}"
            )
        )
