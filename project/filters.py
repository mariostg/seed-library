import re
from unicodedata import normalize

import django_filters
from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from project import models, utils


class PlantImageFilter(django_filters.FilterSet):
    """Filters used on plant image search form"""

    any_plant_name = django_filters.CharFilter(
        method="filter_any_name",
        strip=False,
    )

    def filter_any_name(self, queryset, name, value):
        return queryset.filter(
            Q(plant_profile__latin_name__icontains=value)
            | Q(plant_profile__english_name__icontains=value)
            | Q(plant_profile__french_name__icontains=value)
        )

    class Meta:
        model = models.PlantImage
        fields = [
            "plant_profile__latin_name",
        ]


class PlantProfileFilter(django_filters.FilterSet):
    """Filters used on plant profile search form"""

    any_plant_name = django_filters.CharFilter(
        method="filter_normalized_plant_name",
        strip=False,
    )

    non_native_name = django_filters.CharFilter(
        method="filter_non_native_name",
        strip=False,
    )

    seed_availability = django_filters.CharFilter(
        method="filter_seed_availability",
    )

    accepting_seed = django_filters.CharFilter(
        method="filter_accepting_seed",
    )

    no_stratification_required = django_filters.CharFilter(
        method="filter_no_stratification_required",
    )

    native_to_ottawa_region = django_filters.CharFilter(
        method="filter_boolean",
    )
    beginner_friendly = django_filters.CharFilter(
        method="filter_boolean",
    )
    bird_friendly = django_filters.CharFilter(
        method="filter_boolean",
    )
    pollinator_garden = django_filters.CharFilter(
        method="filter_boolean",
    )
    butterfly_host = django_filters.CharFilter(
        method="filter_boolean",
    )
    bee_host = django_filters.CharFilter(
        method="filter_boolean",
    )
    boulevard_garden_tolerant = django_filters.CharFilter(
        method="filter_boolean",
    )
    hedge = django_filters.CharFilter(
        method="filter_boolean",
    )
    container_suitable = django_filters.CharFilter(
        method="filter_boolean",
    )
    drought_tolerant = django_filters.CharFilter(
        method="filter_boolean",
    )
    germinate_easy = django_filters.CharFilter(
        method="filter_boolean",
    )
    starter_pack = django_filters.CharFilter(
        method="filter_starter_pack",
    )

    ground_cover = django_filters.CharFilter(
        method="filter_boolean",
    )
    rock_garden = django_filters.CharFilter(
        method="filter_boolean",
    )
    rain_garden = django_filters.CharFilter(
        method="filter_boolean",
    )
    school_garden = django_filters.CharFilter(
        method="filter_boolean",
    )
    woodland_garden = django_filters.CharFilter(
        method="filter_boolean",
    )
    row_garden = django_filters.CharFilter(
        method="filter_row_garden",
    )
    does_not_spread = django_filters.CharFilter(
        method="filter_boolean",
    )
    annual = django_filters.CharFilter(
        method="filter_lifespan",
    )
    biennial = django_filters.CharFilter(
        method="filter_lifespan",
    )
    perennial = django_filters.CharFilter(
        method="filter_lifespan",
    )
    spring_ephemeral = django_filters.CharFilter(
        method="filter_boolean",
    )
    self_seeding = django_filters.CharFilter(
        method="filter_boolean",
    )
    septic_tank_safe = django_filters.CharFilter(
        method="filter_boolean",
    )
    wetland_garden = django_filters.CharFilter(
        method="filter_boolean",
    )
    grasp_candidate = django_filters.CharFilter(
        method="filter_boolean",
    )
    endangered_species = django_filters.CharFilter(
        method="filter_endangered_species",
    )

    bloom_colour = django_filters.CharFilter(
        method="filter_bloom_colour",
    )

    growth_habit = django_filters.CharFilter(
        method="filter_growth_habit",
    )

    hummingbird_friendly = django_filters.CharFilter(
        method="filter_boolean",
    )
    rabbit_tolerant = django_filters.CharFilter(
        method="filter_boolean",
    )
    deer_tolerant = django_filters.CharFilter(
        method="filter_boolean",
    )
    acidic_soil_tolerant = django_filters.CharFilter(
        method="filter_boolean",
    )
    juglone_tolerant = django_filters.CharFilter(
        method="filter_boolean",
    )
    keystones_species = django_filters.CharFilter(
        method="filter_boolean",
    )
    limestone_tolerant = django_filters.CharFilter(
        method="filter_boolean",
    )
    nitrogen_fixer = django_filters.CharFilter(
        method="filter_boolean",
    )
    produces_burs = django_filters.CharFilter(
        method="filter_excludes",
    )

    exclude_toxic = django_filters.CharFilter(
        method="filter_excludes_toxic",
    )

    foot_traffic_tolerant = django_filters.CharFilter(
        method="filter_boolean",
    )
    salt_tolerant = django_filters.CharFilter(
        method="filter_boolean",
    )
    sand_tolerant = django_filters.CharFilter(
        method="filter_boolean",
    )
    shoreline_rehab = django_filters.CharFilter(
        method="filter_boolean",
    )
    transplantation_tolerant = django_filters.CharFilter(
        method="filter_boolean",
    )
    latin_name = django_filters.CharFilter(
        method="filter_icontains",
    )
    english_name = django_filters.CharFilter(
        method="filter_icontains",
    )
    french_name = django_filters.CharFilter(
        method="filter_icontains",
    )

    bloom_start = django_filters.ChoiceFilter(
        choices=utils.MONTHS,
        method="filter_gte",
    )
    bloom_end = django_filters.ChoiceFilter(
        choices=utils.MONTHS,
        method="filter_lte",
    )
    harvesting_start = django_filters.ChoiceFilter(
        choices=utils.MONTHS,
        method="filter_harvesting_start",
    )

    max_height = django_filters.NumberFilter(
        method="filter_lte",
    )
    max_width = django_filters.NumberFilter(
        method="filter_lte",
    )
    stratification_duration = django_filters.NumberFilter(
        method="filter_stratification_duration",
    )

    full_sun = django_filters.CharFilter(
        method="filter_boolean",
    )
    part_shade = django_filters.CharFilter(
        method="filter_boolean",
    )
    full_shade = django_filters.CharFilter(
        method="filter_boolean",
    )

    moisture_dry = django_filters.CharFilter(
        method="filter_boolean",
    )
    moisture_medium = django_filters.CharFilter(
        method="filter_boolean",
    )
    moisture_wet = django_filters.CharFilter(
        method="filter_boolean",
    )

    cause_skin_rashes = django_filters.CharFilter(
        method="filter_excludes",
    )

    # filter for plants that are native to provinces and territories in Canada.
    # plant is native if any of the is_native_to_* is 'N'
    # Define province/territory codes
    provinces = [
        "AB",
        "BC",
        "MB",
        "NB",
        "NL",
        "NS",
        "NT",
        "NU",
        "ON",
        "PE",
        "QC",
        "SK",
        "YT",
    ]

    # Dynamically create filters for all provinces/territories
    for province in provinces:
        locals()[f"is_native_to_{province}"] = django_filters.CharFilter(
            method="filter_boolean"
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Build ecozone filters at runtime to avoid DB access during module import.
        for ecozone in models.Ecozone.objects.all():
            name = f"ecozone_{ecozone.id}"
            ecozone_filter = django_filters.CharFilter(
                field_name=name, method="filter_ecozones"
            )
            ecozone_filter.model = self.queryset.model
            ecozone_filter.parent = self
            self.filters.setdefault(name, ecozone_filter)

    # Admin Filters
    is_draft = django_filters.CharFilter(
        method="filter_boolean",
    )
    is_active = django_filters.CharFilter(
        # method="filter_excludes",
        method="filter_boolean",
    )
    is_not_active = django_filters.BooleanFilter(
        field_name="is_active",
        lookup_expr="exact",
        exclude=True,  # This inverts the filter
    )

    is_accepted = django_filters.CharFilter(
        method="filter_excludes",
    )

    is_not_accepted = django_filters.BooleanFilter(
        field_name="is_accepted",
        lookup_expr="exact",
        exclude=True,  # This inverts the filter
    )
    has_notice = django_filters.CharFilter(
        method="filter_boolean",
    )

    def filter_ecozones(self, queryset, name, value):
        # check if a given plant is native to the ecozone specified in 'name'
        if value:
            ecozone_id = int(value)
            return queryset.filter(ecozones__id=ecozone_id)
        else:
            return queryset

    def filter_normalized_plant_name(self, queryset, name, value):
        normalized_value = self._normalize_value(value)

        all_plants = queryset.all()
        matching_ids = []

        # Filter manually to handle accents in all name fields
        for plant in all_plants:
            # Check french_name
            if plant.french_name:
                normalized_name = self._normalize_value(plant.french_name)
                if normalized_value in normalized_name:
                    matching_ids.append(plant.id)
                    continue

            # Check latin_name
            if plant.latin_name:
                normalized_name = self._normalize_value(plant.latin_name)
                if normalized_value in normalized_name:
                    matching_ids.append(plant.id)
                    continue

            # Check english_name
            if plant.english_name:
                normalized_name = self._normalize_value(plant.english_name)
                if normalized_value in normalized_name:
                    matching_ids.append(plant.id)
                    continue

        return queryset.filter(id__in=matching_ids)

    def filter_non_native_name(self, queryset, name, value):
        normalized_value = self._normalize_value(value)

        # Prefetch alternatives to avoid an extra DB query for each plant.
        all_plants = queryset.prefetch_related("substitute_for_non_native").all()
        matching_ids = []

        for plant in all_plants:
            for non_native in plant.substitute_for_non_native.all():
                names_to_check = [
                    non_native.latin_name,
                    non_native.english_name,
                    getattr(non_native, "english_name_en", ""),
                    getattr(non_native, "english_name_fr", ""),
                ]
                if any(
                    normalized_value in self._normalize_value(candidate)
                    for candidate in names_to_check
                    if candidate
                ):
                    matching_ids.append(plant.id)
                    break

        return queryset.filter(id__in=matching_ids)

    @staticmethod
    def _normalize_value(value):
        return (
            normalize("NFKD", value).encode("ASCII", "ignore").decode("ASCII").lower()
        )

    def filter_any_name(self, queryset, name, value):
        return queryset.filter(
            Q(**{"latin_name__icontains": value})
            | Q(**{"english_name__icontains": value})
            | Q(**{"french_name__icontains": value})
        )

    def filter_growth_habit(self, queryset, name, value):
        if value:
            growth_id = int(value)
            return queryset.filter(growth_habit__id=growth_id)
        else:
            return queryset

    def filter_harvesting_start(self, queryset, name, value):
        if value:
            return queryset.filter(harvesting_start=value)
        else:
            return queryset.none()

    def filter_stratification_duration(self, queryset, name, value):
        if value >= 0:
            return queryset.filter(
                stratification_duration__stratification_duration=value
            )
        else:
            return queryset.none()

    def filter_no_stratification_required(self, queryset, name, value):
        if value:
            return queryset.filter(
                Q(stratification_duration__isnull=True)
                | Q(stratification_duration__stratification_duration__lte=0),
                double_dormancy=False,
            )
        return queryset

    def filter_endangered_species(self, queryset, name, value):
        endangered_values = (
            "Critically Imperiled",
            "Presumed Extirpated",
            "Imperiled",
            "Vulnerable",
        )
        return queryset.filter(
            conservation_status__conservation_status_en__in=endangered_values
        )

    def filter_excludes_toxic(self, queryset, name, value):
        toxicity_indicator = ("Known to be toxic", "Unknown")
        return queryset.exclude(
            toxicity_indicator__toxicity_indicator_en__in=toxicity_indicator
        )

    def filter_starter_pack(self, queryset, name, value):
        if value == "starter_pack_shade":
            return queryset.filter(starter_pack_shade=True)
        elif value == "starter_pack_sun_dry":
            return queryset.filter(starter_pack_sun_dry=True)
        elif value == "starter_pack_sun_wet":
            return queryset.filter(starter_pack_sun_wet=True)
        else:
            return queryset.none()

    def filter_bloom_colour(self, queryset, name, value):
        if value:
            bloom_colour_id = int(value)
            return queryset.filter(bloom_colour__id=bloom_colour_id)
        else:
            return queryset.none()

    def filter_lifespan(self, queryset, name, value):
        if value:
            return queryset.filter(lifespan__lifespan=value)
        else:
            return queryset.none()

    def filter_seed_availability(self, queryset, name, value):
        if value:
            return queryset.filter(**{name: True})
        else:
            return queryset.exclude(**{name: True})

    def filter_accepting_seed(self, queryset, name, value):
        if value:
            return queryset.filter(**{name: True})
        else:
            return queryset.exclude(**{name: True})

    def filter_icontains(self, queryset, name, value):
        lookup = "__".join([name, "icontains"])
        return queryset.filter(**{lookup: value})

    def filter_lte(self, queryset, name, value):
        if not value:
            return queryset
        lookup = "__".join([name, "lte"])
        return queryset.filter(**{lookup: value})

    def filter_gte(self, queryset, name, value):
        if not value:
            return queryset
        lookup = "__".join([name, "gte"])
        return queryset.filter(**{lookup: value})

    def filter_latin_name(self, queryset, name, value):
        return queryset.filter(**{"latin_name": value})

    def filter_boolean(self, queryset, name, value):
        if value:
            return queryset.filter(**{name: True})
        else:
            return queryset.exclude(**{name: True})

    def filter_excludes(self, queryset, name, value):
        return queryset.filter(**{name: False})

    def filter_row_garden(self, queryset, name, value):
        # filter for plants that have a max height of 2 feet or less
        return queryset.filter(max_height__lte=2)

    class Meta:
        model = models.PlantProfile
        fields = [
            "latin_name",
            "bloom_start",
            "bloom_end",
            "seed_availability",
        ]


class OrderNumberField(forms.CharField):
    """
    Custom form field for handling order numbers and ranges.
    Accepts comma-separated order numbers or ranges (e.g., 3456-3480).
    Returns a list of tuples representing the start and end of each range.
    """

    def clean(self, value):
        """
        Clean and validate the input value for order numbers.

        Args:
            value (str): The input value containing order numbers or ranges.

        Returns:
            list: A list of tuples representing the start and end of each range.

        Raises:
            ValidationError: If the input is invalid.
        """
        value = super().clean(value)
        if not value:
            return []

        parts = value.split(",")
        if len(parts) > 100:
            raise ValidationError(_("Enter at most 100 order numbers or ranges."))

        ranges = []
        for part in parts:
            match = re.fullmatch(r"\s*([0-9]+)\s*(?:-\s*([0-9]+)\s*)?", part)
            if not match:
                raise ValidationError(
                    _(
                        "Enter order numbers separated by commas or ranges such as 3456-3480."
                    )
                )
            numbers = [
                number.lstrip("0") or "0"
                for number in match.groups()
                if number is not None
            ]
            if any(
                len(number) > 19 or int(number) > 9223372036854775807
                for number in numbers
            ):
                raise ValidationError(_("Order numbers are too large."))
            start = int(numbers[0])
            end = int(numbers[-1])
            if start < 1 or end < start:
                raise ValidationError(
                    _(
                        "Order numbers must be positive and ranges must be in ascending order."
                    )
                )
            ranges.append((start, end))
        return ranges


class OrderNumberFilter(django_filters.Filter):
    """
    Custom filter for order numbers using the OrderNumberField.
    """

    field_class = OrderNumberField


def order_filter_params_with_defaults(params):
    """
    Apply default filter parameters for orders.

    Args:
        params (dict): Original filter parameters.

    Returns:
        dict: Filter parameters with defaults applied.
    """
    params = params.copy()
    params.setdefault("status", "processing")
    params.setdefault("pdf_status", "not_printed")
    return params


class OrderFilter(django_filters.FilterSet):
    """
    Filters used on the order management page.

    Provides filtering capabilities for order ID, status, order year,
    customer first and last name, order seed application, and order date range.
    """

    order_id = OrderNumberFilter(
        method="filter_order_id",
        max_length=2000,
    )

    status = django_filters.CharFilter(
        method="filter_status",
    )
    # filter for the year of the order's created_at date
    order_year = django_filters.NumberFilter(
        field_name="order_date",
        lookup_expr="year",
    )

    # filter for customer first name
    customer_first_name = django_filters.CharFilter(
        field_name="customer__first_name",
        lookup_expr="icontains",
    )

    # filter for customer last name
    customer_last_name = django_filters.CharFilter(
        field_name="customer__last_name",
        lookup_expr="icontains",
    )

    order_seed_application = django_filters.ModelChoiceFilter(
        field_name="customer__application",
        queryset=models.OrderSeedApplication.objects.all(),
    )

    def validate_order_seed_application(self):
        """
        Validate the order seed application filter.

        Raises:
            ValueError: If the order seed application filter is invalid.
        """
        if "order_seed_application" in self.form.errors:
            raise ValueError("Invalid order seed application filter")

    def validate_order_number(self):
        """
        Validate the order number filter.

        Raises:
            ValueError: If the order number filter is invalid.
        """
        if "order_id" in self.form.errors:
            raise ValueError("Invalid order number filter")

    def filter_order_id(self, queryset, name, value):
        """
        Filter the queryset based on the order ID(s) provided.

        Args:
            queryset (QuerySet): The initial queryset.
            name (str): The name of the filter field.
            value (list): A list of tuples representing order ID ranges.

        Returns:
            QuerySet: The filtered queryset.
        """
        single_ids = [start for start, end in value if start == end]
        query = Q(id__in=single_ids)
        for start, end in value:
            if start != end:
                query |= Q(id__range=(start, end))
        return queryset.filter(query)

    # filter for an order date range, using the order_date field
    order_date_after = django_filters.DateFilter(
        field_name="order_date",
        lookup_expr="gte",
    )
    order_date_before = django_filters.DateFilter(
        field_name="order_date",
        lookup_expr="lte",
    )

    def filter_status(self, queryset, name, value):
        """
        Filter the queryset based on the order status.

        Args:
            queryset (QuerySet): The initial queryset.
            name (str): The name of the filter field.
            value (str): The status value to filter by.

        Returns:
            QuerySet: The filtered queryset.
        """
        if value:
            return queryset.filter(status=value)
        else:
            return queryset
