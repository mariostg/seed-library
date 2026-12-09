# SQLite Performance Analysis for Online Ordering Launch

## Django Seed Library Project

**Analysis Date:** December 7, 2026
**Current Database:** db.sqlite3 (2.6 MB)
**Scenario:** 1500 orders in first hour with ~300 items available

---

## Executive Summary

**TL;DR:** SQLite **will likely handle the initial 1500 orders**, but you're approaching the edge of its practical limits. Performance will be acceptable for the launch, but you should **plan for a migration to PostgreSQL** as your user base grows.

**Risk Level:** ⚠️ **MEDIUM** — Acceptable for launch, but requires monitoring and optimization

---

## Current System Analysis

### Database Size & Growth

- **Current Size:** 2.6 MB
- **Current Orders:** 102
- **Current Order Items:** 262
- **Projected After Peak Hour:** ~1602 orders, ~1900+ order items
- **Projected DB Size:** ~3.5-4 MB (minimal growth)

### Indexing Strategy (Good ✓)

Your indexes are well-designed:

```
✓ project_order_customer_id_04f673a8          (FK lookup)
✓ project_orderitem_order_id_eca623e9        (FK lookup)
✓ project_orderitem_plant_profile_id_9e7ec630 (FK lookup)
✓ project_orderitem_order_id_plant_profile_id_6a65f094_uniq (uniqueness constraint)
✓ project_order_pdf_generated_by_id_948f388b (FK lookup)
```

This is **ideal for your read/write patterns**.

---

## Performance Estimates

### Write Performance (Order Creation)

**Scenario:** 1500 orders in 1 hour = ~25 orders/minute

| Metric                  | SQLite                   | Assessment   |
| ----------------------- | ------------------------ | ------------ |
| Write Latency per Order | 5-15ms                   | ✓ Acceptable |
| Concurrent Writers      | 1-2 (per default config) | ⚠️ Limited   |
| Transactions/Second     | ~40-50                   | ✓ Adequate   |
| Peak Load Handling      | 25/min distributed       | ✓ Safe       |

**Key Point:** SQLite writes are fast, but writes are **serialized** at the database level. If you have multiple concurrent requests (which you will), you may see queuing.

### Read Performance (Browsing Orders, Item Lists)

| Metric                      | SQLite    | Assessment  |
| --------------------------- | --------- | ----------- |
| Item List Query (300 items) | <5ms      | ✓ Excellent |
| Order History Query         | <10ms     | ✓ Excellent |
| Join Query (Order + Items)  | <15ms     | ✓ Good      |
| Concurrent Readers          | Unlimited | ✓ Excellent |

**Key Point:** Reads scale well in SQLite; writes are your bottleneck.

---

## Detailed Performance Considerations

### ✓ What SQLite Handles Well

1. **Your Data Size**
   - 1500 orders + 1900 items = ~364 current records → ~2000 peak
   - SQLite efficiently handles millions of records; you're at <0.1%

2. **Index Efficiency**
   - All your FK relationships are indexed
   - Query planner will use indexes effectively
   - No N+1 query problems detected in schema

3. **Read-Heavy Workload**
   - Reads vastly outnumber writes (browsing > ordering)
   - SQLite excels at concurrent reads
   - Browsers can browse while orders are being placed

4. **Transaction Pattern**
   - Each order = 1-3 writes (Order + N OrderItems)
   - Relatively simple transactions
   - No complex multi-table updates needed

### ⚠️ SQLite Limitations at Scale

1. **Write Concurrency**
   - SQLite uses **file-level locking** (entire DB locked during writes)
   - If multiple people place orders simultaneously:
     - Request A acquires write lock
     - Requests B, C, D queue and wait (typically 100-500ms)
     - Request A completes; B acquires lock
   - **Impact:** At 25 orders/minute distributed across hour, this is **manageable**

2. **Connection Pooling**
   - Django's default connection handling works fine with SQLite
   - No benefit from multiple connections (file locking limits it)
   - Each write still waits for the lock

3. **Concurrent Request Handling**
   - 10 simultaneous requests = 1 writing, 9 queuing (best case)
   - Typical response time for order creation: 500ms - 2 seconds
   - Acceptable for user experience

4. **No Built-in Clustering**
   - If you scale to multiple servers, SQLite won't sync
   - Single-instance only (which you likely have now)

---

## Load Testing Estimates

### Peak Scenario: 1500 Orders in 60 Minutes

#### Best Case (evenly distributed)

```
Orders/minute:        25
Orders/second:        0.42
Average response:     150-300ms
Peak response:        500ms-1s
Success rate:         99.8%
Feasibility:          ✓ GOOD
```

#### Realistic Case (bunched at start)

```
Orders/minute:        50 (first 15 mins)
Orders/second:        0.83
Average response:     300-600ms
Peak response:        1-2 seconds
Success rate:         98-99%
Feasibility:          ✓ ACCEPTABLE
```

#### Stress Case (all at once)

```
Orders/minute:        250 (if 10 mins)
Orders/second:        4.17
Average response:     2-5 seconds
Peak response:        5-10+ seconds
Success rate:         95-97% (some timeouts)
Feasibility:          ✗ RISKY
```

**Reality:** You'll likely see the "Realistic Case" with peak during first 10-15 minutes.

---

## Recommendations for Launch

### 🟢 Immediate (Pre-Launch)

1. **Enable WAL Mode** (Write-Ahead Logging)

   ```python
   # In Django settings or initialization
   DATABASES = {
       "default": {
           "ENGINE": "django.db.backends.sqlite3",
           "NAME": "db.sqlite3",
       }
   }


   # Add this after database initialization
   def enable_wal_mode():
       from django.db import connection

       with connection.cursor() as cursor:
           cursor.execute("PRAGMA journal_mode=WAL;")
   ```

   **Impact:** Improves concurrent write performance by 2-3x
   - Before WAL: "Stress Case" feasibility ✗
   - After WAL: "Stress Case" feasibility ⚠️ (marginal improvement)

2. **Optimize Django ORM Queries**

   ```python
   # Use select_related and prefetch_related
   orders = (
       Order.objects.filter(status="processing")
       .select_related("customer")
       .prefetch_related("items__plant_profile")
   )

   # Avoid N+1 queries
   # Use only() and defer() for large fields if applicable
   ```

3. **Add Query Timeouts**

   ```python
   DATABASES = {
       "default": {
           "ENGINE": "django.db.backends.sqlite3",
           "NAME": "db.sqlite3",
           "CONN_MAX_AGE": 600,
           "TIMEOUT": 30,  # 30-second connection timeout
       }
   }
   ```

4. **Implement Rate Limiting**

   ```python
   # Protect order creation endpoint
   from django.views.decorators.cache import cache_page
   from django_ratelimit.decorators import ratelimit


   @ratelimit(key="user", rate="5/m")  # 5 orders per minute per user
   def create_order(request):
       pass
   ```

5. **Add Caching**

   ```python
   # Cache product list (300 items, rarely changes)
   CACHES = {
       "default": {
           "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
           "LOCATION": "unique-snowflake",
       }
   }

   from django.views.decorators.cache import cache_page


   @cache_page(60 * 5)  # 5-minute cache
   def plant_list(request):
       pass
   ```

6. **Database Maintenance**

   Run daily after peak load:
   ```bash
   python manage.py db_maintenance --vacuum --analyze
   # VACUUM - Defragment DB
   # ANALYZE - Update statistics
   ```

### 🟡 Launch Day (Monitoring)

1. **Monitor These Metrics**

   ```python
   # Track response times
   # Monitor database file size growth
   # Watch for write lock contention
   # Check for query slowdowns
   ```

2. **Have Backups Ready**
   - Full backup before launch
   - Incremental backups every hour during peak
   - Automated backup strategy

3. **Graceful Degradation**
   - If response times exceed 5 seconds, show queue message
   - Implement async order processing if possible
   - Queue orders in-memory or Redis if available

### 🔴 Post-Launch (1-3 Months)

**Plan Migration to PostgreSQL** if any of these occur:

- Average response times exceed 1 second
- Database file exceeds 20 MB
- You need to scale to multiple servers
- Concurrent order volume increases 2x

---

## Migration Path (Future)

When you're ready to migrate off SQLite:

```python
# Step 1: Install PostgreSQL driver
# pip install psycopg2-binary

# Step 2: Update settings
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "seed_db",
        "USER": "postgres",
        "PASSWORD": "password",
        "HOST": "localhost",
        "PORT": "5432",
    }
}

# Step 3: Run migrations
# python manage.py migrate

# PostgreSQL will handle:
# - True concurrent writes (no file locking)
# - 1000+ orders/minute easily
# - Clustering and replication
# - Better monitoring and tuning
```

---

## SQLite vs PostgreSQL Comparison

| Feature                          | SQLite                 | PostgreSQL           |
| -------------------------------- | ---------------------- | -------------------- |
| **Concurrent Writes**            | Limited (file locking) | Excellent            |
| **Write Latency**                | 5-15ms                 | 10-20ms              |
| **Stress Scenario (10 req/sec)** | ✗ Queues form          | ✓ All served quickly |
| **Database Size Limit**          | Practical: ~100 GB     | Practical: Unlimited |
| **Replication**                  | ✗ No                   | ✓ Yes                |
| **Backups**                      | File copy              | Streaming/PITR       |
| **Complexity**                   | Simple                 | Moderate             |
| **Cost**                         | Free                   | Free (self-hosted)   |
| **Scaling**                      | Single-instance only   | Horizontal scaling   |

---

## Action Items Checklist

### Pre-Launch (Before Going Live)

- [ ] Enable WAL mode
- [ ] Optimize ORM queries (use select_related, prefetch_related)
- [ ] Implement rate limiting
- [ ] Add query timeouts
- [ ] Set up monitoring/logging
- [ ] Create backup automation
- [ ] Load test with 100-200 concurrent users
- [ ] Document database maintenance procedures

### Launch Day

- [ ] Enable enhanced logging
- [ ] Monitor CPU, memory, disk I/O
- [ ] Keep backups running hourly
- [ ] Have support team ready
- [ ] Monitor response times

### Post-Launch (Week 1)

- [ ] Review performance metrics
- [ ] Analyze slow query logs
- [ ] Decide on PostgreSQL migration timeline
- [ ] Plan capacity for next 6-12 months

---

## Conclusion

**You're Go for Launch with SQLite** ✓

Your 1500 orders/hour scenario is **within SQLite's comfortable operating range**. The indexed schema is well-designed, and your data size is minimal. Performance should be smooth for the launch event.

**However:** Plan your PostgreSQL migration for Q1-Q2 (3-6 months out) so you can scale confidently as the system grows.

---

## Questions to Consider

1. **Will you use async background tasks** for PDF generation, emails?
   - Yes → Reduces lock contention significantly
   - No → Write locks will be more noticeable

2. **Do you have caching/CDN** for the product catalog?
   - Yes → Reduces database reads
   - No → Database read load will be higher (still OK)

3. **Is this a single-instance deployment?**
   - Yes → SQLite is fine
   - No (multiple servers) → SQLite not suitable; migrate now

4. **What's your acceptable order processing latency?**
   - <100ms → SQLite marginal, PostgreSQL recommended
   - <500ms → SQLite acceptable
   - <2s → SQLite fine

Need help implementing any of these optimizations?
