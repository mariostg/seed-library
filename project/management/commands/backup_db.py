import shutil
from datetime import datetime
from pathlib import Path

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Backup SQLite database"

    def handle(self, *args, **options):
        from django.conf import settings

        db_path = settings.DATABASES["default"]["NAME"]
        backup_dir = Path(settings.BASE_DIR) / "backups"
        backup_dir.mkdir(exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = backup_dir / f"db.sqlite3.{timestamp}.bak"

        shutil.copy2(db_path, backup_path)

        self.stdout.write(self.style.SUCCESS(f"✓ Backup created: {backup_path}"))

        # Keep only last 7 backups
        backups = sorted(backup_dir.glob("db.sqlite3.*.bak"))
        for old_backup in backups[:-7]:
            old_backup.unlink()
