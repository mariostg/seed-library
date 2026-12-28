import csv
import io
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib import messages as django_messages
from django.contrib.auth.models import AnonymousUser, Group
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.middleware import SessionMiddleware
from django.db import IntegrityError
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override

from project import utils
from project import views as project_views
from project.models import (
    Customer,
    Donation,
    Ecozone,
    LibrarySetting,
    Order,
    OrderSeedApplication,
    PlantNarrative,
    PlantProfile,
    ProjectUser,
    ShoppingCart,
    StratificationDuration,
)


class HowToOrderSeedsPageTest(TestCase):
    def test_page_renders_ordering_instructions_and_links(self):
        with override("en"):
            response = self.client.get(reverse("how-to-order-seeds"))
            catalogue_url = reverse("search-plant-name")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<h1>How to order free seeds</h1>", html=True)
        self.assertContains(response, "<h2>Order of priority</h2>", html=True)
        self.assertContains(
            response, "<li>School/youth group - any region</li>", html=True
        )
        self.assertContains(response, f'href="{catalogue_url}"')
        self.assertContains(
            response, 'href="mailto:catalogue@wildflowerseedlibrary.ca"'
        )
        self.assertContains(
            response, 'href="https://catalogue.wildflowerseedlibrary.ca/en/donate"'
        )


class SearchPlantNameTest(TestCase):
    def setUp(self):
        self.client = Client()
        self.library_setting = LibrarySetting.objects.create(is_shop_open=True)
        self.plant1 = PlantProfile.objects.create(
            latin_name="Abies balsamea", seed_availability=True
        )
        self.plant2 = PlantProfile.objects.create(latin_name="Betula papyrifera")
        with override("en"):
            self.search_url = reverse("search-plant-name")

    def test_open_shop_defaults_to_available_seeds(self):
        response = self.client.get(self.search_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["page_obj"].object_list), [self.plant1])
        self.assertTrue(response.context["seed_availability"])
        self.assertRegex(
            response.content.decode(),
            r'id="seed_availability"[^>]*\bchecked\b[^>]*>',
        )
        self.assertNotContains(response, 'id="seed_availability_sidebar"')
        self.assertContains(response, "seed_availability=available-seed")
        self.assertTemplateUsed(response, "project/plant-catalog.html")
        self.assertContains(
            response,
            'id="cart-messages" class="cart-messages" aria-live="assertive"',
        )

    def test_closed_shop_keeps_initial_search_empty_and_unchecked(self):
        self.library_setting.is_shop_open = False
        self.library_setting.save()
        response = self.client.get(self.search_url)
        self.assertEqual(list(response.context["page_obj"].object_list), [])
        self.assertFalse(response.context["seed_availability"])

    def test_explicit_availability_filter_works_when_shop_is_closed(self):
        self.library_setting.is_shop_open = False
        self.library_setting.save()
        response = self.client.get(
            self.search_url, {"seed_availability": "available-seed"}
        )
        self.assertEqual(list(response.context["page_obj"].object_list), [self.plant1])
        self.assertTrue(response.context["seed_availability"])

    def test_search_returns_correct_plant(self):
        response = self.client.get(
            self.search_url + "?seed_availability=available-seed"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["page_obj"].object_list), 1)
        plant = response.context["page_obj"].object_list[0]
        self.assertEqual(plant.latin_name, "Abies balsamea")

    def test_search_returns_all_plants_ordered(self):
        response = self.client.get(
            self.search_url + "?any_plant_name=&non_native_name="
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["seed_availability"])
        plants = list(response.context["page_obj"].object_list)
        self.assertEqual(len(plants), 2)
        self.assertEqual(plants[0].latin_name, "Abies balsamea")
        self.assertEqual(plants[1].latin_name, "Betula papyrifera")

    def test_unchecking_default_allows_all_plants_in_htmx_results(self):
        response = self.client.get(
            self.search_url,
            {"any_plant_name": ""},
            headers={"hx-request": "true"},
        )
        self.assertCountEqual(
            response.context["page_obj"].object_list, [self.plant1, self.plant2]
        )
        self.assertFalse(response.context["seed_availability"])

    def test_default_filter_is_preserved_in_pagination_and_csv(self):
        for index in range(24):
            PlantProfile.objects.create(
                latin_name=f"Available plant {index:02}", seed_availability=True
            )
        response = self.client.get(self.search_url)
        self.assertContains(response, "?page=2&seed_availability=available-seed")
        page_two = self.client.get(
            self.search_url, {"page": 2, "seed_availability": "available-seed"}
        )
        self.assertEqual(page_two.context["item_count"], 25)
        self.assertTrue(page_two.context["seed_availability"])

        with override("en"):
            export_url = reverse("export-plant-search-results")
        exported = self.client.get(
            export_url, {"seed_availability": "available-seed"}
        ).content.decode()
        self.assertIn("Abies balsamea", exported)
        self.assertNotIn("Betula papyrifera", exported)

    def test_htmx_request_uses_different_template(self):
        response = self.client.get(self.search_url, headers={"hx-request": "true"})
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "project/plant-search-results.html")

    def test_ecozone_search_filters_normal_and_htmx_requests(self):
        ecozone = Ecozone.objects.create(ecozone="Test zone")
        self.plant1.ecozones.add(ecozone)
        for headers in ({}, {"hx-request": "true"}):
            with self.subTest(headers=headers):
                response = self.client.get(
                    self.search_url,
                    {f"ecozone_{ecozone.pk}": ecozone.pk},
                    headers=headers,
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    list(response.context["page_obj"].object_list), [self.plant1]
                )

    def test_context_contains_required_data(self):
        response = self.client.get(self.search_url)
        self.assertIn("page_obj", response.context)
        self.assertEqual(response.context["url_name"], "index")
        self.assertEqual(response.context["title"], "Plant Profile Filter")


class PlantLabelPdfTest(TestCase):
    def test_stratification_need_handles_missing_and_existing_durations(self):
        cases = [
            (None, "", False, None),
            (None, "Cold moist", False, "Cold moist"),
            (StratificationDuration(stratification_duration=None), "", False, None),
            (StratificationDuration(stratification_duration=0), "", False, None),
            (
                StratificationDuration(stratification_duration=60),
                "",
                False,
                "Stratify for 60 days",
            ),
            (
                StratificationDuration(stratification_duration=60),
                "Cold moist",
                False,
                "Cold moist 60 days",
            ),
            (None, "", True, "Stratify for 2 years"),
            (
                StratificationDuration(stratification_duration=60),
                "Cold moist",
                True,
                "Stratify for 2 years",
            ),
        ]
        with override("en"):
            for duration, detail, double_dormancy, expected in cases:
                with self.subTest(
                    duration=duration and duration.stratification_duration,
                    detail=detail,
                    double_dormancy=double_dormancy,
                ):
                    plant = PlantProfile(
                        latin_name="Test plant",
                        stratification_duration=duration,
                        stratification_detail=detail,
                        double_dormancy=double_dormancy,
                    )
                    self.assertEqual(utils.stratification_need(plant), expected)

    def test_seed_envelope_pdf_with_no_stratification_duration(self):
        plant = PlantProfile.objects.create(
            latin_name="Test plant", english_name="Test plant"
        )
        with override("en"), patch("reportlab.rl_config.pageCompression", 0):
            response = self.client.get(reverse("plant-label-pdf", args=[plant.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        pdf = b"".join(response.streaming_content)
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"(Sow anytime)", pdf)


class DonationViewsTest(TestCase):
    def setUp(self):
        self.client = Client(headers={"host": "localhost"})
        LibrarySetting.objects.create(is_accepting_donations=True)
        with override("en"):
            self.donation_page_url = reverse("donation-page")
            self.checkout_url = reverse("donation-checkout-session")

    def test_donation_page_loads(self):
        response = self.client.get(self.donation_page_url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "project/donations.html")

    @override_settings(STRIPE_DONATION_MIN_AMOUNT="1.50")
    def test_fractional_minimum_rounds_up_for_whole_dollar_input(self):
        response = self.client.get(self.donation_page_url)
        self.assertContains(response, 'min="2"')
        self.assertContains(response, "Minimum donation: $2")

    @override_settings(
        STRIPE_SECRET_KEY="sk_test_key",
        STRIPE_PUBLISHABLE_KEY="pk_test_key",
        STRIPE_DONATION_MIN_AMOUNT="1.00",
    )
    @patch("project.views.stripe")
    def test_create_checkout_session_one_time(self, mock_stripe):
        mock_stripe.checkout.Session.create.return_value.url = (
            "https://checkout.stripe.com/test-session"
        )

        response = self.client.post(
            self.checkout_url,
            data={"donation_amount": "25.00"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "https://checkout.stripe.com/test-session")
        call_kwargs = mock_stripe.checkout.Session.create.call_args.kwargs
        self.assertEqual(call_kwargs["mode"], "payment")
        self.assertEqual(
            call_kwargs["line_items"][0]["price_data"]["unit_amount"], 2500
        )

    @override_settings(
        STRIPE_SECRET_KEY="sk_test_key",
        STRIPE_PUBLISHABLE_KEY="pk_test_key",
        STRIPE_DONATION_MIN_AMOUNT="1.00",
    )
    @patch("project.views.stripe")
    def test_create_checkout_session_recurring(self, mock_stripe):
        mock_stripe.checkout.Session.create.return_value.url = (
            "https://checkout.stripe.com/test-subscription"
        )

        response = self.client.post(
            self.checkout_url,
            data={"donation_amount": "12", "is_recurring": "on"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "https://checkout.stripe.com/test-subscription")
        call_kwargs = mock_stripe.checkout.Session.create.call_args.kwargs
        self.assertEqual(call_kwargs["mode"], "subscription")
        self.assertEqual(
            call_kwargs["line_items"][0]["price_data"]["recurring"]["interval"],
            "month",
        )
        self.assertEqual(
            call_kwargs["line_items"][0]["price_data"]["unit_amount"], 1200
        )

    @patch("project.views.stripe")
    def test_fractional_donation_is_rejected(self, mock_stripe):
        for amount in ("12.50", "0.001"):
            with self.subTest(amount=amount):
                response = self.client.post(
                    self.checkout_url, {"donation_amount": amount}, follow=True
                )
                self.assertContains(response, "Please enter a whole dollar amount.")
                mock_stripe.checkout.Session.create.assert_not_called()

    @override_settings(
        STRIPE_SECRET_KEY="sk_test_key",
        STRIPE_PUBLISHABLE_KEY="pk_test_key",
        STRIPE_DONATION_MIN_AMOUNT="5.00",
    )
    @patch("project.views.stripe")
    def test_create_checkout_session_rejects_small_amount(self, mock_stripe):
        response = self.client.post(
            self.checkout_url,
            data={"donation_amount": "2.00"},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "project/donations.html")
        mock_stripe.checkout.Session.create.assert_not_called()


class ShoppingCartAddressTest(TestCase):
    def setUp(self):
        self.client = Client(headers={"host": "localhost"})
        LibrarySetting.objects.create(is_shop_open=True, is_accepting_donations=True)
        self.customer = Customer.objects.create(
            first_name="Jane",
            last_name="Doe",
            address="1 Old Street",
            city="Ottawa",
            province="ON",
            postal_code="K1A 0A1",
            staying_in_touch=True,
            accept_substitutes=True,
        )
        self.plant = PlantProfile.objects.create(latin_name="Testus addressus")
        self.cart_item = ShoppingCart.objects.create(
            customer=self.customer, plant_profile=self.plant, quantity=2
        )
        session = self.client.session
        session["customer_id"] = self.customer.pk
        session.save()
        with override("en"):
            self.cart_url = reverse("shopping-cart")
            self.checkout_url = reverse("checkout")
        self.address = {
            "action": "update_address",
            "address": "25 New Street, Unit 4",
            "city": "Toronto",
            "province": "Ontario",
            "postal_code": "M5V 1A1",
        }

    def test_cart_displays_complete_address_and_checkout_links_to_editor(self):
        cart = self.client.get(self.cart_url)
        for value in ("1 Old Street", "Ottawa", "ON", "K1A 0A1"):
            self.assertContains(cart, value)
        self.assertContains(cart, 'name="address"')
        checkout = self.client.get(self.checkout_url)
        self.assertContains(
            checkout, f"{self.cart_url}?edit_address=1#shipping-address"
        )
        self.assertContains(
            self.client.get(self.cart_url, {"edit_address": "1"}),
            'class="cart-address" open',
        )

    def test_correct_address_and_use_it_at_checkout(self):
        response = self.client.post(self.cart_url, self.address)
        self.assertRedirects(response, self.cart_url)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.address, "25 New Street, Unit 4")
        self.assertEqual(self.customer.city, "Toronto")
        self.assertEqual(self.customer.province, "Ontario")
        self.assertEqual(self.customer.postal_code, "M5V 1A1")
        self.assertEqual(self.client.session["customer_id"], self.customer.pk)
        checkout = self.client.get(self.checkout_url)
        self.assertContains(checkout, "25 New Street, Unit 4")
        self.assertContains(checkout, "M5V 1A1")
        self.client.post(self.checkout_url, {"donation_amount": "0"})
        self.assertEqual(Order.objects.get(customer=self.customer).status, "processing")

    def test_invalid_address_does_not_save_or_change_cart(self):
        response = self.client.post(self.cart_url, {**self.address, "city": ""})
        self.assertEqual(response.status_code, 200)
        self.assertFormError(
            response.context["address_form"], "city", "This field is required."
        )
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.address, "1 Old Street")
        self.assertEqual(self.cart_item.customer_id, self.customer.pk)
        self.assertEqual(self.client.session["customer_id"], self.customer.pk)

    def test_previous_orders_keep_their_address_and_cart_moves_to_new_customer(self):
        old_order = Order.objects.create(customer=self.customer)
        response = self.client.post(self.cart_url, self.address)
        self.assertRedirects(response, self.cart_url)
        self.customer.refresh_from_db()
        old_order.refresh_from_db()
        self.cart_item.refresh_from_db()
        new_customer = self.cart_item.customer
        self.assertNotEqual(new_customer.pk, self.customer.pk)
        self.assertEqual(self.client.session["customer_id"], new_customer.pk)
        self.assertEqual(old_order.customer.address, "1 Old Street")
        self.assertEqual(new_customer.address, "25 New Street, Unit 4")
        self.assertEqual(new_customer.application_id, self.customer.application_id)
        self.assertTrue(new_customer.staying_in_touch)
        self.assertTrue(new_customer.accept_substitutes)
        self.assertEqual(self.cart_item.quantity, 2)
        self.client.post(self.checkout_url, {"donation_amount": "0"})
        self.assertTrue(Order.objects.filter(customer=new_customer).exists())
        old_order.refresh_from_db()
        self.assertEqual(old_order.customer.address, "1 Old Street")
        with override("en"):
            history_url = reverse("order-history")
            confirmation_url = reverse("order-confirmation", args=[old_order.pk])
        history = self.client.get(history_url)
        self.assertEqual(len(history.context["orders"]), 2)
        self.assertEqual(self.client.get(confirmation_url).status_code, 200)

        another_customer = Customer.objects.create(
            first_name="Other",
            last_name="Customer",
            address="99 Other Street",
            city="Ottawa",
            province="ON",
            postal_code="K1A 0A1",
        )
        session = self.client.session
        request = SimpleNamespace(session=session)
        utils.set_customer_in_session(request, another_customer)
        session.save()
        self.assertEqual(self.client.get(confirmation_url).status_code, 302)
        self.assertEqual(len(self.client.get(history_url).context["orders"]), 0)

    def test_saving_unchanged_address_does_not_duplicate_customer(self):
        Order.objects.create(customer=self.customer)
        original_address = {
            "action": "update_address",
            "address": self.customer.address,
            "city": self.customer.city,
            "province": self.customer.province,
            "postal_code": self.customer.postal_code,
        }
        self.assertRedirects(
            self.client.post(self.cart_url, original_address), self.cart_url
        )
        self.assertEqual(self.client.session["customer_id"], self.customer.pk)
        self.assertEqual(Customer.objects.count(), 1)

    def test_address_editor_is_translated_in_french(self):
        with override("fr"):
            cart_url = reverse("shopping-cart")
        response = self.client.get(cart_url)
        self.assertContains(response, "Modifier l'adresse de livraison")
        self.assertContains(response, "Code postal")

    def test_address_cannot_be_updated_without_customer_session(self):
        self.client.session.flush()
        response = self.client.post(self.cart_url, self.address)
        self.assertRedirects(response, reverse("create-customer"))
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.address, "1 Old Street")


class SeedOrderDonationCheckoutTest(TestCase):
    def setUp(self):
        self.client = Client(headers={"host": "localhost"})
        self.customer = Customer.objects.create(
            first_name="Order",
            last_name="Donor",
            email="order-donor@example.com",
            address="12 Garden Road",
            city="Ottawa",
            province="Ontario",
            postal_code="K1A 0B1",
        )
        plant = PlantProfile.objects.create(latin_name="Testus seedus")
        ShoppingCart.objects.create(
            customer=self.customer,
            plant_profile=plant,
            quantity=2,
        )
        LibrarySetting.objects.create(is_accepting_donations=True)
        session = self.client.session
        session["customer_id"] = self.customer.id
        session.save()
        with override("en"):
            self.checkout_url = reverse("checkout")

    @override_settings(STRIPE_SECRET_KEY="sk_test_key", STRIPE_DONATION_CURRENCY="cad")
    @patch("project.views.stripe")
    def test_optional_donation_creates_checkout_and_keeps_order_unpaid(
        self, mock_stripe
    ):
        mock_stripe.checkout.Session.create.return_value = SimpleNamespace(
            id="cs_seed_order_1", url="https://checkout.stripe.com/test-order-donation"
        )

        response = self.client.post(self.checkout_url, {"donation_amount": "12"})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.url, "https://checkout.stripe.com/test-order-donation"
        )
        order = Order.objects.get(customer=self.customer)
        donation = Donation.objects.get(order=order)
        self.assertEqual(order.donation_amount, Decimal("0.00"))
        self.assertEqual(donation.status, Donation.STATUS_PENDING)
        self.assertEqual(donation.stripe_checkout_session_id, "cs_seed_order_1")
        self.assertEqual(donation.donor_email, "order-donor@example.com")
        self.assertIn("12 Garden Road", donation.donor_address)
        kwargs = mock_stripe.checkout.Session.create.call_args.kwargs
        self.assertEqual(kwargs["line_items"][0]["price_data"]["unit_amount"], 1200)
        self.assertEqual(kwargs["metadata"]["donation_id"], str(donation.id))

    def test_fractional_donation_is_rejected_without_creating_an_order(self):
        for amount in ("12.50", "0.001"):
            with self.subTest(amount=amount):
                response = self.client.post(
                    self.checkout_url, {"donation_amount": amount}, follow=True
                )
                self.assertContains(response, "Please enter a whole dollar amount.")
                self.assertFalse(Order.objects.filter(customer=self.customer).exists())
                self.assertTrue(
                    ShoppingCart.objects.filter(customer=self.customer).exists()
                )

    @override_settings(STRIPE_SECRET_KEY="sk_test_key", STRIPE_DONATION_CURRENCY="cad")
    @patch("project.views.stripe")
    def test_cancelled_checkout_leaves_order_without_paid_donation(self, mock_stripe):
        mock_stripe.checkout.Session.create.return_value = SimpleNamespace(
            id="cs_seed_order_cancel", url="https://checkout.stripe.com/test-cancel"
        )

        self.client.post(self.checkout_url, {"donation_amount": "8.00"})
        order = Order.objects.get(customer=self.customer)
        donation = Donation.objects.get(order=order)

        self.assertEqual(order.donation_amount, Decimal("0.00"))
        self.assertEqual(donation.status, Donation.STATUS_PENDING)
        self.assertTrue(Order.objects.filter(pk=order.pk).exists())


class OrderStatisticsByLocationDateFilterTest(TestCase):
    def setUp(self):
        self.client = Client(headers={"host": "localhost"})
        user = ProjectUser.objects.create_user(
            username="location-statistics-manager",
            password="test-password",
        )
        shop_manager, _ = Group.objects.get_or_create(name="Shop Manager")
        user.groups.add(shop_manager)
        self.client.force_login(user)

        customer = Customer.objects.create(
            first_name="Location",
            last_name="Donor",
            email="location@example.com",
            address="1 Main Street",
            city="Ottawa",
            province="Ontario",
            postal_code="K1A 0A1",
        )
        included_order = Order.objects.create(
            customer=customer,
            donation_amount=Decimal("10.00"),
        )
        included_order.order_date = timezone.datetime(2026, 5, 10, tzinfo=timezone.UTC)
        included_order.save(update_fields=["order_date"])

        excluded_order = Order.objects.create(
            customer=customer,
            donation_amount=Decimal("50.00"),
        )
        excluded_order.order_date = timezone.datetime(2026, 5, 11, tzinfo=timezone.UTC)
        excluded_order.save(update_fields=["order_date"])

        with override("en"):
            self.url = reverse("admin-order-statistics-by-location-page")
            self.csv_url = reverse("admin-order-statistics-by-location-csv")

    def test_date_range_filters_location_order_counts_and_donations(self):
        response = self.client.get(
            self.url,
            {"order_date_after": "2026-05-10", "order_date_before": "2026-05-10"},
        )

        self.assertEqual(response.status_code, 200)
        stats = list(response.context["order_statistics"])
        self.assertEqual(len(stats), 1)
        self.assertEqual(stats[0]["number_of_orders"], 1)
        self.assertEqual(stats[0]["total_donation_amount"], Decimal("10.00"))
        self.assertContains(response, 'value="2026-05-10"')

    def test_page_links_csv_with_active_filters(self):
        response = self.client.get(self.url, {"order_date_after": "2026-05-10"})

        self.assertContains(response, self.csv_url)
        self.assertContains(response, "order_date_after=2026-05-10")

    def test_csv_export_unfiltered_and_filtered(self):
        unfiltered = self.client.get(self.csv_url)
        filtered = self.client.get(
            self.csv_url,
            {"order_date_after": "2026-05-10", "order_date_before": "2026-05-10"},
        )

        self.assertEqual(unfiltered.status_code, 200)
        self.assertEqual(unfiltered["Content-Type"], "text/csv; charset=utf-8")
        unfiltered_rows = list(csv.reader(io.StringIO(unfiltered.content.decode())))
        filtered_rows = list(csv.reader(io.StringIO(filtered.content.decode())))
        self.assertEqual(unfiltered_rows[1][3:], ["2", "60.00"])
        self.assertEqual(filtered_rows[1][3:], ["1", "10.00"])


class PlantProfilePageContextTest(TestCase):
    def setUp(self):
        self.client = Client()
        self.plant = PlantProfile.objects.create(
            latin_name="Abies balsamea",
            is_active=True,
        )
        self.narrative = PlantNarrative.objects.create(
            plant_profile=self.plant,
            description="Narrative for profile page context test.",
            published=True,
        )
        self.url = reverse("plant-profile-page", kwargs={"pk": self.plant.pk})

    def test_context_contains_plant_narratives(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertIn("plant_narratives", response.context)
        narratives = response.context["plant_narratives"]
        self.assertIn(self.narrative, narratives)


class AdminOrderManagementFilterTest(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = ProjectUser.objects.create_user(
            username="order-manager",
            password="test-pass-123",
        )
        shop_manager_group, _ = Group.objects.get_or_create(name="Shop Manager")
        self.user.groups.add(shop_manager_group)
        self.client.force_login(self.user)

        self.application = OrderSeedApplication.objects.create(
            seed_application="Personal Garden"
        )

        self.customer_one = Customer.objects.create(
            first_name="John",
            last_name="Smith",
            email="john@example.com",
            address="1 Main St",
            city="Ottawa",
            province="ON",
            postal_code="A1A1A1",
            application=self.application,
        )
        self.customer_two = Customer.objects.create(
            first_name="Alice",
            last_name="Brown",
            email="alice@example.com",
            address="2 Main St",
            city="Ottawa",
            province="ON",
            postal_code="B2B2B2",
            application=self.application,
        )

        self.order_processing = Order.objects.create(
            customer=self.customer_one,
            status="processing",
        )
        self.order_completed = Order.objects.create(
            customer=self.customer_two,
            status="completed",
        )

        Order.objects.filter(pk=self.order_processing.pk).update(
            order_date=timezone.make_aware(datetime(2025, 6, 1, 12, 0, 0))
        )
        Order.objects.filter(pk=self.order_completed.pk).update(
            order_date=timezone.make_aware(datetime(2024, 6, 1, 12, 0, 0))
        )

        self.order_processing.refresh_from_db()
        self.order_completed.refresh_from_db()

    def test_order_management_renders_filter_form(self):
        with override("en"):
            url = reverse("admin-order-management-page")

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="status"')
        self.assertContains(response, 'name="order_year"')
        self.assertContains(response, 'name="customer_first_name"')
        self.assertContains(response, 'name="customer_last_name"')

    def test_filter_by_status(self):
        with override("en"):
            url = reverse("admin-order-management-page")

        response = self.client.get(url, {"status": "completed"})

        self.assertEqual(response.status_code, 200)
        orders = list(response.context["page_obj"].object_list)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0].id, self.order_completed.id)

    def test_filter_by_order_year(self):
        with override("en"):
            url = reverse("admin-order-management-page")

        response = self.client.get(url, {"order_year": "2025"})

        self.assertEqual(response.status_code, 200)
        orders = list(response.context["page_obj"].object_list)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0].id, self.order_processing.id)

    def test_filter_by_customer_name(self):
        with override("en"):
            url = reverse("admin-order-management-page")

        response = self.client.get(url, {"customer_last_name": "bro", "status": ""})

        self.assertEqual(response.status_code, 200)
        orders = list(response.context["page_obj"].object_list)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0].id, self.order_completed.id)

    @patch("project.views.generate_filtered_orders_pdf_task.delay")
    def test_filtered_pdf_enqueue_uses_active_filters(self, mock_delay):
        mock_delay.return_value.id = "task-filtered-123"
        with override("en"):
            enqueue_url = reverse("admin-order-filtered-to-pdf")
            download_url = reverse(
                "admin-order-filtered-pdf-download",
                kwargs={"task_id": "task-filtered-123"},
            )

        response = self.client.get(enqueue_url, {"status": "completed"}, follow=True)

        self.assertEqual(response.status_code, 200)
        mock_delay.assert_called_once_with(
            filter_params={"status": "completed", "pdf_status": "not_printed"},
            generated_by_user_id=self.user.id,
        )

        messages = [str(message) for message in response.context["messages"]]
        self.assertTrue(
            any(
                "Filtered-orders PDF generation started." in message
                for message in messages
            )
        )
        self.assertTrue(any(download_url in message for message in messages))


class AdminFilteredOrdersPdfAsyncTest(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = ProjectUser.objects.create_user(
            username="filtered-manager",
            password="test-pass-123",
        )
        library_manager_group, _ = Group.objects.get_or_create(name="Library Manager")
        self.user.groups.add(library_manager_group)
        self.client.force_login(self.user)

    @patch("project.views.AsyncResult")
    def test_filtered_pdf_download_not_ready_redirects_with_message(
        self,
        mock_async_result,
    ):
        mock_async_result.return_value.ready.return_value = False
        with override("en"):
            download_url = reverse(
                "admin-order-filtered-pdf-download", kwargs={"task_id": "task-123"}
            )
            order_management_url = reverse("admin-order-management-page")

        response = self.client.get(download_url)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, order_management_url)

        messages = [
            str(message)
            for message in django_messages.get_messages(response.wsgi_request)
        ]
        self.assertTrue(
            any(
                "Filtered-orders PDF is still generating." in message
                for message in messages
            )
        )

    @patch("project.views.default_storage.open")
    @patch("project.views.default_storage.exists")
    @patch("project.views.AsyncResult")
    def test_filtered_pdf_download_ready_returns_pdf_response(
        self,
        mock_async_result,
        mock_exists,
        mock_open,
    ):
        mock_task = mock_async_result.return_value
        mock_task.ready.return_value = True
        mock_task.failed.return_value = False
        mock_task.result = "generated/filtered-orders/filtered_orders_task-123.pdf"
        mock_exists.return_value = True
        mock_open.return_value = io.BytesIO(b"%PDF-1.4\n")
        with override("en"):
            download_url = reverse(
                "admin-order-filtered-pdf-download", kwargs={"task_id": "task-123"}
            )

        response = self.client.get(download_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("Filtered_Orders.pdf", response["Content-Disposition"])


class AdminOrderDetailPdfTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = ProjectUser.objects.create_user(username="detail-pdf-manager")
        shop_manager_group, _ = Group.objects.get_or_create(name="Shop Manager")
        self.user.groups.add(shop_manager_group)
        self.order = SimpleNamespace(id=123, pk=123)

    @patch("project.views.utils.order_to_pdf")
    @patch("project.views.models.Order.objects")
    def test_admin_order_detail_pdf_uses_order_detail_url_for_barcode(
        self,
        mock_order_objects,
        mock_order_to_pdf,
    ):
        mock_order_to_pdf.return_value = b"%PDF-1.4\n"
        mock_queryset = mock_order_objects.select_related.return_value
        mock_queryset.prefetch_related.return_value.get.return_value = self.order
        pdf_url = reverse("admin-order-detail-pdf", kwargs={"pk": self.order.pk})

        request = self.factory.get(pdf_url)
        request.user = self.user
        expected_absolute_url = request.build_absolute_uri(
            reverse("admin-order-detail-page", kwargs={"pk": self.order.pk})
        )

        response = project_views.admin_order_detail_pdf(request, self.order.pk)

        self.assertEqual(response.status_code, 200)
        mock_order_to_pdf.assert_called_once()
        self.assertEqual(mock_order_to_pdf.call_args.args[0].id, self.order.id)
        self.assertEqual(
            mock_order_to_pdf.call_args.kwargs["order_detail_url"],
            expected_absolute_url,
        )


class AdminOrderBarcodeScanPageTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = ProjectUser.objects.create_user(username="barcode-scan-manager")
        shop_manager_group, _ = Group.objects.get_or_create(name="Shop Manager")
        self.user.groups.add(shop_manager_group)

    def test_scan_page_renders_autofocus_input(self):
        request = self.factory.get(reverse("admin-order-barcode-scan-page"))
        request.user = self.user

        response = project_views.admin_order_barcode_scan_page(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "autofocus")

    def test_scan_page_redirects_absolute_order_detail_url(self):
        detail_path = reverse("admin-order-detail-page", kwargs={"pk": 123})
        request = self.factory.post(
            reverse("admin-order-barcode-scan-page"),
            data={"barcode_value": f"http://testserver{detail_path}"},
        )
        request.user = self.user

        response = project_views.admin_order_barcode_scan_page(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, detail_path)


class AdminOrderScanImportWorkflowTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = ProjectUser.objects.create_user(username="scan-import-manager")
        shop_manager_group, _ = Group.objects.get_or_create(name="Shop Manager")
        self.user.groups.add(shop_manager_group)

    def _build_post_request(self, url, data):
        request = self.factory.post(url, data=data)
        request.user = self.user
        request._messages = MagicMock()
        return request

    def test_parse_scanned_order_payload_extracts_ids_and_invalid_entries(self):
        raw_payload = "\n".join(
            [
                "101",
                "http://testserver/en-us/admin-order-detail-page/202/",
                "invalid-value",
                "101",
            ]
        )

        order_ids, invalid_entries = project_views._parse_scanned_order_payload(
            raw_payload
        )

        self.assertEqual(order_ids, [101, 202])
        self.assertEqual(invalid_entries, ["invalid-value"])

    @patch("project.views.models.Order.objects.filter")
    def test_processing_orders_are_closable_in_scan_preview(self, mock_filter):
        order_qs = MagicMock()
        order_qs.values.return_value = [{"id": 101, "status": "processing"}]
        mock_filter.return_value = order_qs

        preview = project_views._build_order_scan_import_preview("101", "scan.txt")

        self.assertEqual(preview["closable_order_ids"], [101])

    @patch("project.views.messages.success")
    @patch("project.views.signing.loads")
    @patch("project.views.models.OrderScanImportAudit.objects.create")
    @patch("project.views.models.Order.objects.filter")
    def test_confirm_import_closes_processing_orders_and_writes_audit(
        self,
        mock_filter,
        mock_create_audit,
        mock_signing_loads,
        mock_success_message,
    ):
        preview_payload = {
            "source_filename": "scanner-export.txt",
            "raw_payload": "101\n102",
            "parsed_order_ids": [101, 102],
            "invalid_entries": [],
            "closable_order_ids": [101, 102],
            "already_closed_order_ids": [],
            "skipped_order_ids": [],
            "missing_order_ids": [],
        }
        mock_signing_loads.return_value = preview_payload

        processing_qs = MagicMock()
        processing_qs.values_list.return_value = [101, 102]
        update_qs = MagicMock()
        mock_filter.side_effect = [processing_qs, update_qs]

        request = self._build_post_request(
            reverse("admin-order-scan-import-page"),
            {
                "action": "confirm",
                "preview_payload": "signed-preview",
            },
        )
        expected_redirect = reverse("admin-order-management-page")

        response = project_views.admin_order_scan_import_page(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, expected_redirect)
        mock_filter.assert_any_call(id__in=[101, 102], status="processing")
        mock_filter.assert_any_call(id__in=[101, 102])
        update_qs.update.assert_called_once_with(status="completed")
        mock_create_audit.assert_called_once_with(
            imported_by=self.user,
            source_filename="scanner-export.txt",
            raw_payload="101\n102",
            parsed_order_ids=[101, 102],
            closed_order_ids=[101, 102],
            already_closed_order_ids=[],
            skipped_order_ids=[],
            missing_order_ids=[],
            invalid_entries=[],
        )
        mock_success_message.assert_called_once()


class ProjectUserEmailValidationTest(TestCase):
    def setUp(self):
        manager = ProjectUser.objects.create_user(username="access-manager")
        group, _ = Group.objects.get_or_create(name="Access Administrator")
        manager.groups.add(group)
        self.client.force_login(manager)
        self.existing = ProjectUser.objects.create_user(
            username="existing", email="Existing@example.com", password="old-password"
        )
        self.target = ProjectUser.objects.create_user(
            username="target", email="target@example.com", password="old-password"
        )
        with override("en"):
            self.add_url = reverse("project-user-add")
            self.update_url = reverse("project-user-update", args=[self.target.pk])

    def test_create_rejects_duplicate_email_case_insensitively(self):
        response = self.client.post(
            self.add_url,
            {
                "username": "new-user",
                "email": " EXISTING@EXAMPLE.COM ",
                "password": "new-password",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].has_error("email", "duplicate"))
        self.assertContains(response, "A user with this email address already exists.")
        self.assertFalse(ProjectUser.objects.filter(username="new-user").exists())

    def test_update_rejects_duplicate_email_without_changing_user(self):
        response = self.client.post(
            self.update_url,
            {
                "username": "target",
                "email": "EXISTING@example.com",
                "password": "new-password",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].has_error("email", "duplicate"))
        self.target.refresh_from_db()
        self.assertEqual(self.target.email, "target@example.com")
        self.assertTrue(self.target.check_password("old-password"))

    def test_update_can_keep_email_and_password_without_reentering_password(self):
        old_password = self.target.password
        response = self.client.get(self.update_url)
        self.assertNotContains(response, old_password)
        self.assertContains(
            response, "New password (leave blank to keep the current password)"
        )
        response = self.client.post(
            self.update_url,
            {"username": "target", "email": "TARGET@EXAMPLE.COM", "first_name": "New"},
        )
        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertEqual(self.target.first_name, "New")
        self.assertEqual(self.target.password, old_password)

    def test_update_can_change_email_without_changing_password(self):
        response = self.client.post(
            self.update_url, {"username": "target", "email": "new@example.com"}
        )
        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertEqual(self.target.email, "new@example.com")
        self.assertTrue(self.target.check_password("old-password"))

    def test_create_and_update_can_set_passwords(self):
        response = self.client.post(
            self.add_url,
            {
                "username": "new-user",
                "email": "new@example.com",
                "password": "new-password",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            ProjectUser.objects.get(username="new-user").check_password("new-password")
        )
        response = self.client.post(
            self.update_url,
            {
                "username": "target",
                "email": "target@example.com",
                "password": "changed-password",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertTrue(self.target.check_password("changed-password"))

    def test_duplicate_email_error_is_translated(self):
        with override("fr"):
            url = reverse("project-user-add")
            response = self.client.post(
                url,
                {
                    "username": "new-user",
                    "email": "EXISTING@example.com",
                    "password": "new-password",
                },
            )
        self.assertContains(
            response, "Un utilisateur avec cette adresse courriel existe déjà."
        )

    def test_duplicate_email_race_is_reported_on_create_and_update(self):
        validate = project_views.forms.ProjectUserForm.validate_email_unique
        cases = [
            (self.add_url, {"username": "new-user", "password": "new-password"}),
            (self.update_url, {"username": "target", "password": "new-password"}),
        ]
        for url, data in cases:
            with self.subTest(url=url):
                checks = []

                def validate_after_initial_check(form, email, checks=checks):
                    checks.append(email)
                    if len(checks) > 1:
                        validate(form, email)

                with patch.object(
                    project_views.forms.ProjectUserForm,
                    "validate_email_unique",
                    new=validate_after_initial_check,
                ):
                    response = self.client.post(
                        url, {**data, "email": "EXISTING@example.com"}
                    )
                self.assertEqual(response.status_code, 200)
                self.assertTrue(
                    response.context["form"].has_error("email", "duplicate")
                )
                self.assertEqual(len(checks), 2)
        self.target.refresh_from_db()
        self.assertEqual(self.target.email, "target@example.com")
        self.assertFalse(ProjectUser.objects.filter(username="new-user").exists())

    def test_unrelated_integrity_error_is_not_mislabeled_as_duplicate_email(self):
        with patch.object(ProjectUser, "save", side_effect=IntegrityError("other")):
            with self.assertRaisesRegex(IntegrityError, "other"):
                self.client.post(
                    self.add_url,
                    {
                        "username": "new-user",
                        "email": "new@example.com",
                        "password": "new-password",
                    },
                )

    def test_duplicate_username_race_still_reports_username_error(self):
        with patch.object(project_views.forms.ProjectUserForm, "validate_unique"):
            response = self.client.post(
                self.add_url,
                {
                    "username": "existing",
                    "email": "new@example.com",
                    "password": "new-password",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].has_error("username", "unique"))

    def test_blank_emails_remain_allowed_for_multiple_users(self):
        response = self.client.post(
            self.add_url, {"username": "without-email", "password": "new-password"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ProjectUser.objects.get(username="without-email").email, "")
        response = self.client.post(
            self.update_url, {"username": "target", "email": ""}
        )
        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertEqual(self.target.email, "")


class AddToCartLimitTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.application = OrderSeedApplication.objects.create(
            seed_application="Personal Garden", priority=1
        )
        self.customer = Customer.objects.create(
            first_name="Jane",
            last_name="Doe",
            email="jane@example.com",
            address="1 Main St",
            city="Ottawa",
            province="ON",
            postal_code="A1A1A1",
            application=self.application,
        )
        self.plant = PlantProfile.objects.create(latin_name="Abies balsamea")
        self.url = reverse("add-to-cart", kwargs={"pk": self.plant.pk})
        self.request = self.factory.post(
            self.url,
            data={"quantity": 26},
            HTTP_HX_REQUEST="true",
        )
        SessionMiddleware(lambda request: None).process_request(self.request)
        self.request.session["customer_id"] = self.customer.id
        self.request.session.save()
        self.request.user = AnonymousUser()
        self.request._messages = FallbackStorage(self.request)
        self.request.library_settings = type(
            "LibrarySettings",
            (),
            {"is_shop_open": True, "is_accepting_donations": True},
        )()

    def test_adding_past_limit_is_rejected_with_htmx_message(self):
        response = project_views.add_to_cart(self.request, self.plant.pk)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["HX-Trigger"], '{"cartChanged": 0}')
        self.assertEqual(response.headers["HX-Retarget"], "#cart-messages")
        self.assertContains(response, 'aria-label="Close"')
        self.assertNotContains(
            response, "The shop is currently open for online orders!"
        )
        self.assertContains(
            response,
            "You can only order up to 25 items with your current application.",
        )
        self.assertFalse(ShoppingCart.objects.filter(customer=self.customer).exists())

    def test_adding_past_limit_keeps_existing_cart_and_redirects(self):
        cart_item = ShoppingCart.objects.create(
            customer=self.customer, plant_profile=self.plant, quantity=24
        )
        self.request.META.pop("HTTP_HX_REQUEST")
        response = project_views.add_to_cart(self.request, self.plant.pk)

        self.assertEqual(response.status_code, 302)
        cart_item.refresh_from_db()
        self.assertEqual(cart_item.quantity, 24)
        self.assertIn(
            "You can only order up to 25 items with your current application.",
            [str(message) for message in django_messages.get_messages(self.request)],
        )

    def test_adding_exactly_the_limit_succeeds(self):
        self.request.POST = self.request.POST.copy()
        self.request.POST["quantity"] = "25"
        response = project_views.add_to_cart(self.request, self.plant.pk)

        self.assertEqual(response.headers["HX-Trigger"], '{"cartChanged": 25}')
        self.assertEqual(response.headers["HX-Retarget"], "#cart-messages")
        self.assertContains(
            response,
            "You have reached the maximum of 25 items for your current application.",
        )
        self.assertEqual(ShoppingCart.objects.get(customer=self.customer).quantity, 25)

    def test_unlimited_application_can_add_past_limit(self):
        self.application.priority = 0
        self.application.has_max_items = False
        self.application.save(update_fields=["priority", "has_max_items"])

        response = project_views.add_to_cart(self.request, self.plant.pk)

        self.assertEqual(response.headers["HX-Trigger"], '{"cartChanged": 26}')
        self.assertEqual(ShoppingCart.objects.get(customer=self.customer).quantity, 26)
        self.assertNotContains(response, "You can only order up to")

    def test_updating_past_limit_uses_same_message_and_keeps_quantity(self):
        cart_item = ShoppingCart.objects.create(
            customer=self.customer, plant_profile=self.plant, quantity=1
        )
        response = project_views.update_cart_item(self.request, self.plant.pk)

        self.assertEqual(response.status_code, 302)
        cart_item.refresh_from_db()
        self.assertEqual(cart_item.quantity, 1)
        self.assertIn(
            "You can only order up to 25 items with your current application.",
            [str(message) for message in django_messages.get_messages(self.request)],
        )

    def test_unlimited_application_can_update_past_limit(self):
        self.application.priority = 0
        self.application.has_max_items = False
        self.application.save(update_fields=["priority", "has_max_items"])
        cart_item = ShoppingCart.objects.create(
            customer=self.customer, plant_profile=self.plant, quantity=1
        )
        response = project_views.update_cart_item(self.request, self.plant.pk)

        self.assertEqual(response.status_code, 302)
        cart_item.refresh_from_db()
        self.assertEqual(cart_item.quantity, 26)

    def test_add_limit_counts_other_cart_items(self):
        other = PlantProfile.objects.create(latin_name="Betula papyrifera")
        ShoppingCart.objects.create(
            customer=self.customer, plant_profile=other, quantity=24
        )
        self.request.POST = self.request.POST.copy()
        self.request.POST["quantity"] = "2"

        response = project_views.add_to_cart(self.request, self.plant.pk)

        self.assertEqual(response.headers["HX-Trigger"], '{"cartChanged": 24}')
        self.assertContains(
            response,
            "You can only order up to 25 items with your current application.",
        )
        self.assertFalse(
            ShoppingCart.objects.filter(
                customer=self.customer, plant_profile=self.plant
            ).exists()
        )

    def test_get_at_limit_does_not_increase_existing_quantity(self):
        cart_item = ShoppingCart.objects.create(
            customer=self.customer, plant_profile=self.plant, quantity=25
        )
        self.request.method = "GET"
        response = project_views.add_to_cart(self.request, self.plant.pk)

        self.assertEqual(response.headers["HX-Trigger"], '{"cartChanged": 25}')
        self.assertContains(
            response,
            "You can only order up to 25 items with your current application.",
        )
        cart_item.refresh_from_db()
        self.assertEqual(cart_item.quantity, 25)

    def test_rejected_add_displays_french_limit_message(self):
        with override("fr"):
            response = project_views.add_to_cart(self.request, self.plant.pk)
        self.assertContains(
            response,
            "Vous pouvez commander un maximum de 25 articles selon votre utilisation actuelle.",
        )
        self.assertContains(response, 'aria-label="Fermer"')

    @patch("project.views.utils.add_to_cart", return_value=None)
    def test_other_add_failure_uses_generic_message(self, add):
        self.request.POST = self.request.POST.copy()
        self.request.POST["quantity"] = "1"
        response = project_views.add_to_cart(self.request, self.plant.pk)
        self.assertContains(response, "Could not add 1 Abies balsamea to cart.")
        self.assertNotContains(response, "You can only order up to")

    def test_cart_displays_quantity_update_and_limit_notice(self):
        ShoppingCart.objects.create(
            customer=self.customer, plant_profile=self.plant, quantity=1
        )
        with override("en"):
            response = project_views.shopping_cart(self.request)
        self.assertContains(
            response,
            "Please review your order to confirm quantities. To change the quantity "
            "of a species, select the quantity, then press update.",
        )
        self.assertContains(response, "maximum of 25 seed envelopes")

    def test_cart_does_not_display_limit_for_unlimited_application(self):
        self.application.has_max_items = False
        self.application.save(update_fields=["has_max_items"])
        ShoppingCart.objects.create(
            customer=self.customer, plant_profile=self.plant, quantity=1
        )
        with override("en"):
            response = project_views.shopping_cart(self.request)
        self.assertContains(response, "Please review your order")
        self.assertNotContains(response, "maximum of 25 seed envelopes")

    def test_cart_displays_quantity_notice_in_french(self):
        ShoppingCart.objects.create(
            customer=self.customer, plant_profile=self.plant, quantity=1
        )
        with override("fr"):
            response = project_views.shopping_cart(self.request)
        self.assertContains(
            response, "Veuillez vérifier les quantités de votre commande"
        )
        self.assertContains(response, "25 enveloppes de semences")


class OrderSeedApplicationLimitAdminTest(TestCase):
    def setUp(self):
        manager = ProjectUser.objects.create_user(username="application-limit-manager")
        group, _ = Group.objects.get_or_create(name="Library Manager")
        manager.groups.add(group)
        self.client.force_login(manager)
        self.application = OrderSeedApplication.objects.create(
            seed_application="Example", priority=1, has_max_items=True
        )
        with override("en"):
            self.list_url = reverse("admin-order-seed-application-page")
            self.add_url = reverse("admin-order-seed-application-add")
            self.edit_url = reverse(
                "admin-order-seed-application-update", args=[self.application.pk]
            )

    def test_admin_lists_and_edits_limit(self):
        response = self.client.get(self.list_url)
        self.assertContains(response, "Limit cart items")
        self.assertTrue(
            next(
                item["has_max_items"]
                for item in response.context["object_list"]
                if item["id"] == self.application.pk
            )
        )
        response = self.client.get(self.edit_url)
        self.assertContains(response, 'name="has_max_items"')
        self.assertTrue(response.context["form"]["has_max_items"].value())
        response = self.client.post(
            self.edit_url, {"seed_application": "Example", "priority": 1}
        )
        self.assertEqual(response.status_code, 302)
        self.application.refresh_from_db()
        self.assertFalse(self.application.has_max_items)
        self.assertContains(self.client.get(self.list_url), "<td>No</td>")
        self.client.post(
            self.edit_url,
            {"seed_application": "Example", "priority": 1, "has_max_items": "on"},
        )
        self.application.refresh_from_db()
        self.assertTrue(self.application.has_max_items)

    def test_new_application_defaults_to_limited_and_can_be_unlimited(self):
        response = self.client.get(self.add_url)
        self.assertTrue(response.context["form"]["has_max_items"].value())
        self.client.post(self.add_url, {"seed_application": "Unlimited", "priority": 0})
        self.assertFalse(
            OrderSeedApplication.objects.get(seed_application="Unlimited").has_max_items
        )
        self.client.post(
            self.add_url,
            {"seed_application": "Limited", "priority": 1, "has_max_items": "on"},
        )
        self.assertTrue(
            OrderSeedApplication.objects.get(seed_application="Limited").has_max_items
        )
