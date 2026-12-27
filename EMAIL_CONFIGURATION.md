<!--
Email configuration and testing guide for the project.

This file documents the current implementation: emails are sent by Celery tasks
that are enqueued from `create_order_from_cart()` using `transaction.on_commit()`.
-->

# Email Configuration Guide

This guide explains how to configure email sending for order confirmations and donation thank you emails.

## Overview

The application sends two kinds of transactional emails related to orders:

- Order confirmation (when an order is placed)
- Donation thank-you (only if a donation amount > 0)

Notes about implementation (current codebase):

- Email sending is performed asynchronously by Celery tasks defined in `project/tasks.py`.
- Orders and their `OrderItem`s are created inside a database transaction; Celery tasks are enqueued using `transaction.on_commit(...)` to ensure tasks are scheduled only after the DB commit.

## Configuration

### 1. Required Settings in `main/settings.py`

Add or verify the following email-related settings (examples):

```python
# Email Configuration
EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = os.environ.get("EMAIL_HOST")  # e.g., 'smtp.gmail.com'

EMAIL_PORT = int(os.environ.get("EMAIL_PORT", 587))
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "true").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
EMAIL_USE_SSL = os.environ.get("EMAIL_USE_SSL", "false").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
# Note: EMAIL_USE_TLS and EMAIL_USE_SSL must not both be True.
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER")

EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", EMAIL_HOST_USER)
DEFAULT_BCC_EMAIL = os.environ.get("DEFAULT_BCC_EMAIL")

# Celery broker (Redis example)
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = os.environ.get(
    "CELERY_RESULT_BACKEND", "redis://localhost:6379/0"
)
CELERY_TASK_DEFAULT_QUEUE = os.environ.get("CELERY_TASK_DEFAULT_QUEUE", "celery")
```

### 2. Environment Variables (Recommended)

Store credentials in environment variables or a `.env` file (project uses python-dotenv):

```bash
EMAIL_HOST=smtp.gmail.com
EMAIL_PORT=587
EMAIL_USE_TLS=true
EMAIL_USE_SSL=false

EMAIL_HOST_USER=your-email@gmail.com
EMAIL_HOST_PASSWORD=your-app-specific-password
DEFAULT_FROM_EMAIL=noreply@example.com

DEFAULT_BCC_EMAIL=ops@example.com
CELERY_BROKER_URL=redis://localhost:6379/0
CELERY_RESULT_BACKEND=redis://localhost:6379/0
CELERY_TASK_DEFAULT_QUEUE=site_production
```

Use a different `CELERY_TASK_DEFAULT_QUEUE` for every installation that shares
a broker. Set the same value for that site's web processes, workers, and Celery
beat; use a different value for every other site. If unset, the queue remains
`celery` for backward compatibility, so sharing a broker with another
installation using the default queue is unsafe. Do not start workers with
`-Q celery` or other explicit queue options that bypass the intended queue.
Queue names separate routing, not access control; use broker access controls
or separate brokers when security isolation is required.

Common SMTP combinations:

- STARTTLS (most providers): `EMAIL_PORT=587`, `EMAIL_USE_TLS=true`, `EMAIL_USE_SSL=false`
- Implicit SSL: `EMAIL_PORT=465`, `EMAIL_USE_TLS=false`, `EMAIL_USE_SSL=true`

## How It Works (current implementation)

- The checkout code calls `create_order_from_cart()` in `project/utils.py`.
- `create_order_from_cart()` wraps creation of the `Order` and its `OrderItem` rows inside a `transaction.atomic()` block.

- After creating the order and items, it schedules Celery tasks using `transaction.on_commit(...)`:
  - `send_order_confirmation_task.delay(order.id)` — enqueues order confirmation email

- After a successful Stripe payment, the webhook queues `send_donation_thank_you_task`
  for an order donation or `send_donation_receipt_task` for a standalone donation.
  Both use the donation thank-you templates. The order task receives the payment ID
  so it can include the details of the payment that triggered it.

- The Celery tasks are defined in `project/tasks.py` and send emails by calling the helpers in `project/utils.py`.

This approach avoids the race condition of sending emails from Django `post_save` signals before related `OrderItem`s exist.

## Email Templates

Located in `project/templates/project/emails/`:

- `order_confirmation.html` (HTML)
- `order_confirmation.txt` (plain text)
- `donation_thank_you.html` (HTML)
- `donation_thank_you.txt` (plain text)

The donation templates include the amount and, when available, the currency and payment date.

## Testing

### Quick SMTP test

```bash
python manage.py shell
```

Then in the shell:

```python
from django.core.mail import send_mail

send_mail(
    "Test", "Test body", "from@example.com", ["to@example.com"], fail_silently=False
)
```

### Test order email path (without Celery worker)

You can call the helper directly to verify template rendering:

```python
from project.models import Order
from project.utils import send_order_confirmation_email

order = Order.objects.first()
send_order_confirmation_email(order)
```

### Test enqueueing with Celery

1. Ensure Redis is running and a Celery worker is started (see Async Email Sending below).
2. Place an order via the app or call `create_order_from_cart()` in a Django shell — the Celery tasks should be enqueued after commit and the worker will process them.

## Async Email Sending (Celery)

The project now uses Celery to send emails asynchronously. Minimal steps to run locally:

1. Install packages:

```bash
pip install celery redis
```

2. Start Redis (macOS example):

```bash
# Homebrew
brew install redis
brew services start redis
# or run in foreground
redis-server
```

3. Start a Celery worker from the project root (venv active):

```bash
celery -A main.celery worker --loglevel=info
```

4. Verify tasks are processed in the worker logs when orders are placed.

If you prefer not to run a worker, you can still test email rendering by calling the sending helpers directly (see Testing above).

## Troubleshooting

- Redis connection refused: ensure Redis is running and `CELERY_BROKER_URL` points to the correct host/port. Try `redis-cli ping` — expect `PONG`.
- Celery cannot import tasks: ensure `main/celery.py` exists and `main.__init__.py` exposes the app (`from .celery import app as celery_app`).

- `STARTTLS extension not supported` or `server did not reply to HELO greeting`:
  - Verify SMTP host/port/encryption mode match provider docs.
  - Check outbound SMTP ports are open from your deployed host (587/465 may be blocked by provider/firewall).
  - If local works but production fails, suspect network/provider restrictions in production before credentials.

- Emails not sent: check Django logs, Celery worker logs, and SMTP provider errors. Use console backend for local inspection.

### Tasks consumed by another site

If two installations use the same broker and queue, either site's worker can
consume the other's jobs using the wrong database and code. Check each worker's
journal for received tasks, failures, and `succeeded: False`, and verify its
working directory, broker, and queue. A successful Celery task returning
`False` is not proof that an email was sent. Missing orders and donations now
raise task errors with their IDs instead of returning `False`.

To isolate existing installations, schedule a maintenance window: pause task
producers (including web checkout and Celery beat) and stop the competing
workers gracefully. The old queue may contain jobs from multiple installations;
do not purge it or let a worker blindly process it. Investigate and reconcile
pending jobs by their origin before replaying or discarding them. Configure a
distinct queue name for each installation, deploy this configuration to its
web, worker, and beat processes, and restart those processes with matching
settings. Verify routing and send a controlled test order for each site.

Tasks already acknowledged by a wrong worker are not automatically recovered.
Compare orders and paid donations against provider records and application
logs, then investigate and resend only confirmed missing notifications to
avoid duplicates. SMTP acceptance does not prove inbox delivery.

### Shipping notifications

After confirming a completed order as shipped, the success message means the
notification was **queued**, not delivered. Check the web logs for a queueing
failure and the Celery worker logs for
`project.tasks.send_order_shipped_task`, using the order ID to correlate entries.
An unregistered task or no received task can indicate an outdated worker or a
broker/queue mismatch; restart the worker with the deployed code and verify
that it uses the same broker as the web process.

The `project.utils` email log (`logs/email.log` on the worker host) records the
configured backend, SMTP host and port, send attempt, success, and any exception
with a traceback. Preparation, template rendering, and message creation are
logged at DEBUG level; the email file handler is configured at INFO and will
not record these debug messages without adjusting the logging configuration.
A successful send means the configured backend accepted the message, not that
it reached the inbox; check the SMTP provider and spam folder if needed.
Unlike order confirmation emails, shipping notifications do not currently use
the configured BCC address.

Shipping notification failures do not automatically retry, and confirming an
already shipped order does not enqueue a second notification. After diagnosing
the problem, contact the customer or explicitly resend the notification through
an authorized operational procedure, taking care to avoid duplicates.

## Security Best Practices

1. **Never commit credentials** — Use environment variables.
2. **Use app-specific passwords** — Don't use your main account password.
3. **Enable TLS/SSL** — Always encrypt email transmission.
4. **Use a worker queue for asynchronous delivery** — Configure and verify
   retries and broker persistence separately when required.
5. **Monitor email logs** — Track sent/failed emails and worker health.

## Support

For issues or questions:

- Check Django email docs: https://docs.djangoproject.com/en/stable/topics/email/
- Check Celery docs: https://docs.celeryproject.org/
- Verify your SMTP provider's settings and credentials
- Inspect application and worker logs for errors
