import calendar
from datetime import date, datetime

from django.core.management.base import BaseCommand, CommandError

from apps.wallet.services import (
    generate_vendor_statements_for_period,
    get_previous_statement_period,
)


class Command(BaseCommand):
    help = (
        "Generate monthly statements for approved and KYC-verified vendors."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--month",
            type=str,
            help="Target calendar month in YYYY-MM format. Defaults to previous month.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Count eligible vendors without creating statements.",
        )

    def handle(self, *args, **options):
        month = options.get("month")

        if month:
            try:
                parsed = datetime.strptime(month, "%Y-%m").date()
            except ValueError as exc:
                raise CommandError(
                    "Invalid month. Use YYYY-MM, for example 2026-11."
                ) from exc

            if parsed.strftime("%Y-%m") != month:
                raise CommandError(
                    "Invalid month. Use YYYY-MM, for example 2026-11."
                )

            period_start = parsed.replace(day=1)
            last_day = calendar.monthrange(
                parsed.year,
                parsed.month,
            )[1]
            period_end = date(parsed.year, parsed.month, last_day)
        else:
            period_start, period_end = get_previous_statement_period()

        result = generate_vendor_statements_for_period(
            period_start=period_start,
            period_end=period_end,
            dry_run=options["dry_run"],
        )

        self.stdout.write(
            f"Statement period: {period_start} to {period_end}"
        )
        self.stdout.write(
            f"Eligible vendors: {result['eligible']}"
        )

        if result["dry_run"]:
            self.stdout.write(
                self.style.WARNING(
                    "DRY RUN: no statements were created."
                )
            )
            return

        self.stdout.write(
            self.style.SUCCESS(
                f"Created: {result['created']}; "
                f"already existed: {result['existing']}; "
                f"failed: {result['failed']}."
            )
        )

        for error in result["errors"]:
            self.stderr.write(
                self.style.ERROR(
                    f"Vendor #{error['vendor_id']} "
                    f"({error['business_name']}): {error['error']}"
                )
            )
