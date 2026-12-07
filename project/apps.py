# project/apps.py

from django.apps import AppConfig


class ProjectConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "project"

    def ready(self):
        """Initialize database optimizations"""
        self._init_sqlite_optimizations()

    def _init_sqlite_optimizations(self):
        """Enable SQLite performance optimizations"""
        try:
            from django.db import connection

            with connection.cursor() as cursor:
                # Enable WAL mode (Write-Ahead Logging)
                cursor.execute("PRAGMA journal_mode=WAL;")
                result = cursor.fetchone()
                import sys

                sys.stdout.write(f"✓ WAL Mode: {result[0]}\n")

                # Optimize for concurrent access
                cursor.execute("PRAGMA synchronous=NORMAL;")
                cursor.execute("PRAGMA cache_size=-64000;")  # 64MB cache
                cursor.execute("PRAGMA foreign_keys=ON;")
                sys.stdout.write("✓ SQLite optimizations applied\n")
        except Exception as e:
            sys.stdout.write(f"⚠️  Could not apply SQLite optimizations: {e}\n")
