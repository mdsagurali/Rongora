from celery import shared_task

from apps.wallet.services import (
    generate_vendor_statements_for_period,
    get_previous_statement_period,
)


@shared_task(
    name="apps.wallet.tasks.generate_monthly_vendor_statements_task",
    ignore_result=False,
)
def generate_monthly_vendor_statements_task():
    """
    Generate statements for the previous Bangladesh calendar month.
    """
    period_start, period_end = get_previous_statement_period()

    return generate_vendor_statements_for_period(
        period_start=period_start,
        period_end=period_end,
    )
