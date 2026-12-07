import os

from django.core.management.base import BaseCommand
from django.db import connection


class Command(BaseCommand):
    help = "Display database statistics"

    def handle(self, *args, **options):
        from django.conf import settings

        db_path = settings.DATABASES["default"]["NAME"]
        db_size = os.path.getsize(db_path) / (1024 * 1024)  # MB

        with connection.cursor() as cursor:
            # Get list of tables (excluding system tables)
            cursor.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type='table' AND name NOT LIKE 'sqlite_%'
                ORDER BY name
            """
            )
            table_names = cursor.fetchall()

            # Get row counts for each table
            tables = []
            for (table_name,) in table_names:
                cursor.execute(f"SELECT COUNT(*) FROM [{table_name}]")
                row_count = cursor.fetchone()[0]
                tables.append((table_name, row_count))

        self.stdout.write(self.style.SUCCESS("\n📊 Database Statistics"))
        self.stdout.write("=" * 50)
        self.stdout.write(f"Database File Size: {db_size:.2f} MB")
        self.stdout.write("\nTable Row Counts:")

        for table, count in tables:
            self.stdout.write(f"  {table}: {count:,} rows")

        if db_size > 10:
            self.stdout.write(
                self.style.WARNING("\n⚠️  Database > 10 MB. Consider PostgreSQL.")
            )
