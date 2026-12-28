from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase

from project.email_security import email_hash
from project.models import Customer, OrderSeedApplication, PlantProfile, ProjectUser


class OrderSeedApplicationLimitMigrationTest(TransactionTestCase):
    def test_existing_priorities_preserve_cart_limit(self):
        before = ("project", "0157_alter_shoppingcart_options_alter_order_status")
        after = ("project", "0158_orderseedapplication_has_max_items")
        executor = MigrationExecutor(connection)
        executor.migrate([before])
        self.addCleanup(lambda: MigrationExecutor(connection).migrate([after]))
        old_model = executor.loader.project_state([before]).apps.get_model(
            "project", "OrderSeedApplication"
        )
        for priority in (0, 1, 2):
            old_model.objects.create(
                seed_application=f"Migration priority {priority}", priority=priority
            )

        executor = MigrationExecutor(connection)
        executor.migrate([after])
        model = executor.loader.project_state([after]).apps.get_model(
            "project", "OrderSeedApplication"
        )
        self.assertEqual(
            list(
                model.objects.filter(seed_application__startswith="Migration priority")
                .order_by("priority")
                .values_list("priority", "has_max_items")
            ),
            [(0, True), (1, False), (2, True)],
        )


class PlantProfileSearchTest(TestCase):
    """Test suite for PlantProfile search functionality.

    This TestCase class verifies the search_plant_name functionality in the PlantProfile model,
    testing searches across latin_name, english_name, and french_name fields.
    """

    def setUp(self):
        """Set up test data with sample plant profiles."""
        self.plant1 = PlantProfile.objects.create(
            latin_name="Acer rubrum",
            english_name="Red Maple",
            french_name="Érable rouge",
        )
        self.plant2 = PlantProfile.objects.create(
            latin_name="Quercus alba",
            english_name="White Oak",
            french_name="Chêne blanc",
        )
        self.plant3 = PlantProfile.objects.create(
            latin_name="Acer saccharum",
            english_name="Sugar Maple",
            french_name="Érable à sucre",
        )

    def test_search_by_latin_name(self):
        """Test searching plants by Latin name."""
        results = PlantProfile.search_plant.plant_name("Acer")
        self.assertEqual(results.count(), 2)
        self.assertIn(self.plant1, results)
        self.assertIn(self.plant3, results)

    def test_search_by_english_name(self):
        """Test searching plants by English name."""
        results = PlantProfile.search_plant.plant_name("Maple")
        self.assertEqual(results.count(), 2)
        self.assertIn(self.plant1, results)
        self.assertIn(self.plant3, results)

    def test_search_by_french_name(self):
        """Test searching plants by French name."""
        results = PlantProfile.search_plant.plant_name("Érable")
        self.assertEqual(results.count(), 2)
        self.assertIn(self.plant1, results)
        self.assertIn(self.plant3, results)

    def test_case_insensitive_search(self):
        """Test that search is case insensitive."""
        results = PlantProfile.search_plant.plant_name("maple")
        self.assertEqual(results.count(), 2)
        self.assertIn(self.plant1, results)
        self.assertIn(self.plant3, results)

    def test_partial_match_search(self):
        """Test searching with partial text matches."""
        results = PlantProfile.search_plant.plant_name("blanc")
        self.assertEqual(results.count(), 1)
        self.assertIn(self.plant2, results)

    def test_no_results_search(self):
        """Test searching with text that should return no results."""
        results = PlantProfile.search_plant.plant_name("Pinaceae")
        self.assertEqual(results.count(), 0)


class EmailHardeningModelTest(TestCase):
    def setUp(self):
        self.application = OrderSeedApplication.objects.create(
            seed_application="Test Application",
            priority=1,
        )

    def test_customer_email_property_and_hash_lookup(self):
        customer = Customer.objects.create(
            first_name="Jane",
            last_name="Doe",
            email="Jane.Doe@Example.org",
            address="1 Main St",
            city="Ottawa",
            province="ON",
            postal_code="K1A1A1",
            application=self.application,
        )

        # Email is normalized and retrieved from encrypted storage.
        self.assertEqual(customer.email, "jane.doe@example.org")
        self.assertTrue(customer.email_encrypted)
        self.assertTrue(customer.email_hash)

        found = Customer.objects.get(email_hash=email_hash("JANE.DOE@example.ORG"))
        self.assertEqual(found.id, customer.id)

    def test_project_user_hash_lookup_and_unique_hash_constraint(self):
        user = ProjectUser.objects.create_user(
            username="alpha",
            email="Alpha.User@Example.org",
            password="test-pass-123",
        )

        self.assertTrue(user.email_hash)
        self.assertEqual(
            ProjectUser.objects.get(email_hash=email_hash("alpha.user@example.org")).id,
            user.id,
        )

        with self.assertRaises(IntegrityError):
            ProjectUser.objects.create_user(
                username="beta",
                email="ALPHA.USER@example.org",
                password="test-pass-123",
            )

    def test_customer_safe_email_returns_empty_string_for_invalid_token(self):
        customer = Customer.objects.create(
            first_name="Broken",
            last_name="Token",
            email="broken.token@example.org",
            address="12 Broken Key Street",
            city="Ottawa",
            province="ON",
            postal_code="K1A1A1",
            application=self.application,
        )
        Customer.objects.filter(pk=customer.pk).update(email_encrypted="not-a-token")
        customer.refresh_from_db()

        self.assertEqual(customer.safe_email, "")
