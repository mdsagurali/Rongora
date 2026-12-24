from django.core.management.base import BaseCommand

from apps.payments.services import release_expired_reservations


class Command(BaseCommand):
    help = "Release expired stock reservations."

    def handle(self, *args, **options):
        released = release_expired_reservations()

        self.stdout.write(
            self.style.SUCCESS(
                f"Expired reservations released: {released}"
            )
        )
