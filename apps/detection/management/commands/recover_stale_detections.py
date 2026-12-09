"""Management command to recover interrupted face detection jobs."""

from django.core.management.base import BaseCommand

from apps.detection.services import recover_stale_detections


class Command(BaseCommand):
    help = "Reset stale PROCESSING face detection jobs back to PENDING."

    def add_arguments(self, parser):
        parser.add_argument("--minutes", type=int, default=None)

    def handle(self, *args, **options):
        count = recover_stale_detections(stale_minutes=options["minutes"])
        self.stdout.write(self.style.SUCCESS(f"Recovered {count} stale detection job(s)."))
