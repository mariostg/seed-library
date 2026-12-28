import re
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override
from reportlab.platypus import Paragraph

from project import utils
from project.models import (
    Customer,
    Order,
    OrderItem,
    OrderSeedApplication,
    PlantProfile,
    ProjectUser,
)
from project.tasks import (
    _build_filtered_orders_queryset,
    generate_filtered_orders_pdf_task,
)


class OrderApplicationFilterTests(TestCase):
    def setUp(self):
        manager = ProjectUser.objects.create_user(username="application-manager")
        group, _ = Group.objects.get_or_create(name="Shop Manager")
        manager.groups.add(group)
        self.client.force_login(manager)
        garden = OrderSeedApplication.objects.create(seed_application="Personal Garden")
        self.garden = garden
        school = OrderSeedApplication.objects.create(seed_application="School Project")
        garden_customer = Customer.objects.create(
            first_name="Garden",
            last_name="Customer",
            email="garden@example.com",
            address="1 Main St",
            city="Ottawa",
            province="ON",
            postal_code="A1A 1A1",
            application=garden,
        )
        school_customer = Customer.objects.create(
            first_name="School",
            last_name="Customer",
            email="school@example.com",
            address="2 Main St",
            city="Ottawa",
            province="ON",
            postal_code="B2B 2B2",
            application=school,
        )
        self.garden_order = Order.objects.create(customer=garden_customer)
        self.school_order = Order.objects.create(customer=school_customer)
        with override("en"):
            self.url = reverse("admin-order-management-page")
            self.pdf_url = reverse("admin-order-filtered-to-pdf")

    def test_application_filter_and_choices(self):
        response = self.client.get(self.url, {"order_seed_application": self.garden.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["page_obj"]), [self.garden_order])
        self.assertContains(response, 'name="order_seed_application"')
        self.assertContains(response, "<select")
        self.assertContains(response, f'value="{self.garden.pk}" selected')
        self.assertContains(response, "Personal Garden")
        self.assertContains(response, "School Project")
        self.assertIn(
            f"order_seed_application={self.garden.pk}", response.context["query_string"]
        )

    def test_blank_filter(self):
        response = self.client.get(self.url, {"order_seed_application": ""})
        self.assertCountEqual(
            response.context["page_obj"], [self.garden_order, self.school_order]
        )

    def test_filter_combines_with_status(self):
        response = self.client.get(
            self.url, {"order_seed_application": self.garden.pk, "status": "completed"}
        )
        self.assertEqual(list(response.context["page_obj"]), [])

    def test_selects_application_by_id_not_matching_text(self):
        other = OrderSeedApplication.objects.create(seed_application="Personal Garden")
        self.school_order.customer.application = other
        self.school_order.customer.save(update_fields=["application"])
        response = self.client.get(self.url, {"order_seed_application": self.garden.pk})
        self.assertEqual(list(response.context["page_obj"]), [self.garden_order])

    def test_french_filter_labels(self):
        with override("fr"):
            url = reverse("admin-order-management-page")
            response = self.client.get(url)
        self.assertContains(response, "Toutes les utilisations")

    @patch("project.views.generate_filtered_orders_pdf_task.delay")
    def test_invalid_application_never_returns_or_queues_unfiltered_orders(self, delay):
        for value in ("invalid", "999999"):
            with self.subTest(value=value):
                params = {"order_seed_application": value}
                self.assertEqual(self.client.get(self.url, params).status_code, 400)
                self.assertEqual(self.client.get(self.pdf_url, params).status_code, 400)
                with self.assertRaisesRegex(
                    ValueError, "Invalid order seed application"
                ):
                    _build_filtered_orders_queryset(params)
        delay.assert_not_called()

    @patch("project.views.generate_filtered_orders_pdf_task.delay")
    def test_pdf_receives_and_applies_application_filter(self, delay):
        delay.return_value.id = "application-filter-task"
        response = self.client.get(
            self.pdf_url, {"order_seed_application": self.garden.pk}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            delay.call_args.kwargs["filter_params"],
            {
                "order_seed_application": str(self.garden.pk),
                "status": "processing",
                "pdf_status": "not_printed",
            },
        )
        self.assertEqual(
            list(
                _build_filtered_orders_queryset(
                    {"order_seed_application": str(self.garden.pk)}
                )
            ),
            [self.garden_order],
        )

    def test_detail_pdf_orders_items_like_detail_page(self):
        for name in ("Zinnia", "Aster", "Milkweed"):
            plant = PlantProfile.objects.create(
                latin_name=f"Test {name}", english_name=name
            )
            OrderItem.objects.create(
                order=self.garden_order, plant_profile=plant, quantity=1
            )

        with override("en"):
            detail_url = reverse("admin-order-detail-page", args=[self.garden_order.pk])
            pdf_url = reverse("admin-order-detail-pdf", args=[self.garden_order.pk])
        detail = self.client.get(detail_url)
        expected_names = [
            item.plant_profile.english_name for item in detail.context["order_items"]
        ]
        self.assertEqual(expected_names, ["Aster", "Milkweed", "Zinnia"])

        with patch("project.utils.Table", wraps=utils.Table) as table:
            response = self.client.get(pdf_url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.garden_order.refresh_from_db()
        self.assertIsNotNone(self.garden_order.pdf_generated_at)
        self.assertEqual(self.garden_order.pdf_generated_count, 1)
        self.assertNotIn(self.garden_order, _build_filtered_orders_queryset({}))
        item_rows = next(
            call.args[0]
            for call in table.call_args_list
            if call.args[0][0] == ["No", "Plant", "Quantity"]
        )
        self.assertEqual([row[1] for row in item_rows[1:]], expected_names)

    @patch("project.tasks.default_storage.save", return_value="orders.pdf")
    @patch("project.tasks.cleanup_generated_orders_pdfs")
    def test_filtered_pdf_orders_items_by_english_name(self, cleanup, save):
        for name in ("Zinnia", "Aster", "Milkweed"):
            plant = PlantProfile.objects.create(
                latin_name=f"Test {name}", english_name=name
            )
            OrderItem.objects.create(
                order=self.garden_order, plant_profile=plant, quantity=1
            )

        with patch("project.utils.Table", wraps=utils.Table) as table:
            generate_filtered_orders_pdf_task.run(
                filter_params={"order_id": str(self.garden_order.pk)}
            )

        item_rows = next(
            call.args[0]
            for call in table.call_args_list
            if call.args[0][0] == ["No", "Plant", "Quantity"]
        )
        self.assertEqual(
            [row[1] for row in item_rows[1:]], ["Aster", "Milkweed", "Zinnia"]
        )

    @staticmethod
    def pdf_pages(pdf):
        return re.findall(rb"\bstream\r?\n(.*?)\r?\nendstream", pdf, re.DOTALL)

    def assert_header_in_top_margin(self, page, order_id):
        pattern = (
            rb"1 0 0 1 [\d.]+ ([\d.]+) Tm \(Order #"
            + str(order_id).encode()
            + rb"\) Tj"
        )
        match = re.search(pattern, page)
        self.assertIsNotNone(match)
        self.assertGreater(float(match.group(1)), 762)
        self.assertLess(float(match.group(1)), 792)

    def test_single_order_pdf_has_id_on_continuation_pages_only(self):
        self.garden_order.customer_note = "Long order note. " * 3000
        with patch("reportlab.rl_config.pageCompression", 0):
            pdf = utils.order_to_pdf(self.garden_order)

        pages = self.pdf_pages(pdf)
        header = f"(Order #{self.garden_order.pk})".encode()
        self.assertGreater(len(pages), 1)
        self.assertIn(f"(Order #{self.garden_order.pk} Details)".encode(), pages[0])
        self.assertNotIn(header, pages[0])
        for page in pages[1:]:
            self.assertIn(header, page)
            self.assert_header_in_top_margin(page, self.garden_order.pk)

    def test_detail_pdf_has_header_on_second_page_of_item_table(self):
        order = Order.objects.create(pk=131, customer=self.garden_order.customer)
        plants = PlantProfile.objects.bulk_create(
            [
                PlantProfile(latin_name=f"PDF plant {i}", english_name=f"Plant {i}")
                for i in range(40)
            ]
        )
        OrderItem.objects.bulk_create(
            [
                OrderItem(order=order, plant_profile=plant, quantity=1)
                for plant in plants
            ]
        )
        with override("en"), patch("reportlab.rl_config.pageCompression", 0):
            response = self.client.get(reverse("admin-order-detail-pdf", args=[131]))

        self.assertEqual(response.status_code, 200)
        pages = self.pdf_pages(response.content)
        self.assertEqual(len(pages), 2)
        self.assertNotIn(b"(Order #131)", pages[0])
        self.assertIn(b"(Order #131)", pages[1])
        self.assert_header_in_top_margin(pages[1], 131)

    def test_combined_pdf_headers_follow_each_order_across_page_breaks(self):
        first = self.garden_order
        first.customer_note = "Long order note. " * 3000
        second = self.school_order
        third = Order.objects.create(customer=first.customer)
        fourth = Order.objects.create(customer=second.customer)
        plants = PlantProfile.objects.bulk_create(
            [
                PlantProfile(latin_name=f"PDF plant {i}", english_name=f"Plant {i}")
                for i in range(90)
            ]
        )
        OrderItem.objects.bulk_create(
            [
                OrderItem(order=third, plant_profile=plant, quantity=1)
                for plant in plants
            ]
        )
        orders = [first, second, third, fourth]

        with patch("reportlab.rl_config.pageCompression", 0):
            pdf = utils.render_many_orders_to_pdf(orders)

        pages = self.pdf_pages(pdf)
        starts = [
            next(
                index
                for index, page in enumerate(pages)
                if f"(Order #{order.pk} Details)".encode() in page
            )
            for order in orders
        ]
        self.assertEqual(starts, sorted(starts))
        ends = starts[1:] + [len(pages)]
        self.assertGreater(ends[0] - starts[0], 1)
        self.assertEqual(ends[1] - starts[1], 1)
        self.assertGreater(ends[2] - starts[2], 1)
        self.assertEqual(ends[3] - starts[3], 1)
        for order, start, end in zip(orders, starts, ends):
            for index in range(start, end):
                for candidate in orders:
                    header = f"(Order #{candidate.pk})".encode()
                    if candidate == order and index > start:
                        self.assertIn(header, pages[index])
                        self.assert_header_in_top_margin(pages[index], order.pk)
                    else:
                        self.assertNotIn(header, pages[index])


class OrderNumberFilterTests(TestCase):
    def setUp(self):
        manager = ProjectUser.objects.create_user(username="order-number-manager")
        group, _ = Group.objects.get_or_create(name="Shop Manager")
        manager.groups.add(group)
        self.client.force_login(manager)
        customer = Customer.objects.create(
            first_name="Order",
            last_name="Customer",
            address="1 Main St",
            city="Ottawa",
            province="ON",
            postal_code="A1A 1A1",
        )
        self.orders = [
            Order.objects.create(pk=number, customer=customer, status="processing")
            for number in range(101, 106)
        ]
        self.orders[2].status = "completed"
        self.orders[2].save(update_fields=["status"])
        with override("en"):
            self.url = reverse("admin-order-management-page")
            self.pdf_url = reverse("admin-order-filtered-to-pdf")

    @patch("project.views.generate_filtered_orders_pdf_task.delay")
    def test_pdf_defaults_to_unprinted_processing_orders(self, delay):
        delay.return_value.id = "default-filter-task"
        Order.objects.filter(pk=101).update(pdf_generated_at=timezone.now())

        page = self.client.get(self.url)
        self.assertCountEqual(
            [order.pk for order in page.context["page_obj"]], [102, 104, 105]
        )
        self.assertContains(page, 'value="processing" selected')
        self.assertContains(page, 'value="not_printed" selected')
        self.assertEqual(self.client.get(self.pdf_url).status_code, 302)
        params = delay.call_args.kwargs["filter_params"]
        self.assertEqual(params["status"], "processing")
        self.assertEqual(params["pdf_status"], "not_printed")
        self.assertCountEqual(
            _build_filtered_orders_queryset(params).values_list("pk", flat=True),
            [102, 104, 105],
        )
        self.assertCountEqual(
            _build_filtered_orders_queryset({}).values_list("pk", flat=True),
            [102, 104, 105],
        )

    @patch("project.views.generate_filtered_orders_pdf_task.delay")
    def test_explicit_filters_override_pdf_defaults(self, delay):
        delay.return_value.id = "override-filter-task"
        Order.objects.filter(pk__in=[101, 103]).update(pdf_generated_at=timezone.now())
        cases = [
            ({"status": "completed", "pdf_status": "printed"}, [103]),
            ({"status": "", "pdf_status": ""}, [101, 102, 103, 104, 105]),
            ({"status": "", "pdf_status": "printed"}, [101, 103]),
            ({"status": "processing", "pdf_status": ""}, [101, 102, 104, 105]),
            ({"status": "completed"}, []),
            ({"pdf_status": "printed"}, [101]),
        ]
        for params, expected in cases:
            with self.subTest(params=params):
                page = self.client.get(self.url, params)
                self.assertCountEqual(
                    [order.pk for order in page.context["page_obj"]], expected
                )
                self.assertEqual(self.client.get(self.pdf_url, params).status_code, 302)
                queued = delay.call_args.kwargs["filter_params"]
                self.assertEqual(queued["status"], params.get("status", "processing"))
                self.assertEqual(
                    queued["pdf_status"], params.get("pdf_status", "not_printed")
                )
                self.assertCountEqual(
                    _build_filtered_orders_queryset(queued).values_list(
                        "pk", flat=True
                    ),
                    expected,
                )

    @patch("project.tasks.default_storage.save", return_value="orders.pdf")
    @patch("project.tasks.cleanup_generated_orders_pdfs")
    def test_completed_pdf_is_excluded_from_next_default_export(self, cleanup, save):
        manager = ProjectUser.objects.get(username="order-number-manager")
        with patch("project.utils.order_to_pdf", wraps=utils.order_to_pdf) as render:
            generate_filtered_orders_pdf_task.run(generated_by_user_id=manager.pk)
            self.assertCountEqual(
                [call.args[0].pk for call in render.call_args_list],
                [101, 102, 104, 105],
            )
            render.reset_mock()
            generate_filtered_orders_pdf_task.run(generated_by_user_id=manager.pk)
            render.assert_not_called()
        self.orders[0].refresh_from_db()
        self.assertIsNotNone(self.orders[0].pdf_generated_at)
        self.assertEqual(self.orders[0].pdf_generated_count, 1)

    def test_exact_list_range_and_mixed_filters(self):
        cases = [
            ("102", [102]),
            ("101, 105", [101, 105]),
            ("102 - 104", [102, 103, 104]),
            ("101, 103-104", [101, 103, 104]),
            ("00101,101", [101]),
        ]
        for expression, expected in cases:
            with self.subTest(expression=expression):
                params = {"order_id": expression, "status": ""}
                response = self.client.get(self.url, params)
                self.assertEqual(response.status_code, 200)
                self.assertCountEqual(
                    [order.pk for order in response.context["page_obj"]], expected
                )
                self.assertCountEqual(
                    _build_filtered_orders_queryset(params).values_list(
                        "pk", flat=True
                    ),
                    expected,
                )
                self.assertContains(response, f'value="{expression}"')

    def test_order_filter_combines_with_status(self):
        response = self.client.get(
            self.url, {"order_id": "101-105", "status": "completed"}
        )
        self.assertEqual([order.pk for order in response.context["page_obj"]], [103])

    @patch("project.tasks.default_storage.save", return_value="orders.pdf")
    @patch("project.tasks.cleanup_generated_orders_pdfs")
    def test_pdf_renders_oldest_orders_first_with_order_id_tiebreaker(
        self, cleanup, save
    ):
        older = timezone.datetime(2024, 1, 1, tzinfo=timezone.UTC)
        newer = timezone.datetime(2025, 1, 1, tzinfo=timezone.UTC)
        for order_id, date in ((101, newer), (102, older), (104, older), (105, newer)):
            Order.objects.filter(pk=order_id).update(order_date=date)

        with patch("project.utils.order_to_pdf", wraps=utils.order_to_pdf) as render:
            result = generate_filtered_orders_pdf_task.run(
                filter_params={"status": "processing"}
            )

        self.assertEqual(result, "orders.pdf")
        self.assertEqual(
            [call.args[0].pk for call in render.call_args_list], [102, 104, 101, 105]
        )
        self.assertTrue(save.call_args.args[1].read().startswith(b"%PDF"))

    @override_settings(TIME_ZONE="America/Toronto")
    def test_pdf_dates_use_local_timezone_across_daylight_saving_time(self):
        cases = [
            (timezone.datetime(2026, 1, 1, 3, 30, tzinfo=timezone.UTC), "2025-12-31"),
            (timezone.datetime(2026, 7, 1, 3, 30, tzinfo=timezone.UTC), "2026-06-30"),
            (timezone.datetime(2026, 7, 1, 5, 0, tzinfo=timezone.UTC), "2026-07-01"),
        ]
        for timestamp, local_date in cases:
            with self.subTest(timestamp=timestamp):
                order = self.orders[0]
                order.order_date = timestamp
                elements = []
                with patch("project.utils.timezone.now", return_value=timestamp):
                    utils.order_to_pdf(order, elements=elements)
                date_text = next(
                    item.getPlainText()
                    for item in elements
                    if isinstance(item, Paragraph)
                    and item.getPlainText().startswith("Order Date:")
                )
                self.assertIn(f"Order Date: {local_date}", date_text)
                self.assertIn(f"PDF Generated: {local_date}", date_text)

    @patch("project.views.generate_filtered_orders_pdf_task.delay")
    def test_pdf_receives_order_expression(self, delay):
        delay.return_value.id = "order-number-filter"
        params = {"order_id": "101,103-104", "status": "processing"}
        response = self.client.get(self.url, params)
        self.assertContains(response, "order_id=101%2C103-104")
        self.assertEqual(self.client.get(self.pdf_url, params).status_code, 302)
        self.assertEqual(
            delay.call_args.kwargs["filter_params"],
            {**params, "pdf_status": "not_printed"},
        )
        self.assertCountEqual(
            _build_filtered_orders_queryset(params).values_list("pk", flat=True),
            [101, 104],
        )

    @patch("project.views.generate_filtered_orders_pdf_task.delay")
    def test_invalid_expression_does_not_display_or_export_unfiltered_orders(
        self, delay
    ):
        expressions = [
            "105-101",
            "101,",
            "101--103",
            "one",
            "0",
            "-1",
            "9223372036854775808",
            ",".join(["101"] * 101),
            "1" * 2001,
        ]
        for expression in expressions:
            with self.subTest(expression=expression):
                params = {"order_id": expression}
                response = self.client.get(self.url, params)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(
                    response.context["order_filter"].form.has_error("order_id")
                )
                self.assertEqual(list(response.context["page_obj"]), [])
                self.assertContains(response, 'aria-invalid="true"')
                self.assertNotContains(response, "PDF Filtered orders")
                self.assertEqual(self.client.get(self.pdf_url, params).status_code, 400)
                with self.assertRaisesRegex(ValueError, "Invalid order number filter"):
                    _build_filtered_orders_queryset(params)
        delay.assert_not_called()

    def test_french_filter_instructions_and_errors(self):
        with override("fr"):
            url = reverse("admin-order-management-page")
        response = self.client.get(url, {"order_id": "bad"})
        self.assertContains(response, "Numéro de commande")
        self.assertContains(response, "séparés par des virgules")
        self.assertContains(response, 'aria-invalid="true"')
