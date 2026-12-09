# SQLite Launch Optimizations - Advanced Features

**Note:** For the main implementation steps (Steps 1-6), see [QUICK_START.md](./QUICK_START.md)

This document covers **advanced optimization strategies** beyond the core 30-minute setup.

---

## Advanced Step 1: Database Maintenance Commands

Create automated maintenance tasks to keep your database optimized during and after launch.

**File:** Create `project/management/commands/db_maintenance.py`

```python
from django.core.management.base import BaseCommand
from django.db import connection


class Command(BaseCommand):
    help = "Perform SQLite maintenance tasks"

    def add_arguments(self, parser):
        parser.add_argument(
            "--vacuum",
            action="store_true",
            help="Run VACUUM to defragment database",
        )
        parser.add_argument(
            "--analyze",
            action="store_true",
            help="Run ANALYZE to update statistics",
        )
        parser.add_argument(
            "--check",
            action="store_true",
            help="Check database integrity",
        )

    def handle(self, *args, **options):
        with connection.cursor() as cursor:
            if options["vacuum"]:
                self.stdout.write("Running VACUUM...")
                cursor.execute("VACUUM;")
                self.stdout.write(self.style.SUCCESS("Done"))

            if options["analyze"]:
                self.stdout.write("Running ANALYZE...")
                cursor.execute("ANALYZE;")
                self.stdout.write(self.style.SUCCESS("Done"))

            if options["check"]:
                self.stdout.write("Checking integrity...")
                cursor.execute("PRAGMA integrity_check;")
                result = cursor.fetchone()
                self.stdout.write(f"Result: {result}")
```

**Usage:**

```bash
python manage.py db_maintenance --vacuum --analyze
```

**Add to Cron (runs daily):**

```bash
# crontab -e
0 2 * * * cd /path/to/project && python manage.py db_maintenance --vacuum --analyze
```

**When to use:**
- After 1500+ orders (once per day)
- If database file grows > 5 MB
- If performance degrades noticeably

---

## Advanced Step 2: Automated Backup Strategy

Implement automatic database backups before, during, and after peak load.

**File:** Create `project/management/commands/backup_db.py`

```python
import shutil
from pathlib import Path
from datetime import datetime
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

        self.stdout.write(self.style.SUCCESS(f"Backup created: {backup_path}"))

        # Keep only last 7 backups
        backups = sorted(backup_dir.glob("db.sqlite3.*.bak"))
        for old_backup in backups[:-7]:
            old_backup.unlink()
            self.stdout.write(f"Deleted old backup: {old_backup.name}")
```

**Usage:**

```bash
python manage.py backup_db
```

**Backup Schedule:**

```bash
# During launch (every hour):
0 * * * * cd /path/to/project && python manage.py backup_db

# After launch (once daily):
0 2 * * * cd /path/to/project && python manage.py backup_db
```

**Backup locations:**
- Keep backups in `/backups/` directory (not in source control)
- Each backup is timestamped: `db.sqlite3.20261207_120000.bak`
- Automatically deletes backups older than 7 days

**Restoration (if needed):**

```bash
# Stop your application
# Find backup file
ls -lh backups/

# Restore from backup
cp backups/db.sqlite3.20261207_120000.bak db.sqlite3

# Restart application
```

---

## Advanced Step 3: Comprehensive Monitoring Dashboard

Track database performance metrics in real-time.

**File:** Create `project/management/commands/db_stats.py`

```python
import os
from django.core.management.base import BaseCommand
from django.db import connection
from pathlib import Path


class Command(BaseCommand):
    help = "Display database statistics"

    def handle(self, *args, **options):
        from django.conf import settings

        db_path = settings.DATABASES["default"]["NAME"]
        db_size = os.path.getsize(db_path) / (1024 * 1024)  # MB

        with connection.cursor() as cursor:
            # Get table sizes
            cursor.execute(
                """
                SELECT name, COUNT(*) as row_count
                FROM sqlite_master
                WHERE type='table' AND name NOT LIKE 'sqlite_%'
                GROUP BY name
                ORDER BY name
            """
            )
            tables = cursor.fetchall()

        self.stdout.write(self.style.SUCCESS("\n📊 Database Statistics"))
        self.stdout.write("=" * 50)
        self.stdout.write(f"Database File Size: {db_size:.2f} MB")
        self.stdout.write(f"\nTable Row Counts:")

        for table, count in tables:
            self.stdout.write(f"  {table}: {count:,} rows")

        # Warn if getting large
        if db_size > 10:
            self.stdout.write(
                self.style.WARNING(
                    f"\n⚠️  Database approaching 10 MB. "
                    "Consider PostgreSQL migration."
                )
            )
```

**Usage:**

```bash
# Check database stats
python manage.py db_stats

# Output example:
# 📊 Database Statistics
# ==================================================
# Database File Size: 2.45 MB
#
# Table Row Counts:
#   orders: 1,523 rows
#   order_items: 15,230 rows
#   plant_profiles: 300 rows
#   customers: 1,200 rows
```

**When to check:**
- Immediately before launch
- During peak hour (every 15 minutes)
- After peak hour (hourly)
- Daily for first 2 weeks

---

## Advanced Step 4: Rate Limiting (Optional)

Protect your server from too many concurrent orders.

**Option A: Per-user rate limiting**

```python
# File: project/views.py
from django_ratelimit.decorators import ratelimit


@ratelimit(key="user", rate="10/h")  # 10 orders per hour per user
def create_order(request):
    # Your order creation logic
    pass
```

**Option B: Manual rate limiting (no external dependencies)**

```python
# File: project/views.py
from django.core.cache import cache
from django.http import HttpResponse


def order_rate_limit_check(request):
    user_key = f"orders_{request.user.id}"
    attempts = cache.get(user_key, 0)

    if attempts >= 5:
        return HttpResponse("Too many orders. Please wait.", status=429)

    cache.set(user_key, attempts + 1, 3600)  # Reset every hour
    return None


# Use in view:
def create_order(request):
    rate_limit = order_rate_limit_check(request)
    if rate_limit:
        return rate_limit
    # ... rest of logic
```

**When to implement:**
- Only if you're seeing abuse (many duplicate orders from same user)
- Not necessary for 1500 orders/hour scenario
- Can add post-launch if needed

---

## Advanced Step 5: Pre-Launch Checklist

Comprehensive checklist before going live.

```bash
# 1. Enable WAL mode
python manage.py shell
>>> from django.db import connection
>>> with connection.cursor() as cursor:
...     cursor.execute('PRAGMA journal_mode=WAL;')
...     print(cursor.fetchone())
# Should print: ('wal',)

# 2. Run migrations
python manage.py migrate

# 3. Analyze current database
python manage.py db_stats

# 4. Test backup process
python manage.py backup_db

# 5. Run vacuum and analyze
python manage.py db_maintenance --vacuum --analyze

# 6. Create pre-launch backup
python manage.py backup_db

# 7. Verify settings
python manage.py shell
>>> from django.conf import settings
>>> print(f"TIMEOUT: {settings.DATABASES['default']['TIMEOUT']}")
>>> print(f"CONN_MAX_AGE: {settings.DATABASES['default']['CONN_MAX_AGE']}")
# Should print: TIMEOUT: 30, CONN_MAX_AGE: 600

# 8. Run all tests
python manage.py test

# 9. Load test with 50-100 concurrent users (optional)
# Use: Apache Bench, Locust, or siege
siege -b -f urls.txt -c 100 -r 1
```

---

## Advanced Step 6: Troubleshooting During Launch

**Problem: "database is locked" error**

```python
# Increase timeout in settings.py
DATABASES["default"]["TIMEOUT"] = 60  # Increase from 30


# Or reduce load with rate limiting
@ratelimit(key="user", rate="5/m")
def create_order(request):
    pass
```

**Problem: Slow order creation (>2 seconds)**

```bash
# 1. Verify WAL is enabled
python manage.py shell
>>> from django.db import connection
>>> with connection.cursor() as cursor:
...     cursor.execute('PRAGMA journal_mode;')
...     print(cursor.fetchone())  # Should print 'wal'

# 2. Check database size
python manage.py db_stats

# 3. Run maintenance if needed
python manage.py db_maintenance --vacuum --analyze
```

**Problem: Database file growing too fast**

```bash
# 1. Check what's consuming space
python manage.py db_stats

# 2. If orders table is very large, run maintenance
python manage.py db_maintenance --vacuum --analyze

# 3. If still growing > 5 MB/hour, consider PostgreSQL migration
```

**Problem: Can't restore from backup**

```bash
# 1. Stop your application
# 2. Verify backup file exists
ls -lh backups/

# 3. Check if backup is corrupted
sqlite3 backups/db.sqlite3.XXXXXX.bak "PRAGMA integrity_check;"

# 4. If corrupted, use older backup
cp backups/db.sqlite3.20261206_120000.bak db.sqlite3

# 5. Restart application and verify
```

---

## Advanced Step 7: Post-Launch Review (1-2 weeks after)

After the launch rush, evaluate performance:

```bash
# Check if performance targets were met
python manage.py db_stats

# Review metrics:
# - Database size (should be < 20 MB)
# - Response times (should be < 1 second average)
# - Error rates (should be near 0%)

# If any metric is concerning:
# - Run maintenance: python manage.py db_maintenance --vacuum --analyze
# - Review logs for slowest endpoints
# - Start planning PostgreSQL migration if needed
```

---

## Migration to PostgreSQL (Post-Launch Planning)

If after 2 weeks you find:
- Database > 20 MB
- Average response times > 1 second
- Frequent "database is locked" errors

Then plan a PostgreSQL migration:

```bash
# 1. Set up PostgreSQL database
# 2. Configure Django to use PostgreSQL
# 3. Run migrations
# 4. Test with production data
# 5. Schedule migration during low-traffic window
# 6. Run final backup of SQLite
# 7. Migrate data
# 8. Update application settings
# 9. Monitor for issues
```

This is the **long-term scalability path** for handling 1500+ orders/hour.

---

## Summary

**Core Steps (from QUICK_START.md):**
- ✅ WAL Mode enabled
- ✅ Database settings optimized
- ✅ Caching configured
- ✅ Order creation batched
- ✅ Monitoring in place
- ✅ Pre-launch tested

**Advanced Steps (this document):**
- 📦 Automated backups scheduled
- 🔧 Maintenance commands ready
- 📊 Monitoring dashboard available
- 🛡️ Rate limiting optional
- 🔍 Troubleshooting playbook documented
- 🚀 PostgreSQL migration path planned

**You're ready for launch and beyond! 🎉**
