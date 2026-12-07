from django.core.management.base import BaseCommand
from django.db import connection


class Command(BaseCommand):
    help = "Perform SQLite maintenance tasks"

    def add_arguments(self, parser):
        parser.add_argument(
            "--vacuum", action="store_true", help="Run VACUUM to defragment"
        )
        parser.add_argument(
            "--analyze", action="store_true", help="Run ANALYZE to update stats"
        )
        parser.add_argument(
            "--check", action="store_true", help="Check database integrity"
        )

    def handle(self, *args, **options):
        with connection.cursor() as cursor:
            if options["vacuum"]:
                self.stdout.write("Running VACUUM...")
                cursor.execute("VACUUM;")
                self.stdout.write(self.style.SUCCESS("✓ Done"))

            if options["analyze"]:
                self.stdout.write("Running ANALYZE...")
                cursor.execute("ANALYZE;")
                self.stdout.write(self.style.SUCCESS("✓ Done"))

            if options["check"]:
                self.stdout.write("Checking integrity...")
                cursor.execute("PRAGMA integrity_check;")
                result = cursor.fetchone()
                self.stdout.write(f"Result: {result}")
