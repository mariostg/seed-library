from email import policy
from email.parser import BytesParser
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.core import mail
from django.db import transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils.translation import override
from kombu.exceptions import OperationalError

from project.models import Customer, Order, OrderItem, PlantProfile, ProjectUser
from project.tasks import send_order_shipped_task
from project.utils import (
    get_order_statistics,
    send_order_confirmation_email,
    send_order_shipped_email,
)
from project.views import _build_order_scan_import_preview


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class OrderShippingTests(TestCase):
    def setUp(self):
        manager = ProjectUser.objects.create_user(username="shipping-manager")
        group, _ = Group.objects.get_or_create(name="Shop Manager")
        manager.groups.add(group)
        self.client.force_login(manager)
        self.customer = Customer.objects.create(
            first_name="Ada",
            last_name="Gardener",
            email="ada@example.com",
            address="123 Garden Road",
            city="Ottawa",
            province="ON",
            postal_code="K1A 0B1",
        )
        self.order = Order.objects.create(customer=self.customer, status="completed")
        plant = PlantProfile.objects.create(
            latin_name="Asclepias tuberosa", english_name="Butterfly Milkweed"
        )
        OrderItem.objects.create(order=self.order, plant_profile=plant, quantity=2)
        with override("en"):
            self.url = reverse("admin-order-confirm-shipped", args=[self.order.pk])
            self.bulk_url = reverse("admin-orders-confirm-shipped")
            self.cancel_url = reverse("admin-order-cancel", args=[self.order.pk])
            self.management_url = reverse("admin-order-management-page")

    def test_processing_and_completed_orders_can_be_cancelled(self):
        for status in ("processing", "completed"):
            with self.subTest(status=status):
                Order.objects.filter(pk=self.order.pk).update(status=status)
                response = self.client.post(self.cancel_url)
                self.order.refresh_from_db()
                self.assertEqual(self.order.status, "cancelled")
                self.assertRedirects(
                    response, self.management_url, fetch_redirect_response=False
                )
                messages = [str(message) for message in response.wsgi_request._messages]
                self.assertTrue(
                    any("cancelled" in message.lower() for message in messages)
                )

    def test_shipped_and_cancelled_orders_cannot_be_cancelled(self):
        for status in ("shipped", "cancelled"):
            with self.subTest(status=status):
                Order.objects.filter(pk=self.order.pk).update(status=status)
                response = self.client.post(self.cancel_url)
                self.order.refresh_from_db()
                self.assertEqual(self.order.status, status)
                messages = [str(message) for message in response.wsgi_request._messages]
                self.assertFalse(
                    any("Order cancelled." in message for message in messages)
                )
                if status == "shipped":
                    self.assertTrue(
                        any(
                            "Shipped orders cannot be cancelled." in message
                            for message in messages
                        )
                    )

    def test_cancellation_requires_post_and_shop_manager(self):
        self.assertEqual(self.client.get(self.cancel_url).status_code, 405)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")

        self.client.force_login(ProjectUser.objects.create_user(username="not-manager"))
        self.assertNotEqual(self.client.post(self.cancel_url).status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")

    def test_cancellation_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(ProjectUser.objects.get(username="shipping-manager"))
        self.assertNotEqual(client.post(self.cancel_url).status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")

    def test_missing_order_cannot_be_cancelled(self):
        response = self.client.post(reverse("admin-order-cancel", args=[999999]))
        self.assertEqual(response.status_code, 404)

    def test_management_page_shows_cancel_post_form_only_for_cancellable_orders(self):
        processing = Order.objects.create(customer=self.customer, status="processing")
        shipped = Order.objects.create(customer=self.customer, status="shipped")
        cancelled = Order.objects.create(customer=self.customer, status="cancelled")

        response = self.client.get(self.management_url, {"status": ""})

        self.assertContains(response, f'action="{self.cancel_url}"')
        self.assertContains(
            response,
            f'action="{reverse("admin-order-cancel", args=[processing.pk])}"',
        )
        self.assertNotContains(
            response, reverse("admin-order-cancel", args=[shipped.pk])
        )
        self.assertNotContains(
            response, reverse("admin-order-cancel", args=[cancelled.pk])
        )
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    @patch("project.views.send_order_shipped_task.delay")
    def test_completed_order_is_shipped_and_queued_after_commit(self, delay):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url)
            delay.assert_not_called()
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "shipped")
        delay.assert_called_once_with(self.order.pk)
        self.assertRedirects(
            response, self.management_url, fetch_redirect_response=False
        )
        messages = [str(message) for message in response.wsgi_request._messages]
        self.assertTrue(any("queued" in message for message in messages))

    @patch("project.views.send_order_shipped_task.delay")
    def test_get_and_repeat_post_do_not_ship_or_notify_twice(self, delay):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.url)
            self.client.post(self.url)
        delay.assert_called_once_with(self.order.pk)

    @patch("project.views.send_order_shipped_task.delay")
    def test_other_statuses_are_not_shipped(self, delay):
        for status in ("processing", "cancelled", "shipped"):
            with self.subTest(status=status):
                Order.objects.filter(pk=self.order.pk).update(status=status)
                self.client.post(self.url)
                self.order.refresh_from_db()
                self.assertEqual(self.order.status, status)
        delay.assert_not_called()

    @patch("project.views.send_order_shipped_task.delay")
    def test_rolled_back_shipping_does_not_queue_notification(self, delay):
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaisesMessage(ValueError, "rollback"):
                with transaction.atomic():
                    self.client.post(self.url)
                    raise ValueError("rollback")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")
        delay.assert_not_called()

    @patch(
        "project.views.send_order_shipped_task.delay",
        side_effect=OperationalError("broker unavailable"),
    )
    def test_broker_failure_is_reported_without_claiming_notification(self, delay):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "shipped")
        messages = [str(message) for message in response.wsgi_request._messages]
        self.assertTrue(any("could not be queued" in message for message in messages))
        delay.assert_called_once_with(self.order.pk)

    def test_missing_order_is_not_found(self):
        self.assertEqual(
            self.client.post(
                reverse("admin-order-confirm-shipped", args=[999999])
            ).status_code,
            404,
        )

    def test_only_shop_managers_can_ship(self):
        self.client.force_login(ProjectUser.objects.create_user(username="other"))
        response = self.client.post(self.url)
        self.assertNotEqual(response.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")

    def test_post_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(ProjectUser.objects.get(username="shipping-manager"))
        self.assertNotEqual(client.post(self.url).status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")

    def test_management_page_has_post_form_only_for_completed_orders(self):
        other = Order.objects.create(customer=self.customer, status="processing")
        response = self.client.get(self.management_url, {"status": ""})
        self.assertContains(response, f'action="{self.url}"')
        self.assertNotContains(
            response, reverse("admin-order-confirm-shipped", args=[other.pk])
        )
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    @patch("project.views.send_order_shipped_task.delay")
    def test_bulk_confirmation_page_is_read_only_and_explains_scope(self, delay):
        response = self.client.get(self.management_url)
        self.assertContains(response, self.bulk_url)
        response = self.client.get(self.bulk_url)
        self.assertContains(response, "currently 1 completed order")
        self.assertContains(response, "regardless of filters or pages")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")
        delay.assert_not_called()

    @patch("project.views.send_order_shipped_task.delay")
    def test_bulk_ships_all_completed_once_and_leaves_other_statuses(self, delay):
        completed = [
            Order.objects.create(customer=self.customer, status="completed")
            for _ in range(21)
        ]
        other_orders = [
            Order.objects.create(customer=self.customer, status=status)
            for status in ("processing", "shipped", "cancelled")
        ]
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.bulk_url)
            self.client.post(self.bulk_url)
            delay.assert_not_called()
        self.assertRedirects(
            response, self.management_url, fetch_redirect_response=False
        )
        expected_ids = {self.order.pk, *(order.pk for order in completed)}
        self.assertEqual(
            set(
                Order.objects.filter(pk__in=expected_ids, status="shipped").values_list(
                    "pk", flat=True
                )
            ),
            expected_ids,
        )
        self.assertEqual({call.args[0] for call in delay.call_args_list}, expected_ids)
        self.assertEqual(delay.call_count, len(expected_ids))
        for order, status in zip(other_orders, ("processing", "shipped", "cancelled")):
            order.refresh_from_db()
            self.assertEqual(order.status, status)
        messages = [str(message) for message in response.wsgi_request._messages]
        self.assertTrue(
            any("Orders marked as shipped: 22" in message for message in messages)
        )

    @patch("project.views.send_order_shipped_task.delay")
    def test_bulk_shipping_reports_failed_notifications_and_continues(self, delay):
        other = Order.objects.create(customer=self.customer, status="completed")
        delay.side_effect = [OperationalError("broker unavailable"), None]
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.bulk_url)
        self.order.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((self.order.status, other.status), ("shipped", "shipped"))
        self.assertEqual(delay.call_count, 2)
        messages = [str(message) for message in response.wsgi_request._messages]
        self.assertTrue(
            any("notifications queued: 1" in message for message in messages)
        )
        self.assertTrue(
            any(
                str(self.order.pk) in message and "manually" in message
                for message in messages
            )
        )

    @patch("project.views.send_order_shipped_task.delay")
    def test_bulk_shipping_rollback_does_not_queue_notifications(self, delay):
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaisesMessage(ValueError, "rollback"):
                with transaction.atomic():
                    self.client.post(self.bulk_url)
                    raise ValueError("rollback")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")
        delay.assert_not_called()

    def test_bulk_shipping_requires_shop_manager_and_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(ProjectUser.objects.get(username="shipping-manager"))
        self.assertNotEqual(client.post(self.bulk_url).status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")
        self.client.force_login(ProjectUser.objects.create_user(username="bulk-other"))
        self.assertNotEqual(self.client.get(self.bulk_url).status_code, 200)
        self.assertNotEqual(self.client.post(self.bulk_url).status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")

    def test_task_sends_nonempty_text_and_html_shipping_email(self):
        self.order.status = "shipped"
        self.order.save(update_fields=["status"])
        with override("en"):
            self.assertTrue(send_order_shipped_task.run(self.order.pk))
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertEqual(email.to, ["ada@example.com"])
        self.assertIn(str(self.order.pk), email.subject)
        self.assertIn("shipped", email.body.lower())
        self.assertIn("Ada", email.body)
        self.assertIn("Asclepias tuberosa", email.body)
        self.assertIn("Ottawa", email.body)
        self.assertEqual(email.alternatives[0].mimetype, "text/html")
        self.assertIn("Asclepias tuberosa", email.alternatives[0].content)
        self.assertIn("shipped", email.alternatives[0].content.lower())

    def test_shipping_message_contains_plain_text_and_html_mime_parts(self):
        with override("en"):
            self.assertTrue(send_order_shipped_task.run(self.order.pk))
        message = BytesParser(policy=policy.default).parsebytes(
            mail.outbox[0].message().as_bytes()
        )
        self.assertEqual(message.get_content_type(), "multipart/alternative")
        parts = list(message.iter_parts())
        self.assertEqual(
            [part.get_content_type() for part in parts], ["text/plain", "text/html"]
        )
        self.assertIn("ORDER DETAILS", parts[0].get_content())
        self.assertIn(">Order shipped!</h1>", parts[1].get_content())
        self.assertIn("background-color: #28a745", parts[1].get_content())
        self.assertIn("<table", parts[1].get_content())
        self.assertIn("Asclepias tuberosa", parts[1].get_content())

    def test_shipping_email_logs_each_stage(self):
        with self.assertLogs("project.utils", level="DEBUG") as logs:
            self.assertTrue(send_order_shipped_email(self.order))
        output = "\n".join(logs.output)
        for expected in (
            "Preparing order shipped email",
            "Rendering email templates",
            "Creating email message",
            "Email backend=",
            "Sending order shipped email",
            "Order shipped email sent successfully",
        ):
            self.assertIn(expected, output)
        self.assertIn(f"Order #{self.order.pk}", output)
        self.assertIn("bcc=False", output)

    def test_shipping_email_can_render_in_french(self):
        with override("fr"):
            self.assertTrue(send_order_shipped_task.run(self.order.pk))
        email = mail.outbox[0]
        self.assertIn("expédiée", email.subject)
        self.assertIn("Bonjour Ada,", email.body)
        self.assertIn("expédiée", email.body)
        self.assertIn('lang="fr"', email.alternatives[0].content)
        self.assertIn("expédiée", email.alternatives[0].content)
        self.assertIn("Nom de la plante", email.alternatives[0].content)

    @patch("project.views.send_order_shipped_task.delay")
    def test_shipping_view_queues_a_task_that_sends_the_email(self, delay):
        delay.side_effect = lambda order_id: send_order_shipped_task.run(order_id)
        with override("en"), self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.url)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "shipped")
        delay.assert_called_once_with(self.order.pk)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("shipped", mail.outbox[0].subject.lower())

    def test_order_received_email_does_not_claim_order_was_shipped(self):
        with override("en"):
            self.assertTrue(send_order_confirmation_email(self.order))
        self.assertIn("Order received!", mail.outbox[0].alternatives[0].content)
        self.assertNotIn("Order shipped!", mail.outbox[0].alternatives[0].content)

    def test_deleted_order_fails_shipping_task(self):
        order_id = self.order.pk
        self.order.delete()
        with self.assertRaises(Order.DoesNotExist):
            send_order_shipped_task.run(order_id)

    @patch(
        "django.core.mail.EmailMultiAlternatives.send",
        side_effect=RuntimeError("mail failed"),
    )
    def test_shipping_mail_failure_propagates(self, _send):
        with self.assertLogs("project.utils", level="ERROR") as logs:
            with self.assertRaisesRegex(RuntimeError, "mail failed"):
                send_order_shipped_email(self.order)
        self.assertIn(f"Order #{self.order.pk}", logs.output[0])
        self.assertIn("mail failed", logs.output[0])
        _send.assert_called_once()

    @patch("django.core.mail.EmailMultiAlternatives.send", return_value=0)
    def test_shipping_mail_unsent_result_is_a_failure(self, send):
        with self.assertRaisesRegex(RuntimeError, "was not sent"):
            send_order_shipped_task.run(self.order.pk)
        send.assert_called_once()

    def test_shipped_orders_are_in_statistics(self):
        self.order.status = "shipped"
        self.order.save(update_fields=["status"])
        stat = get_order_statistics().get(year=self.order.order_date.year)
        self.assertEqual(stat["shipped_orders"], 1)

    def test_shipped_order_is_already_closed_for_scan_import(self):
        self.order.status = "shipped"
        self.order.save(update_fields=["status"])
        preview = _build_order_scan_import_preview(str(self.order.pk), "scan.txt")
        self.assertEqual(preview["already_closed_order_ids"], [self.order.pk])
        self.assertEqual(preview["closable_order_ids"], [])
