from django.core.management.base import BaseCommand

from apps.payments.services import release_expired_reservations


class Command(BaseCommand):
    help = "Release expired stock reservations."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Count expired reservations without releasing them.",
        )

    def handle(self, *args, **options):
        if options["dry_run"]:
            released = release_expired_reservations(dry_run=True)
        else:
            released = release_expired_reservations()

        if options["dry_run"]:
            self.stdout.write(
                self.style.WARNING(
                    f"DRY RUN: {released} expired reservations found; "
                    "none were released."
                )
            )
            return

        self.stdout.write(
            self.style.SUCCESS(
                f"Expired reservations released: {released}"
            )
        )
