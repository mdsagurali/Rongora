from celery import shared_task

from apps.payments.services import release_expired_reservations


@shared_task(
    name="apps.payments.tasks.release_expired_stock_reservations_task",
    ignore_result=False,
)
def release_expired_stock_reservations_task():
    """Release inventory held by expired checkout reservations."""
    released_count = release_expired_reservations()
    return {"released_count": released_count}
