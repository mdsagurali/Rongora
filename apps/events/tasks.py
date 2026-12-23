
from celery import shared_task

from .email_service import deliver_invitation_email


@shared_task(
    name="apps.events.tasks.send_invitation_email",
    ignore_result=True,
)
def send_invitation_email(invitation_id):
    return deliver_invitation_email(invitation_id)
