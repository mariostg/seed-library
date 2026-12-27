import os
import subprocess
import sys
from datetime import datetime
from decimal import Decimal
from unittest.mock import patch

from django.core import mail
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from django.utils.translation import override

from project import utils
from project.models import Customer, Donation, Order, PlantProfile, ShoppingCart
from project.tasks import (
    send_donation_receipt_task,
    send_donation_thank_you_task,
    send_order_confirmation_task,
)


class CeleryQueueConfigurationTests(SimpleTestCase):
    def run_queue_configuration(self, queue):
        env = os.environ.copy()
        env["SECRET_KEY"] = "test-only-key"
        if queue is None:
            env.pop("CELERY_TASK_DEFAULT_QUEUE", None)
        else:
            env["CELERY_TASK_DEFAULT_QUEUE"] = queue
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "import pytest; from main.celery import app; "
                "print(app.amqp.router.route({}, "
                "'project.tasks.send_order_confirmation_task')['queue'].name); "
                "print(','.join(app.amqp.queues.consume_from))",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_default_and_per_site_queue_routing(self):
        for configured, expected in (
            (None, "celery"),
            ("site_production", "site_production"),
        ):
            with self.subTest(queue=configured):
                result = self.run_queue_configuration(configured)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), [expected, expected])

    def test_empty_queue_is_rejected(self):
        result = self.run_queue_configuration("  ")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CELERY_TASK_DEFAULT_QUEUE must not be empty", result.stderr)


class MissingEmailObjectTests(TestCase):
    def test_missing_order_fails_confirmation_and_thank_you_tasks(self):
        for task in (send_order_confirmation_task, send_donation_thank_you_task):
            with self.subTest(task=task.name):
                with self.assertLogs("project.tasks", level="ERROR") as logs:
                    with self.assertRaises(Order.DoesNotExist):
                        task.run(987654)
                self.assertIn("987654", logs.output[0])

    def test_missing_donation_fails_receipt_task(self):
        with self.assertLogs("project.tasks", level="ERROR") as logs:
            with self.assertRaises(Donation.DoesNotExist):
                send_donation_receipt_task.run(987654)
        self.assertIn("987654", logs.output[0])


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class DonationThankYouEmailTests(TestCase):
    def test_standalone_donation_uses_thank_you_and_retains_payment_details(self):
        donation = Donation.objects.create(
            amount=Decimal("25.00"),
            currency="cad",
            donor_name="Alice & Bob",
            donor_email="donor@example.com",
            paid_at=datetime(2026, 1, 15, 12, 0, tzinfo=timezone.UTC),
        )
        with override("en"):
            self.assertTrue(send_donation_receipt_task.run(donation.pk))
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertEqual(email.to, ["donor@example.com"])
        html = email.alternatives[0].content
        self.assertIn("Dear Alice & Bob,", email.body)
        self.assertIn("Dear Alice &amp; Bob,", html)
        for content in (email.body, html):
            self.assertIn("Thank you very much for your gift", content)
            self.assertIn("Donation Amount: 25.00 CAD", content)
            self.assertIn("Date: January 15, 2026", content)

    def test_order_donation_uses_the_specific_payment_details(self):
        customer = Customer.objects.create(
            first_name="Jamie",
            last_name="Donor",
            email="jamie@example.com",
            address="1 Main St",
            city="Ottawa",
            province="ON",
            postal_code="A1A 1A1",
        )
        order = Order.objects.create(
            customer=customer, donation_amount=Decimal("30.00")
        )
        donation = Donation.objects.create(
            order=order,
            amount=Decimal("15.00"),
            currency="cad",
            paid_at=datetime(2026, 1, 15, 12, 0, tzinfo=timezone.UTC),
        )
        Donation.objects.create(
            order=order,
            amount=Decimal("30.00"),
            currency="usd",
            paid_at=datetime(2026, 2, 15, 12, 0, tzinfo=timezone.UTC),
        )
        with override("en"):
            self.assertTrue(send_donation_thank_you_task.run(order.pk, donation.pk))
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertEqual(email.to, ["jamie@example.com"])
        for content in (email.body, email.alternatives[0].content):
            self.assertIn("Dear Jamie,", content)
            self.assertIn("Thank you very much for your gift", content)
            self.assertIn("Donation Amount: 15.00 CAD", content)
            self.assertIn("Date: January 15, 2026", content)
            self.assertNotIn("30.00 USD", content)

        with override("en"):
            self.assertTrue(send_donation_thank_you_task.run(order.pk))
        for content in (mail.outbox[1].body, mail.outbox[1].alternatives[0].content):
            self.assertIn("Donation Amount: 30.00", content)
            self.assertNotIn("Date:", content)
            self.assertNotIn("USD", content)

        other_order = Order.objects.create(customer=customer)
        with self.assertRaises(Donation.DoesNotExist):
            send_donation_thank_you_task.run(other_order.pk, donation.pk)
        self.assertEqual(len(mail.outbox), 2)

    def test_missing_donor_name_and_payment_date_are_not_rendered(self):
        donation = Donation.objects.create(
            amount=Decimal("5.00"), currency="", donor_email="anonymous@example.com"
        )
        with override("en"):
            self.assertTrue(send_donation_receipt_task.run(donation.pk))
        for content in (mail.outbox[0].body, mail.outbox[0].alternatives[0].content):
            self.assertIn("Thank you very much for your gift", content)
            self.assertIn("Donation Amount: 5.00", content)
            self.assertNotIn("CAD", content)
            self.assertNotIn("Dear ,", content)
            self.assertNotIn("Date:", content)

    def test_standalone_donation_without_email_is_not_sent(self):
        donation = Donation.objects.create(amount=Decimal("5.00"))
        self.assertFalse(send_donation_receipt_task.run(donation.pk))
        self.assertEqual(len(mail.outbox), 0)


class OrderCeleryEnqueueTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.customer = Customer.objects.create(
            first_name="Test",
            last_name="User",
            email="test@example.com",
            address="1 Test St",
            city="City",
            province="State",
            postal_code="00000",
        )

        self.plant = PlantProfile.objects.create(latin_name="Testus plantus")

        ShoppingCart.objects.create(
            customer=self.customer, plant_profile=self.plant, quantity=2
        )

    def _make_request(self):
        # create a lightweight request-like object with a session dict
        class R:
            pass

        r = R()
        r.session = {"customer_id": self.customer.id}
        return r

    @patch("project.tasks.send_order_confirmation_task.delay")
    @patch("project.tasks.send_donation_thank_you_task.delay")
    def test_order_enqueue_tasks_without_donation(
        self, mock_donation_delay, mock_confirm_delay
    ):
        request = self._make_request()

        order = utils.create_order_from_cart(request, donation_amount=0)

        # ensure an order was created
        self.assertIsNotNone(order)

        # send_order_confirmation_task.delay should be enqueued once with order.id
        mock_confirm_delay.assert_called_once_with(order.id)
        # donation should not be enqueued
        mock_donation_delay.assert_not_called()

    @patch("project.tasks.send_order_confirmation_task.delay")
    @patch("project.tasks.send_donation_thank_you_task.delay")
    def test_order_enqueue_tasks_with_donation(
        self, mock_donation_delay, mock_confirm_delay
    ):
        request = self._make_request()

        order = utils.create_order_from_cart(request, donation_amount=5.0)

        self.assertIsNotNone(order)
        self.assertEqual(order.donation_amount, 0)

        mock_confirm_delay.assert_called_once_with(order.id)
        mock_donation_delay.assert_not_called()
