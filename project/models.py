import logging

from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import models
from django.urls import reverse
from django.utils.dates import MONTHS
from django.utils.translation import gettext_lazy as _
from PIL import Image, ImageOps

from project.email_security import decrypt_email, email_hash, encrypt_email

try:
    from cryptography.fernet import InvalidToken
except Exception:  # pragma: no cover
    InvalidToken = ValueError


logger = logging.getLogger(__name__)


class LibrarySetting(models.Model):
    """A model representing miscellaneous boolean settings for the plant library.
    Exemples include whether the online shop is open or closed for orders,
    whether the library is accepting seeds without having to specify it to all plant profiles, etc.
    There can be only one instance of this model in the database.  The number of records is limited to one.
    """

    is_shop_open = models.BooleanField(
        default=True, verbose_name=_("Shop Open for Orders")
    )
    is_accepting_seeds = models.BooleanField(
        default=False, verbose_name=_("Accepting Seeds")
    )  # a convenience setting to indicate whether the library is accepting seeds in general
    # without having to specify it to all plant profiles
    is_accepting_donations = models.BooleanField(
        default=False, verbose_name=_("Accepting Donations")
    )

    def __str__(self) -> str:
        return str(_("Library Status"))

    def save(self, *args, **kwargs):
        if not self.pk and LibrarySetting.objects.exists():
            raise ValidationError(
                _("There can be only one LibrarySetting instance in the database.")
            )
        return super().save(*args, **kwargs)


class Base(models.Model):
    created = models.DateTimeField(auto_now_add=True)
    modified = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class SeedEventTable(Base):
    """
    A model representing a table name where it is possible to find the seeds for a given plant at giveaway events.

    Attributes:
        event_table (CharField): A character field to store the name of the event_table with a maximum length of 100 characters.
            This field is optional (can be blank).

    Methods:
        __str__(): Returns the string representation of the Seed Event Table.

    Meta:
        ordering (list): Specifies the default ordering for the model, which is by 'event_table'.
    """

    seed_event_table = models.CharField(
        max_length=100, blank=True, verbose_name=_("Seed Event Table")
    )

    def __str__(self) -> str:
        return self.seed_event_table

    class Meta:
        ordering = ["seed_event_table"]


class HarvestingIndicator(Base):
    """
    Model representing a Harvesting Indicator. This indicator provides a clue as to when the seeds are ready for harvesting.

    Attributes:
        harvesting_indicator (CharField): A character field to store the harvesting indicator with a maximum length of 255 characters. This field is optional (can be blank).

    Methods:
        __str__(): Returns the string representation of the Harvesting Indicator.

    Meta:
        ordering (list): Specifies the default ordering for the model, which is by 'harvesting_indicator'.
    """

    harvesting_indicator = models.CharField(
        max_length=255, blank=True, verbose_name=_("Harvesting Indicator")
    )

    def __str__(self) -> str:
        return self.harvesting_indicator

    class Meta:
        ordering = ["harvesting_indicator"]


class HarvestingMean(Base):
    """
    Represents a means of harvesting the seeds.

    This model defines different methods or tools used for harvesting the seeds.
    It inherits from the Base model and contains a single character field for
    the harvesting mean description.

    Attributes:
        harvesting_mean (CharField): A string field (max 100 chars) representing
            the description of the harvesting method. Can be blank.

    Meta:
        ordering: Orders the objects by harvesting_mean field alphabetically.

    Returns:
        str: String representation of the harvesting mean.
    """

    harvesting_mean = models.CharField(
        max_length=100, blank=True, verbose_name=_("Harvesting")
    )

    def __str__(self) -> str:
        return self.harvesting_mean

    class Meta:
        ordering = ["harvesting_mean"]


class SeedHead(Base):
    """
    A model representing a seed head type.

    This class extends the Base model and represents different types of seed heads
    in botanical classification.

    Attributes:
        seed_head (CharField): A string field up to 20 characters that stores
            the name or type of the seed head. Can be left blank.

    Meta:
        ordering: Orders instances alphabetically by seed_head field.

    Returns:
        str: String representation of the seed head name.
    """

    seed_head = models.CharField(max_length=20, blank=True, verbose_name=_("Seed Head"))

    def __str__(self) -> str:
        return self.seed_head

    class Meta:
        ordering = ["seed_head"]


class SeedViabilityTest(Base):
    """A model representing a seed viability test.

    This model stores information about various seed viability tests that can be performed to determine if the seed is likely to germinate.
    The test name is stored as a character field with a maximum length of 150 characters.

    Attributes:
        seed_viability_test (CharField): The name or description of the viability test,
            limited to 150 characters. Can be blank.

    Meta:
        ordering: Ordered alphabetically by seed_viability_test field
    """

    seed_viability_test = models.CharField(
        max_length=150, blank=True, verbose_name=_("Seed Viability Test")
    )

    def __str__(self) -> str:
        return self.seed_viability_test

    class Meta:
        ordering = ["seed_viability_test"]


class SeedStorage(Base):
    """
    A model class representing seed storage information.  Storage information refers to the
    conditions in which seeds are stored before paxking them for distrobution.

    This class inherits from Base and contains details about seed storage locations
    or methods.

    Attributes:
        seed_storage (CharField): Storage information with max length of 150 chars,
            can be left blank.

    Returns:
        str: String representation of the seed storage information.
    """

    seed_storage = models.CharField(
        max_length=150, blank=True, verbose_name=_("Seed Storage")
    )

    def __str__(self) -> str:
        return self.seed_storage


class OneCultivar(Base):
    """A model representing a single cultivar name to indicate whether a
    plant is a cultivar and can or cannot be distributed.

    This class inherits from Base model and stores individual cultivar names
    with a maximum length of 125 characters.

    Attributes:
        one_cultivar (CharField): The name of the cultivar, allowing blank values
            with maximum 125 characters.

    Meta:
        ordering: Sorts cultivars alphabetically by name

    Returns:
        str: String representation of the cultivar name
    """

    one_cultivar = models.CharField(
        max_length=125, blank=True, verbose_name=_("Cultivar")
    )

    def __str__(self) -> str:
        return self.one_cultivar

    class Meta:
        ordering = ["one_cultivar"]


class PackagingMeasure(Base):
    """A model representing a packaging measure used to measure the amount of seeds to be packed in enveloppe.

    This model stores different types of packaging measurements that can be used
    throughout the application.

    Attributes:
        packaging_measure (str): The name or description of the packaging measure.
            Maximum length is 35 characters. Can be blank.

    Example:
        "1 rounded 1/32 teaspoon"
        "A dozen (12) seeds (eyeball)"
    """

    packaging_measure = models.CharField(
        max_length=35, blank=True, verbose_name=_("Packaging Measure")
    )

    def __str__(self) -> str:
        return self.packaging_measure

    class Meta:
        ordering = ["packaging_measure"]


class SeedPreparation(Base):
    """
    A model representing seed preparation methods before packing.

    This class stores different types of seed preparation techniques or methods
    used in horticultural or agricultural contexts.

    Attributes:
        seed_preparation (CharField): A string field storing the name or description
            of the seed preparation method, limited to 100 characters.
            Can be left blank.

    Meta:
        ordering: Ordered alphabetically by seed_preparation field.
    """

    seed_preparation = models.CharField(
        max_length=100, blank=True, verbose_name=_("Seed Preparation")
    )

    def __str__(self) -> str:
        return self.seed_preparation

    class Meta:
        ordering = ["seed_preparation"]


class SeedStorageLabelInfo(Base):
    """
    A model representing information stored on seed storage labels which will be attached to the seed enveloppe.

    This model inherits from Base and stores text information that appears on seed storage labels
    up to 50 characters in length. The field is optional (blank=True).

    Attributes:
        seed_storage_label_info (CharField): Text information from seed storage label, max 50 chars

    Methods:
        __str__(): Returns the seed storage label information as a string

    Meta:
        ordering: Orders objects by seed_storage_label_info field
    """

    seed_storage_label_info = models.CharField(
        max_length=50, blank=True, verbose_name=_("Seed Storage Label Info")
    )

    def __str__(self) -> str:
        return self.seed_storage_label_info

    class Meta:
        ordering = ["seed_storage_label_info"]


class SowingDepth(Base):
    """
    A model representing sowing depth measurements for planting.

    This model stores sowing depth information as a string value with a maximum length
    of 25 characters. The sowing depth field is optional (blank=True).

    Attributes:
        sowing_depth (CharField): The depth measurement for sowing, max length 25 chars.

    Returns:
        str: String representation of the sowing depth value

    Meta:
        ordering: Ordered alphabetically by sowing_depth field
    """

    sowing_depth = models.CharField(
        max_length=25, blank=True, verbose_name=_("Sowing Depth")
    )

    def __str__(self) -> str:
        return self.sowing_depth

    class Meta:
        ordering = ["sowing_depth"]


class StratificationDuration(Base):
    """
    A model that represents the duration in days for stratification.

    This model stores and represents a duration in days for stratification,
    which is a process in plant propagation where seeds are exposed to cold
    temperatures for a period of time to break dormancy and encourage germination.

    Attributes:
        stratification_duration (SmallIntegerField): The number of days required for
                                                    stratification. Can be blank or null,
                                                    with a default value of 0.

    Methods:
        __str__(): Returns a string representation of the stratification duration in days.
    """

    stratification_duration = models.SmallIntegerField(
        blank=True,
        null=True,
        default=0,
        unique=True,
        verbose_name=_("Stratification Duration"),
    )

    def __str__(self) -> str:
        return _("%(stratification_duration)d days") % {
            "stratification_duration": self.stratification_duration
        }


class Lighting(Base):
    """A model for different types of lighting conditions required by the plant for ideal growth.

    This class represents various lighting conditions with their definitions. Each lighting
    condition must be unique and can be described with a definition.

    Attributes:
        lighting (str): The name or type of lighting condition. Must be unique.
            Maximum length of 45 characters. Can be blank.
        definition (str): A description or definition of the lighting condition.
            Maximum length of 75 characters. Can be blank.

    Returns:
        str: A string representation of the lighting condition in the format
            "lighting - definition".
    """

    lighting = models.CharField(
        unique=True, max_length=45, blank=True, verbose_name=_("Lighting")
    )
    definition = models.CharField(
        max_length=75, blank=True, verbose_name=_("Definition")
    )

    def __str__(self) -> str:
        return f"{self.lighting} - {self.definition}"


class BloomColour(Base):
    """A Colour model representing a colour entity to be assigned to the flowers of the plant.

    This class inherits from Base and represents a colour with a unique name.
    The colour name is automatically capitalized when saved.

    Attributes:
        colour (CharField): A unique colour name, max length 25 characters, can be blank.

    Methods:
        __str__(): Returns the colour name as string representation.
        save(*args, **kwargs): Overrides default save to capitalize colour name.
    """

    bloom_colour = models.CharField(
        unique=True, max_length=25, blank=True, verbose_name=_("Bloom Colour")
    )

    def __str__(self) -> str:
        return self.bloom_colour

    def save(self, *args, **kwargs):
        self.bloom_colour = self.bloom_colour.capitalize()
        super().save(*args, **kwargs)


class GrowthHabit(Base):
    """A model representing a growth habit that characterize the plant.

    This class defines a habit with a unique name that can be tracked or associated with other entities.

    Attributes:
        habit (CharField): The name of the habit. Must be unique, limited to 30 characters, and can be blank.

    Meta:
        ordering: Habits are ordered alphabetically by name.

    Returns:
        str: String representation of the habit (the habit name).
    """

    growth_habit = models.CharField(
        unique=True, max_length=30, blank=True, verbose_name=_("Growth Habit")
    )

    def __str__(self) -> str:
        return self.growth_habit

    class Meta:
        ordering = ["growth_habit"]


class PlantLifespan(Base):
    """A model representing the lifespan of a plant.

    This class defines the lifecycle of a plant, which can be annual, biennial, or perennial.

    Attributes:
        lifespan (str): The lifespan category of the plant (max 15 chars).

    Returns:
        str: String representation of the lifespan value.
    """

    lifespan = models.CharField(
        max_length=15, blank=True, unique=True, verbose_name=_("Lifespan")
    )
    definition = models.CharField(
        max_length=75, blank=True, verbose_name=_("Definition")
    )

    def __str__(self) -> str:
        return self.lifespan


class ConservationStatus(Base):
    """A model representing the conservation status of a plant.

    This class defines the conservation status of a plant, which can be endangered, threatened, or stable.

    Attributes:
        conservation_status (str): The conservation status of the plant (max 50 chars).

    Returns:
        str: String representation of the conservation status value.
    """

    conservation_status = models.CharField(
        max_length=50, blank=True, verbose_name=_("Conservation Status")
    )

    def __str__(self) -> str:
        return self.conservation_status


class PlantProfileQuerySet(models.QuerySet):
    def plant_name(self, query):
        """
        Filter plants based on a search query across multiple name fields.

        This method searches for plants where the query string matches partially
        (case-insensitive) with either the Latin, English, or French name.

        Args:
            query (str): The search string to filter plant names.

        Returns:
            QuerySet: A filtered queryset containing plants matching the search criteria.

        Example:
            >>> Plant.objects.plant_name("rose")
            <QuerySet [<Plant: Rosa gallica>, <Plant: Garden rose>, <Plant: Rose trémière>]>
        """
        return self.filter(
            models.Q(latin_name__icontains=query)
            | models.Q(english_name__icontains=query)
            | models.Q(french_name__icontains=query)
        )


class ToxicityIndicator(Base):
    """
    A model representing toxicity indicators for plants.

    This class defines various toxicity indicators that can be associated with plants,
    indicating whether they are toxic to humans or animals.

    Attributes:
        toxicity_indicator (CharField): A string field to store the toxicity indicator,
            with a maximum length of 50 characters. Can be left blank.

    Returns:
        str: String representation of the toxicity indicator.
    """

    toxicity_indicator = models.CharField(
        max_length=50, blank=True, verbose_name=_("Toxicity Indicator")
    )

    def __str__(self) -> str:
        return self.toxicity_indicator


class BeeSpecies(models.Model):
    """A model representing bee species that can interact with plants.

    This model stores the name of the bee species and provides a string representation.
    Attributes:
        latin_name (CharField): The scientific name of the bee species, max length 75 characters, unique.
        english_name (CharField): The common name of the bee species in English, max length 75 characters, can be blank.
        french_name (CharField): The common name of the bee species in French, max length 75 characters, can be blank.
    Returns:
        str: String representation of the bee species, which is its Latin name.
    Meta:
        verbose_name_plural: "Bee Species"
        ordering: Alphabetically by Latin name
    """

    latin_name = models.CharField(
        max_length=75, blank=True, unique=True, verbose_name=_("Latin Name")
    )
    english_name = models.CharField(
        max_length=75, blank=True, verbose_name=_("English Name")
    )
    french_name = models.CharField(
        max_length=75, blank=True, verbose_name=_("French Name")
    )
    # source from where the french name was obtained.
    french_name_source = models.CharField(
        max_length=100, blank=True, verbose_name=_("French Name Source")
    )
    inaturalist_taxon_id = models.CharField(
        max_length=50, blank=True, verbose_name=_("iNaturalist Taxon ID")
    )

    def __str__(self) -> str:
        return self.latin_name

    class Meta:
        verbose_name_plural = "Bee Species"
        ordering = ["latin_name"]


class ButterflySpecies(models.Model):
    """A model representing butterfly species that can interact with plants.

    This model stores the name of the butterfly species and provides a string representation.
    Attributes:
        latin_name (CharField): The scientific name of the butterfly species, max length 75 characters, unique.
        english_name (CharField): The common name of the butterfly species in English, max length 75 characters, can be blank.
    Returns:
        str: String representation of the butterfly species, which is its Latin name.
    Meta:
        verbose_name_plural: "Butterfly Species"
        ordering: Alphabetically by Latin name
    """

    latin_name = models.CharField(
        max_length=75, blank=True, unique=True, verbose_name=_("Latin Name")
    )
    english_name = models.CharField(
        max_length=75, blank=True, verbose_name=_("English Name")
    )
    french_name = models.CharField(
        max_length=75, blank=True, verbose_name=_("French Name")
    )
    # source from where the french_name was obtained.
    french_name_source = models.CharField(
        max_length=100, blank=True, verbose_name=_("French Name Source")
    )
    inaturalist_taxon_id = models.CharField(
        max_length=50, blank=True, verbose_name=_("iNaturalist Taxon ID")
    )

    def __str__(self) -> str:
        return self.latin_name

    class Meta:
        verbose_name_plural = "Butterfly Species"
        ordering = ["latin_name"]


class NonNativeSpecies(models.Model):
    """A model representing non-native plant species.
    This models is used to suggest alternative native plants to avoid planting non-native species.

    This model stores the name of the non-native species and provides a string representation.
    Attributes:
        latin_name (CharField): The scientific name of the non-native species, max length 75 characters, unique.
        english_name (CharField): The common name of the non-native species in English, max length 75 characters, can be blank.
    Returns:
        str: String representation of the non-native species, which is its Latin name.
    """

    latin_name = models.CharField(
        max_length=75, blank=True, verbose_name=_("Latin Name")
    )
    english_name = models.CharField(
        max_length=75, blank=True, verbose_name=_("English Name")
    )

    def __str__(self) -> str:
        return f"{self.latin_name} ({self.english_name})"

    class Meta:
        unique_together = ("latin_name", "english_name")


class Ecozone(Base):
    """A model representing ecozones where plants can thrive."""

    ecozone = models.CharField(
        max_length=100, unique=True, blank=True, verbose_name=_("Ecozone")
    )

    def __str__(self) -> str:
        return self.ecozone


class PlantProfileManager(models.Manager):
    """
    Custom manager for PlantProfile model that filters out inactive plant profiles.

    This manager automatically applies a filter to exclude plant profiles where
    is_active=False, ensuring that only active plant profiles are returned in
    queries by default.

    Returns:
        QuerySet: A filtered queryset containing only active plant profiles
            (where is_active=True).

    Example:
        # Using the custom manager
        active_plants = PlantProfile.objects.all()  # Only returns active profiles
    """

    def get_queryset(self):
        return super().get_queryset().filter(is_active=True)


class PlantProfileAllManager(models.Manager):
    """
    Custom manager for PlantProfile model that returns all objects without any filtering.

    This manager provides access to all PlantProfile instances in the database,
    including those that might be filtered out by other managers. It serves as
    a complete, unfiltered view of all plant profile records.

    This manager can be useful for administrative tasks or scenarios where a full overview of all plant profiles is needed.  It should be used by admin users only.

    Methods:
        get_queryset(): Returns the complete queryset of all PlantProfile objects
                       without any additional filtering applied.
    """

    def get_queryset(self):
        return super().get_queryset()


class PlantProfile(Base):
    """
    A Django model representing a comprehensive plant profile with botanical, horticultural and ecological attributes.

    This model stores detailed information about plants, organized into the following major categories:
    - Profile status and visibility controls
    - Identification information
    - Environmental requirements
    - Growth characteristics
    - Harvesting and seed sharing
    - Landscape uses and applications
    - Ecological benefits
    - Special features and considerations
    - Native range information

    The model implements custom validation for blooming periods and includes specialized
    query capabilities through custom managers.

    # Profile Status
        is_active (BooleanField): Whether the profile is active and visible
        is_accepted (BooleanField): Whether the plant profile is accepted by OWSL
        is_draft (BooleanField): Indicates if the profile is incomplete
        is_needed (BooleanField): Indicates if seeds are needed for this plant
        has_notice (BooleanField): Indicates if the plant has a special notice
        notice_detail (CharField): Detail text for the notice
        not_accepted_reason (CharField): Reason if the profile is not accepted

    # Display Control Flags
        show_bees_supported_info (BooleanField): Show bees supported information section
        show_butterflies_supported_info (BooleanField): Show butterflies supported information section
        show_complementary_plants_info (BooleanField): Show complementary plants information section
        show_alternative_to_info (BooleanField): Show alternative to information section
        show_ecological_benefits_info (BooleanField): Show ecological benefits information section
        show_ecozones_info (BooleanField): Show ecozones information section
        show_env_requirements_info (BooleanField): Show environmental requirements information section
        show_gardener_friendly_info (BooleanField): Show gardener friendly information section
        show_harvesting_info (BooleanField): Show harvesting information section
        show_inaturalist_link_info (BooleanField): Show iNaturalist link information section
        show_landscape_uses_info (BooleanField): Show landscape uses information section
        show_obsolete_names_info (BooleanField): Show obsolete names information section
        show_sowing_info (BooleanField): Show sowing information section
        show_tolerates_info (BooleanField): Show tolerates information section
        show_vascan_map_info (BooleanField): Show Vascan map information section

    # Identification Information
        latin_name (CharField): Botanical name of the plant (required, unique, max 75 chars)
        english_name (CharField): Common name in English (optional, max 75 chars)
        french_name (CharField): Common name in French (optional, max 75 chars)
        taxon (CharField): Taxonomic classification code (max 5 chars)
        inaturalist_taxon (CharField): iNaturalist taxonomic identifier (max 10 chars)

    # Environmental Requirements
        ## Light Preferences
            full_sun (BooleanField): Whether plant thrives in full sun conditions
            part_shade (BooleanField): Whether plant thrives in part shade conditions
            full_shade (BooleanField): Whether plant thrives in full shade conditions

        ## Moisture Preferences
            moisture_dry (BooleanField): Whether plant tolerates dry conditions
            moisture_wet (BooleanField): Whether plant tolerates wet conditions
            moisture_medium (BooleanField): Whether plant prefers medium moisture conditions

        ## Soil Tolerances
            limestone_tolerant (BooleanField): Tolerant of limestone soils
            sand_tolerant (BooleanField): Tolerant of sandy soils
            acidic_soil_tolerant (BooleanField): Tolerant of acidic soils

    # Growth Characteristics
        ## Flowering
            bloom_start (SmallIntegerField): Month when blooming begins (choices from MONTHS)
            bloom_end (SmallIntegerField): Month when blooming ends (choices from MONTHS)
            bloom_colour (ForeignKey): Reference to BloomColour model

        ## Physical Attributes
            max_height (FloatField): Maximum mature height
            max_width (FloatField): Maximum mature width/spread
            growth_habit (ForeignKey): Reference to GrowthHabit model

        ## Life Cycle and Behavior
            lifespan (ForeignKey): Reference to PlantLifespan model
            spring_ephemeral (BooleanField): Plant dies back in spring
            spread_by_rhizome (BooleanField): Whether plant spreads via rhizomes
            does_not_spread (BooleanField): Whether plant does not spread
            dioecious (BooleanField): Whether plant has separate male and female plants
            germinate_easy (BooleanField): Whether seeds germinate easily
            self_seeding (BooleanField): Whether plant self-seeds easily

        ## Gardening Ease
            beginner_friendly (BooleanField): Whether suitable for beginner gardeners
            transplantation_tolerant (BooleanField): Tolerates transplanting well

        ## Starter Pack Categories
            starter_pack_shade (BooleanField): Included in shade starter pack
            starter_pack_sun_dry (BooleanField): Included in sun/dry starter pack
            starter_pack_sun_wet (BooleanField): Included in sun/wet starter pack

    # Harvesting and Seed Sharing
        ## Harvesting Information
            harvesting_start (SmallIntegerField): Month when harvesting begins (choices from MONTHS)
            harvesting_indicator (ForeignKey): Reference to HarvestingIndicator model
            harvesting_mean (ForeignKey): Reference to HarvestingMean model
            seed_head (ForeignKey): Reference to SeedHead model
            remove_non_seed_material (BooleanField): Whether to remove non-seed material
            harvesting_video_link (CharField): Link to harvesting instructional video (max 200 chars)
            harvesting_notes (CharField): Detailed notes on harvesting (max 450 chars)

        ## Seed Handling and Storage
            seed_viability_test (ForeignKey): Reference to SeedViabilityTest model
            seed_storage (ForeignKey): Reference to SeedStorage model
            one_cultivar (ForeignKey): Reference to OneCultivar model
            seed_storage_label_info (ForeignKey): Reference to SeedStorageLabelInfo model
            seed_per_envelope (IntegerField): Number of seeds per envelope (optional, can be null, default 0)


        ## Sowing Information
            stratification_detail (CharField): Details about cold stratification requirements (max 55 chars)
            stratification_duration (ForeignKey): Reference to StratificationDuration model
            double_dormancy (BooleanField): Requires double dormancy treatment
            sowing_depth (ForeignKey): Reference to SowingDepth model
            sowing_label_instructions (CharField): Instructions for sowing labels (max 40 chars)
            sowing_notes (CharField): Detailed notes on sowing process (max 450 chars)

        ## Seed Distribution
            packaging_measure (ForeignKey): Reference to PackagingMeasure model
            seed_preparation (ForeignKey): Reference to SeedPreparation model
            envelope_label_link (CharField): Link to envelope label resource (max 200 chars)
            seed_event_table (ForeignKey): Reference to SeedEventTable model
            accepting_seed (BooleanField): Whether accepting seeds for this plant
            seed_availability (BooleanField): Seeds are readily available

    # General Information
        notes (CharField): General notes about the plant (max 450 chars)

    # Landscape Uses and Applications
        ## Garden Types
            pollinator_garden (BooleanField): Attracts pollinators
            rock_garden (BooleanField): Suitable for rock gardens
            rain_garden (BooleanField): Suitable for rain gardens
            school_garden (BooleanField): Suitable for school gardens
            wetland_garden (BooleanField): Suitable for wetland gardens
            woodland_garden (BooleanField): Suitable for woodland gardens
            boulevard_garden_tolerant (BooleanField): Suitable for boulevard plantings
            shoreline_rehab (BooleanField): Suitable for shoreline rehabilitation
            container_suitable (BooleanField): Suitable for container gardening

        ## Functional Uses
            ground_cover (BooleanField): Functions as ground cover
            easy_to_contain (BooleanField): Plant is easy to contain/not invasive
            hedge (BooleanField): Suitable for hedging
            foot_traffic_tolerant (BooleanField): Tolerant of foot traffic

    # Ecological Benefits
        ## Wildlife Support
            bees (ManyToManyField): Many-to-many relationship with BeeSpecies model
            bee_host (BooleanField): Serves as host plant for bees
            bird_friendly (BooleanField): Beneficial for birds
            butterflies (ManyToManyField): Many-to-many relationship with ButterflySpecies model
            butterfly_host (BooleanField): Serves as host plant for butterflies
            hummingbird_friendly (BooleanField): Attracts hummingbirds

        ## Ecosystem Services
            keystones_species (BooleanField): Whether considered a keystone species
            nitrogen_fixer (BooleanField): Plant fixes nitrogen in soil

        ## Environmental Stress Tolerance
            deer_tolerant (BooleanField): Resistant to deer damage
            rabbit_tolerant (BooleanField): Resistant to rabbit damage
            drought_tolerant (BooleanField): Tolerant of drought conditions
            salt_tolerant (BooleanField): Tolerant of salty conditions
            juglone_tolerant (BooleanField): Tolerant of juglone (walnut toxin)

        ## Native Alternatives
            substitute_for_non_native (ManyToManyField): Many-to-many relationship with NonNativeSpecies model

    # Special Features and Considerations
        ## Safety and Concerns
            septic_tank_safe (BooleanField): Whether safe to plant near septic systems
            produces_burs (BooleanField): Produces burrs that stick to clothing/fur
            cause_skin_rashes (BooleanField): Can cause skin rashes
            toxicity_indicator (ForeignKey): Reference to ToxicityIndicator model
            toxicity_indicator_notes (CharField): Information about plant toxicity (max 450 chars)

        ## Conservation and Status
            grasp_candidate (BooleanField): Whether plant is a candidate for GRASP program
            grasp_candidate_notes (CharField): Notes on GRASP candidacy (max 450 chars)
            conservation_status (ForeignKey): Reference to ConservationStatus model
            native_to_ottawa_region (BooleanField): Whether plant is native to the Ottawa region
            ecozones (ManyToManyField): Many-to-many relationship with Ecozone model

        ## Additional Information
            alternative_to_notes (CharField): Notes on plants this can replace (max 450 chars)

    # Native Range in Canada
        is_native_to_AB (BooleanField): Native to Alberta
        is_native_to_BC (BooleanField): Native to British Columbia
        is_native_to_MB (BooleanField): Native to Manitoba
        is_native_to_NB (BooleanField): Native to New Brunswick
        is_native_to_NL (BooleanField): Native to Newfoundland and Labrador
        is_native_to_NS (BooleanField): Native to Nova Scotia
        is_native_to_NT (BooleanField): Native to Northwest Territories
        is_native_to_NU (BooleanField): Native to Nunavut
        is_native_to_ON (BooleanField): Native to Ontario
        is_native_to_PE (BooleanField): Native to Prince Edward Island
        is_native_to_QC (BooleanField): Native to Quebec
        is_native_to_SK (BooleanField): Native to Saskatchewan
        is_native_to_YT (BooleanField): Native to Yukon

    # Image Information
        has_image_profile (BooleanField): Whether profile image exists

    # Model Managers
        search_plant: PlantProfileQuerySet manager for search functionality
        objects: PlantProfileManager for standard queries (excludes inactive profiles)
        all_objects: PlantProfileAllManager for queries including all profiles
    """

    # Profile status
    is_active = models.BooleanField(default=True, verbose_name=_("Is Active"))
    is_accepted = models.BooleanField(
        default=True, verbose_name=_("Is Accepted")
    )  # Whether the plant profile is accepted by OWSL
    is_draft = models.BooleanField(
        default=True, verbose_name=_("Is Draft")
    )  # to indicate if the profile is incomplete
    is_needed = models.BooleanField(
        default=False, verbose_name=_("Is Needed")
    )  # to indicate if seeds are needed for this plant
    has_notice = models.BooleanField(
        default=False, verbose_name=_("Has Notice")
    )  # to indicate if the plant has a notice for some reason
    notice_detail = models.CharField(
        max_length=255, default="", blank=True, verbose_name=_("Notice Detail")
    )
    not_accepted_reason = models.CharField(
        max_length=255, blank=True, verbose_name=_("Not Accepted Reason")
    )
    show_bees_supported_info = models.BooleanField(
        default=True, verbose_name=_("Show Bees Supported Information")
    )
    show_butterflies_supported_info = models.BooleanField(
        default=True, verbose_name=_("Show Butterflies Supported Information")
    )
    show_complementary_plants_info = models.BooleanField(
        default=True, verbose_name=_("Show Complementary Plants Information")
    )
    show_alternative_to_info = models.BooleanField(
        default=True, verbose_name=_("Show Alternative To Information")
    )
    show_ecological_benefits_info = models.BooleanField(
        default=True, verbose_name=_("Show Ecological Benefits Information")
    )
    show_ecozones_info = models.BooleanField(
        default=True, verbose_name=_("Show Ecozones Information")
    )
    show_env_requirements_info = models.BooleanField(
        default=True, verbose_name=_("Show Environmental Requirements Information")
    )
    show_gardener_friendly_info = models.BooleanField(
        default=True, verbose_name=_("Show Gardener Friendly Information")
    )
    show_harvesting_info = models.BooleanField(
        default=True, verbose_name=_("Show Harvesting Information")
    )
    show_inaturalist_link_info = models.BooleanField(
        default=True, verbose_name=_("Show iNaturalist Link Information")
    )
    show_landscape_uses_info = models.BooleanField(
        default=True, verbose_name=_("Show Landscape Uses Information")
    )
    show_obsolete_names_info = models.BooleanField(
        default=True, verbose_name=_("Show Obsolete Names Information")
    )
    show_sowing_info = models.BooleanField(
        default=True, verbose_name=_("Show Sowing Information")
    )
    show_tolerates_info = models.BooleanField(
        default=True, verbose_name=_("Show Tolerates Information")
    )
    show_vascan_map_info = models.BooleanField(
        default=True, verbose_name=_("Show Vascan Map Information")
    )

    # Identification information
    latin_name = models.CharField(
        max_length=75, unique=True, verbose_name=_("Latin Name")
    )
    english_name = models.CharField(
        max_length=75, blank=True, verbose_name=_("English Name")
    )
    french_name = models.CharField(
        max_length=75, blank=True, verbose_name=_("French Name")
    )
    taxon = models.CharField(max_length=5, blank=True, verbose_name=_("Taxon"))
    inaturalist_taxon = models.CharField(
        max_length=10, blank=True, verbose_name=_("iNaturalist Taxon")
    )
    #
    # Environmental requirements
    #
    full_sun = models.BooleanField(
        default=False, null=True, blank=True, verbose_name=_("Full Sun")
    )
    part_shade = models.BooleanField(
        default=False, null=True, blank=True, verbose_name=_("Part Shade")
    )
    full_shade = models.BooleanField(
        default=False, null=True, blank=True, verbose_name=_("Full Shade")
    )

    moisture_dry = models.BooleanField(
        default=False,
        null=True,
        blank=True,
        help_text="Does the plant tolerate dry conditions?",
        name="moisture_dry",
        verbose_name=_("Moisture Dry"),
    )
    moisture_wet = models.BooleanField(
        default=False, null=True, blank=True, verbose_name=_("Moisture Wet")
    )
    moisture_medium = models.BooleanField(
        default=False, null=True, blank=True, verbose_name=_("Moisture Medium")
    )
    limestone_tolerant = models.BooleanField(
        default=False, null=True, blank=True, verbose_name=_("Limestone Tolerant")
    )
    sand_tolerant = models.BooleanField(
        default=False, null=True, blank=True, verbose_name=_("Sand Tolerant")
    )
    acidic_soil_tolerant = models.BooleanField(
        default=False, null=True, blank=True, verbose_name=_("Acidic Soil Tolerant")
    )
    #
    # Growth characteristics
    #
    bloom_start = models.SmallIntegerField(
        choices=MONTHS.items(), blank=True, default=0, verbose_name=_("Bloom Start")
    )
    bloom_end = models.SmallIntegerField(
        choices=MONTHS.items(), blank=True, default=0, verbose_name=_("Bloom End")
    )
    bloom_colour = models.ForeignKey(
        BloomColour,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Bloom Colour"),
    )
    max_height = models.FloatField(blank=True, null=True, default=0)
    max_width = models.FloatField(blank=True, null=True, default=0)
    lifespan = models.ForeignKey(
        PlantLifespan, on_delete=models.RESTRICT, blank=True, null=True
    )
    spring_ephemeral = models.BooleanField(
        default=False, verbose_name=_("Spring Ephemeral")
    )
    growth_habit = models.ForeignKey(
        GrowthHabit,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Growth Habit"),
    )
    spread_by_rhizome = models.BooleanField(
        default=False, verbose_name=_("Spread by Rhizome")
    )
    does_not_spread = models.BooleanField(
        default=False, verbose_name=_("Does Not Spread")
    )
    dioecious = models.BooleanField(default=False, verbose_name=_("Dioecious"))
    germinate_easy = models.BooleanField(
        default=False, verbose_name=_("Germinate Easy")
    )
    self_seeding = models.BooleanField(default=False, verbose_name=_("Self Seeding"))
    beginner_friendly = models.BooleanField(
        default=False, verbose_name=_("Beginner Friendly")
    )
    transplantation_tolerant = models.BooleanField(
        default=False, verbose_name=_("Transplantation Tolerant")
    )
    starter_pack_shade = models.BooleanField(
        default=False, verbose_name=_("Starter Pack Shade")
    )
    starter_pack_sun_dry = models.BooleanField(
        default=False, verbose_name=_("Starter Pack Sun Dry")
    )
    starter_pack_sun_wet = models.BooleanField(
        default=False, verbose_name=_("Starter Pack Sun Wet")
    )
    #
    # Harvesting and seed sharing
    #

    # Harvesting information
    harvesting_start = models.SmallIntegerField(
        choices=MONTHS.items(),
        blank=True,
        default=0,
        verbose_name=_("Harvesting Start"),
    )
    harvesting_indicator = models.ForeignKey(
        HarvestingIndicator,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Harvesting Indicator"),
    )
    harvesting_mean = models.ForeignKey(
        HarvestingMean,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Harvesting"),
    )
    seed_head = models.ForeignKey(
        SeedHead,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Seed Head"),
    )
    remove_non_seed_material = models.BooleanField(default=False)
    seed_viability_test = models.ForeignKey(
        SeedViabilityTest,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Seed Viability Test"),
    )
    seed_storage = models.ForeignKey(
        SeedStorage,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Seed Storage"),
    )
    seed_per_envelope = models.IntegerField(
        blank=True, null=True, default=0, verbose_name=_("Seed Per Envelope")
    )
    one_cultivar = models.ForeignKey(
        OneCultivar,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Cultivar"),
    )
    harvesting_video_link = models.CharField(
        max_length=200, blank=True, verbose_name=_("Harvesting Video Link")
    )
    harvesting_notes = models.CharField(
        max_length=450, blank=True, verbose_name=_("Harvesting Notes")
    )

    # Sowing information
    stratification_detail = models.CharField(
        max_length=55, blank=True, verbose_name=_("Stratification Detail")
    )
    stratification_duration = models.ForeignKey(
        StratificationDuration,
        on_delete=models.RESTRICT,
        blank=True,
        null=True,
        verbose_name=_("Stratification Duration"),
    )
    double_dormancy = models.BooleanField(
        default=False, verbose_name=_("Double Dormancy")
    )

    sowing_depth = models.ForeignKey(
        SowingDepth,
        on_delete=models.RESTRICT,
        blank=True,
        null=True,
        verbose_name=_("Sowing Depth"),
    )

    # Seed distribution
    packaging_measure = models.ForeignKey(
        PackagingMeasure,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Packaging Measure"),
    )
    seed_preparation = models.ForeignKey(
        SeedPreparation,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Seed Preparation"),
    )
    sowing_label_instructions = models.CharField(
        max_length=40, blank=True, verbose_name=_("Sowing Label Instructions")
    )
    sowing_notes = models.CharField(
        max_length=450, blank=True, verbose_name=_("Sowing Notes")
    )
    envelope_label_link = models.CharField(
        max_length=200, blank=True, verbose_name=_("Envelope Label Link")
    )
    seed_storage_label_info = models.ForeignKey(
        SeedStorageLabelInfo,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Seed Storage Label Info"),
    )
    seed_event_table = models.ForeignKey(
        SeedEventTable,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Seed Event Table"),
    )
    notes = models.CharField(max_length=450, blank=True, verbose_name=_("Notes"))
    accepting_seed = models.BooleanField(
        default=False, verbose_name=_("Accepting Seed")
    )
    seed_availability = models.BooleanField(
        default=False, verbose_name=_("Seed Availability")
    )

    #
    # Landscape uses and applications
    #
    pollinator_garden = models.BooleanField(
        default=False, verbose_name=_("Pollinator Garden")
    )
    rock_garden = models.BooleanField(default=False, verbose_name=_("Rock Garden"))
    rain_garden = models.BooleanField(default=False, verbose_name=_("Rain Garden"))
    school_garden = models.BooleanField(default=False, verbose_name=_("School Garden"))
    wetland_garden = models.BooleanField(
        default=False, verbose_name=_("Wetland Garden")
    )
    woodland_garden = models.BooleanField(
        default=False, verbose_name=_("Woodland Garden")
    )
    boulevard_garden_tolerant = models.BooleanField(
        default=False, verbose_name=_("Boulevard Garden Tolerant")
    )

    shoreline_rehab = models.BooleanField(
        default=False, verbose_name=_("Shoreline Rehab")
    )
    container_suitable = models.BooleanField(
        default=False, verbose_name=_("Container Suitable")
    )
    ground_cover = models.BooleanField(default=False, verbose_name=_("Ground Cover"))
    easy_to_contain = models.BooleanField(
        default=False, verbose_name=_("Easy to Contain")
    )
    hedge = models.BooleanField(default=False, verbose_name=_("Hedge"))

    foot_traffic_tolerant = models.BooleanField(
        default=False, verbose_name=_("Foot Traffic Tolerant")
    )
    #
    # Ecological benefits
    #
    bees = models.ManyToManyField(
        BeeSpecies, blank=True, related_name="plants", verbose_name=_("Bees")
    )
    bee_host = models.BooleanField(default=False, verbose_name=_("Bee Host"))
    bird_friendly = models.BooleanField(default=False, verbose_name=_("Bird Friendly"))
    butterflies = models.ManyToManyField(
        ButterflySpecies,
        blank=True,
        related_name="plants",
        verbose_name=_("Butterflies"),
    )
    butterfly_host = models.BooleanField(
        default=False, verbose_name=_("Butterfly Host")
    )
    hummingbird_friendly = models.BooleanField(
        default=False, verbose_name=_("Hummingbird Friendly")
    )

    keystones_species = models.BooleanField(
        default=False, verbose_name=_("Keystones Species")
    )

    deer_tolerant = models.BooleanField(default=False, verbose_name=_("Deer Tolerant"))
    rabbit_tolerant = models.BooleanField(
        default=False, verbose_name=_("Rabbit Tolerant")
    )

    drought_tolerant = models.BooleanField(
        default=False, verbose_name=_("Drought Tolerant")
    )
    salt_tolerant = models.BooleanField(default=False, verbose_name=_("Salt Tolerant"))
    juglone_tolerant = models.BooleanField(
        default=False, verbose_name=_("Juglone Tolerant")
    )
    nitrogen_fixer = models.BooleanField(
        default=False, verbose_name=_("Nitrogen Fixer")
    )

    substitute_for_non_native = models.ManyToManyField(
        NonNativeSpecies,
        blank=True,
        related_name="native_alternatives",
        verbose_name=_("Substitute for Non Native"),
    )

    #
    # Special features and considerations
    #
    septic_tank_safe = models.BooleanField(
        default=False, verbose_name=_("Septic Tank Safe")
    )

    produces_burs = models.BooleanField(default=False, verbose_name=_("Produces Burs"))
    cause_skin_rashes = models.BooleanField(
        default=False, verbose_name=_("Cause Skin Rashes")
    )
    toxicity_indicator_notes = models.CharField(max_length=450, blank=True)
    toxicity_indicator = models.ForeignKey(
        ToxicityIndicator,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Toxicity Indicator"),
    )

    alternative_to_notes = models.CharField(
        max_length=450, blank=True, verbose_name=_("Alternative To Notes")
    )

    grasp_candidate = models.BooleanField(
        default=False, verbose_name=_("GRASP Candidate")
    )
    grasp_candidate_notes = models.CharField(
        max_length=450, blank=True, verbose_name=_("GRASP Candidate Notes")
    )

    conservation_status = models.ForeignKey(
        ConservationStatus,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Conservation Status"),
    )
    native_to_ottawa_region = models.BooleanField(
        default=False,
        help_text=_("Is the plant native to the Ottawa region?"),
    )
    ecozones = models.ManyToManyField(
        Ecozone,
        blank=True,
        related_name="plants",
        help_text=_("Ecozones where the plant thrives."),
    )
    # fields that represent the native range of the plant in Canada as boolean values.
    is_native_to_AB = models.BooleanField("AB", default=False)
    is_native_to_BC = models.BooleanField("BC", default=False)
    is_native_to_MB = models.BooleanField("MB", default=False)
    is_native_to_NB = models.BooleanField("NB", default=False)
    is_native_to_NL = models.BooleanField("NL", default=False)
    is_native_to_NS = models.BooleanField("NS", default=False)
    is_native_to_NT = models.BooleanField("NT", default=False)
    is_native_to_NU = models.BooleanField("NU", default=False)
    is_native_to_ON = models.BooleanField("ON", default=False)
    is_native_to_PE = models.BooleanField("PE", default=False)
    is_native_to_QC = models.BooleanField("QC", default=False)
    is_native_to_SK = models.BooleanField("SK", default=False)
    is_native_to_YT = models.BooleanField("YT", default=False)

    # !Image releated fields such as has_profile_image, has_bloom_image, has_seed_image etc.
    has_image_profile = models.BooleanField(default=False, null=True, blank=True)

    search_plant = PlantProfileQuerySet.as_manager()

    objects = PlantProfileManager()
    all_objects = PlantProfileAllManager()

    def __str__(self) -> str:
        return (
            f"{self.pk} | {self.latin_name} | {self.english_name} | {self.french_name}"
        )

    class Meta:
        ordering = ["latin_name"]

    def compare_blooming(self):
        """
        Validates blooming period by comparing bloom_start and bloom_end dates.

        This method ensures that:
        1. If bloom_start is None, it's set to 0
        2. If bloom_end is None, both bloom_start and bloom_end are set to 0
        3. If both dates exist, verifies bloom_start occurs before bloom_end

        Raises:
            ValidationError: If bloom_start date is later than bloom_end date
        """
        if (
            self.bloom_start
            and self.bloom_end
            and int(self.bloom_start) > int(self.bloom_end)
        ):
            raise ValidationError(
                (
                    "{latin_name} bloom start month ({bloom_start}) cannot be later than bloom end month ({bloom_end})."
                ).format(
                    latin_name=self.latin_name,
                    bloom_start=self.bloom_start,
                    bloom_end=self.bloom_end,
                )
            )

    def get_absolute_url(self):
        """
        Returns the absolute URL for the plant profile detail view.

        This method constructs the URL for accessing the detail page of a specific
        plant profile instance using Django's reverse function.

        Returns:
            str: The absolute URL for the plant profile detail view.
        """
        return reverse("plant-profile-page", args=[str(self.id)])

    def save(self, *args, **kwargs):
        """
        Overrides the default save method to handle plant data validation and persistence.

        This method ensures required fields are properly set and validates the blooming period
        before saving the plant instance to the database.

        Args:
            *args: Variable length argument list to pass to parent save method
            **kwargs: Arbitrary keyword arguments to pass to parent save method

        Raises:
            ValueError: If latin_name field is not provided

        Note:
            - Sets default value of 0 for harvesting_start if not provided
            - Validates the blooming period via compare_blooming()
        """
        if not self.harvesting_start:
            self.harvesting_start = 0
        if not self.latin_name:
            raise ValueError("Missing Latin Name")
        self.latin_name = self.latin_name.strip().capitalize()
        self.english_name = " ".join(
            word.capitalize() for word in self.english_name.strip().split()
        )
        self.compare_blooming()
        super().save(*args, **kwargs)


class ProjectUser(AbstractUser):
    """A custom user model extending Django's AbstractUser.

    This model adds a many-to-many relationship with PlantProfile through
    the PlantCollection intermediary model.

    Attributes:
        plants (ManyToManyField): Collection of PlantProfile objects associated with the user
            through PlantCollection model.

    Example:
        >>> user = ProjectUser.objects.create(username='plantlover')
        >>> user.plants.all()
        <QuerySet []>
    """

    plants = models.ManyToManyField(
        PlantProfile, through="PlantCollection", verbose_name=_("Plants")
    )
    email_encrypted = models.TextField(
        blank=True, default=""
    )  # Store encrypted email for privacy
    email_hash = models.CharField(
        max_length=64, blank=True, default="", db_index=True
    )  # Store SHA256 hash of the email for efficient lookups
    objects = UserManager()

    def __str__(self):
        return str(self.username)

    def save(self, *args, **kwargs):
        # Override the save method to encrypt the email and store its hash before saving the user instance.
        self.email_encrypted = encrypt_email(self.email)
        self.email_hash = email_hash(self.email)
        super().save(*args, **kwargs)

    class Meta(AbstractUser.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["email_hash"],
                condition=~models.Q(email_hash=""),
                name="projectuser_email_hash_unique_nonempty",
            )
        ]


class PlantCollection(models.Model):
    """A model representing a collection of plants owned by users.

    This model creates a relationship between users and plant profiles, allowing users
    to maintain their personal collection of plants with optional details.

    Attributes:
        owner (ForeignKey): Reference to the ProjectUser who owns this plant collection entry.
        plants (ForeignKey): Reference to the PlantProfile being collected.
        details (CharField): Optional additional information about this specific plant collection entry.

    Meta:
        ordering: Ordered by the latin name of the plants.
        constraints: Ensures unique combinations of owner and plants to prevent duplicates.

    Returns:
        str: String representation in the format "owner, plants".
    """

    owner = models.ForeignKey(
        ProjectUser, on_delete=models.CASCADE, verbose_name=_("Owner")
    )
    plants = models.ForeignKey(
        PlantProfile, on_delete=models.CASCADE, verbose_name=_("Plants")
    )
    details = models.CharField(max_length=125, blank=True, verbose_name=_("Details"))

    def __str__(self):
        return f"{self.owner}, {self.plants}"

    class Meta:
        ordering = ["plants__latin_name"]
        constraints = [
            models.UniqueConstraint(
                name="unique_plant_owner", fields=["owner", "plants"]
            ),
        ]


class PlantMorphology(models.Model):
    """A model representing morphological elements or characteristics of plants such as flower, leave, seed, etc.

    This model stores various morphological descriptors that can be used to describe
    plant structures or features. Each element is unique and represents a specific
    morphological characteristic.

    Attributes:
        element (CharField): A unique text field (max 75 chars) representing a
            morphological characteristic or feature of a plant.

    Meta:
        ordering: Alphabetically by element name
        verbose_name_plural: "plant morphology"
    """

    element = models.CharField(
        max_length=75, blank=True, unique=True, verbose_name=_("Element")
    )

    def __str__(self):
        return self.element

    class Meta:
        ordering = ["element"]
        verbose_name_plural = _("plant morphology")


class PlantImage(models.Model):
    """A model representing an image associated with a plant profile.

    This model stores and manages plant images, including their metadata and physical image files.
    It handles image processing on save, automatically resizing images to a standard width while
    maintaining aspect ratio.

    Attributes:
        plant_profile (ForeignKey): Reference to the associated PlantProfile
        morphology_aspect (ForeignKey): Reference to the associated PlantMorphology
        title (str): Title of the image, max length 125 characters
        description (str): Optional description of the image, max length 55 characters
        photo_author (str): Name of the photographer, max length 125 characters
        photo_date (Date): Date when the photo was taken
        image (ImageField): The actual image file, stored in 'project/images'

    Methods:
        save(*args, **kwargs): Overridden save method that handles image processing
            - Deletes old image if being replaced
            - Resizes image to 720px width while maintaining aspect ratio
            - Applies EXIF rotation correction
            - Saves with maximum quality

        get_size(): Returns a dictionary containing the image's dimensions
            Returns:
                dict: Contains 'width' and 'height' keys with pixel values
                int: Returns 0 if the image file is not found

        delete(*args, **kwargs): Overridden delete method that ensures
            proper cleanup of the image file before deleting the model instance
    """

    plant_profile = models.ForeignKey(
        PlantProfile,
        on_delete=models.CASCADE,
        related_name="images",
        verbose_name=_("Plant Profile"),
    )
    morphology_aspect = models.ForeignKey(
        PlantMorphology, on_delete=models.CASCADE, verbose_name=_("Morphology Aspect")
    )
    title = models.CharField(verbose_name=_("Title"), max_length=125)
    description = models.CharField(
        verbose_name=_("Description"), max_length=55, blank=True
    )
    photo_author = models.CharField(verbose_name=_("Author"), max_length=125)
    photo_date = models.DateField(
        verbose_name=_("Photo Date"),
    )
    image = models.ImageField(upload_to="project/images/plants")

    class Meta:
        ordering = ["plant_profile__latin_name", "title"]

    def __str__(self) -> str:
        return f"{self.plant_profile.latin_name} - {self.morphology_aspect.element} - {self.title} - {self.photo_author}"

    def save(self, *args, **kwargs):
        """
        Override the save method to handle image processing before saving a PlantImage instance.

        This method performs the following operations:
        1. Deletes the existing image if it's being replaced
        2. Saves the instance using the parent class's save method
        3. Processes the new image:
            - Corrects image orientation using EXIF data
            - Resizes the image to a target width of 720px while maintaining aspect ratio
            - Saves the processed image with high quality (100)

        Args:
             *args: Variable length argument list for the save method
             **kwargs: Arbitrary keyword arguments for the save method

        Note:
             The method ensures proper cleanup by closing both the PIL Image object
             and the image file after processing.
        """
        # Delete any image that matches the plant_profile and morphology_aspect
        if not kwargs.pop("skip_duplicate_check", False):  # Add flag to avoid recursion
            try:
                existing = PlantImage.objects.filter(
                    plant_profile=self.plant_profile,
                    morphology_aspect=self.morphology_aspect,
                ).exclude(
                    pk=self.pk if self.pk else 0
                )  # Exclude current instance if it exists

                if existing.exists():
                    for img in existing:
                        # Delete the image file directly instead of using the model delete method
                        if img.image:
                            try:
                                img.image.delete(save=False)
                            except Exception as e:
                                raise ValueError(
                                    _("Error deleting image file: {e}").format(e=str(e))
                                )
                        # Use the direct database delete to avoid recursion
                        PlantImage.objects.filter(pk=img.pk).delete()
            except PlantImage.DoesNotExist:
                pass  # No existing image to delete

        super().save(*args, **kwargs)
        img = Image.open(self.image)
        img = ImageOps.exif_transpose(img)
        width, height = img.size
        target_width = 450
        h_coefficient = width / target_width
        target_height = height / h_coefficient
        img = img.resize((int(target_width), int(target_height)), Image.LANCZOS)
        # Preserve EXIF data including GPS coordinates
        exif = img.info.get("exif", b"")
        if exif:
            img.save(self.image.path, quality=100, exif=exif)
        else:
            img.save(self.image.path, quality=100)
        img.close()
        self.image.close()

    def get_size(self):
        """
        Gets the dimensions of the image associated with this instance.

        Returns:
            dict: A dictionary containing the width and height of the image in pixels.
                  Returns {'width': width, 'height': height} if successful,
                  or 0 if the image file is not found.

        Raises:
            Any other PIL.Image exceptions that may occur when opening the image.
        """
        try:
            img = Image.open(self.image)
        except FileNotFoundError:
            return 0
        width, height = img.size
        img.close()
        size = {"width": width, "height": height}
        return size

    def delete(self, *args, **kwargs):
        """
        Delete project instance and associated image.

        This method overrides the default delete() method to ensure proper cleanup of associated image files
        before deleting the project instance itself.

        Args:
            *args: Variable length argument list to pass to super().delete()
            **kwargs: Arbitrary keyword arguments to pass to super().delete()

        Returns:
            None

        Raises:
            No exceptions are raised as ValueError from image deletion is caught and ignored
        """
        try:
            self.image.delete()
        except ValueError:
            pass
        super().delete(*args, **kwargs)


class ObsoleteNames(Base):
    """
    A model representing obsolete names for plants.

    This model stores names that were previously used for plants but are no longer in use.
    It can be used to track historical nomenclature changes or synonyms.
    A plant profile can have multiple obsolete names associated with it.

    Attributes:
        plant_profile (ForeignKey): Reference to the PlantProfile this obsolete name belongs to.
        obsolete_name (CharField): The obsolete name of the plant (max 75 chars).

    Returns:
        str: String representation of the obsolete name value.
    """

    plant_profile = models.ForeignKey(
        PlantProfile,
        on_delete=models.CASCADE,
        related_name="obsolete_names",
        verbose_name=_("Plant Profile"),
    )
    obsolete_name = models.CharField(
        max_length=75, blank=True, verbose_name=_("Obsolete Name")
    )

    def __str__(self) -> str:
        return f"{self.plant_profile.latin_name} - {self.obsolete_name}"


class PlantComplementary(models.Model):
    """
    A model representing plant pairings (complementary plants) that grow well together.

    This model allows users to define relationships between different plants
    that are known to thrive together, enhancing complementary planting strategies.

    Attributes:
        plant_profile (ForeignKey): Reference to the PlantProfile this pairing belongs to.
        complement (ForeignKey): Reference to another PlantProfile that complements the first.

    Returns:
        str: String representation of the plant pairing in the format "Plant - Complement".
    """

    plant_profile = models.ForeignKey(
        PlantProfile,
        on_delete=models.CASCADE,
        related_name="plant",
        verbose_name=_("Plant Profile"),
    )
    complement = models.ForeignKey(
        PlantProfile,
        on_delete=models.CASCADE,
        related_name="complements",
        verbose_name=_("Complement"),
    )

    def __str__(self) -> str:
        return f"{self.plant_profile.latin_name}[{self.plant_profile.pk}] - {self.complement.latin_name}[{self.complement.pk}]"

    class Meta:
        unique_together = ("plant_profile", "complement")
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(plant_profile=models.F("complement")),
                name="different_plants",
            )
        ]
        ordering = ["plant_profile__latin_name", "complement__latin_name"]


class NarrativeType(models.Model):
    """A model representing the type of narrative for a plant profile such as Overall description, Pollinator information, etc.  Each narrative type can be associated with multiple plant profiles through the PlantNarrative model."""

    narrative_type = models.CharField(
        max_length=75, blank=True, unique=True, verbose_name=_("Type")
    )

    def __str__(self) -> str:
        return self.narrative_type


class PlantNarrative(models.Model):
    """A model representing a description of a plant profile with a specific narrative type such as Overall description, Pollinator information, etc.  Narrative types are defined in the NarrativeType model which is a foreign key in this model."""

    plant_profile = models.ForeignKey(
        PlantProfile,
        on_delete=models.CASCADE,
        related_name="narratives",
        verbose_name=_("Plant Profile"),
    )
    narrative_type = models.ForeignKey(
        NarrativeType,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        verbose_name=_("Narrative Type"),
    )
    description = models.TextField(blank=True, verbose_name=_("Description"))
    published = models.BooleanField(default=False, verbose_name=_("Published"))

    def __str__(self) -> str:
        narrative_label = (
            self.narrative_type.narrative_type if self.narrative_type else ""
        )
        return f"{self.plant_profile.latin_name} - {narrative_label}"


class CustomerManager(models.Manager):
    def create(self, **kwargs):
        """Create a new customer instance with the given email and other attributes."""
        email = kwargs.pop("email", None)

        if kwargs.get("application") is None:
            default_application = OrderSeedApplication.objects.order_by(
                "priority", "seed_application"
            ).first()
            if default_application is None:
                default_application = OrderSeedApplication.objects.create(
                    seed_application="Unspecified",
                    priority=0,
                )
            kwargs["application"] = default_application

        obj = self.model(**kwargs)
        if email is not None:
            obj.email = email
        obj.save(force_insert=True, using=self._db)
        return obj


class Customer(Base):
    """
    A model representing a customer.

    This model stores information about customers who may interact with the plant profiles
    with the intent of ordering seeds defined in the PlantProfile model.  Orders should not
    require the customer to create a user account.

    Attributes:
        name (CharField): The name of the customer (max 100 chars).
        email (EmailField): The email address of the customer (max 100 chars).
        address (CharField): The address of the customer (max 255 chars).

    Returns:
        str: String representation of the customer name.
    """

    first_name = models.CharField(max_length=100, verbose_name=_("First Name"))
    last_name = models.CharField(max_length=100, verbose_name=_("Last Name"))
    email_encrypted = models.TextField(blank=True, default="")
    email_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    address = models.CharField(max_length=255, verbose_name=_("Address"))
    city = models.CharField(max_length=100, verbose_name=_("City"))
    province = models.CharField(max_length=100, verbose_name=_("Province"))
    postal_code = models.CharField(max_length=20, verbose_name=_("Postal Code"))
    application = models.ForeignKey(
        "OrderSeedApplication",
        on_delete=models.PROTECT,
        null=False,
        blank=False,
        verbose_name=_("Order Application"),
        related_name="customers",
    )
    staying_in_touch = models.BooleanField(
        default=False, verbose_name=_("Staying in Touch")
    )
    accept_substitutes = models.BooleanField(
        default=False, verbose_name=_("Accept Substitutes")
    )  # a field to indicate if the customer is willing to accept substitute seeds if the requested seeds are unavailable
    objects = CustomerManager()

    def __str__(self) -> str:
        return f"{self.first_name} {self.last_name}"

    @property
    def email(self) -> str:
        return decrypt_email(self.email_encrypted)

    @property
    def safe_email(self) -> str:
        """Best-effort email for display contexts that should not crash on bad data."""
        try:
            return self.email
        except (InvalidToken, ImproperlyConfigured):
            logger.warning(
                "Unable to decrypt customer email for display",
                extra={"customer_id": self.pk},
            )
            return ""

    @email.setter
    def email(self, value: str):
        self.email_encrypted = encrypt_email(value)
        self.email_hash = email_hash(value)

    def save(self, *args, **kwargs):
        if self.email_encrypted and not self.email_hash:
            self.email_hash = email_hash(decrypt_email(self.email_encrypted))
        super().save(*args, **kwargs)

    def shipping_address(self) -> str:
        """
        Returns the full shipping address of the customer.

        This method constructs a formatted string representing the customer's
        complete shipping address, including customer name, street address, city, province, and postal code.

        Returns:
            str: The full shipping address in the format " first_name last_name, address, city, province, postal_code".
        """
        return f"{self.first_name} {self.last_name},{self.address}, {self.city}, {self.province}, {self.postal_code}"


class ShoppingCart(models.Model):
    """
    A model representing a shopping cart for customers.

    This model stores temporary plant seed selections before checkout.
    Once the customer completes purchase, these items are moved to an Order.

    Attributes:
        customer (ForeignKey): Reference to the Customer who owns the cart.
        plant_profile (ForeignKey): Reference to the PlantProfile in the cart.
        quantity (IntegerField): The quantity of seeds in the cart.
        added_date (DateTimeField): When the item was added to cart.
    """

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="shopping_carts",
        verbose_name=_("Customer"),
    )
    plant_profile = models.ForeignKey(
        PlantProfile,
        on_delete=models.CASCADE,
        verbose_name=_("Plant Profile"),
    )
    quantity = models.IntegerField(verbose_name=_("Quantity"))
    added_date = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.customer.first_name} {self.customer.last_name} - {self.plant_profile.latin_name} (qty: {self.quantity})"

    class Meta:
        unique_together = ("customer", "plant_profile")
        verbose_name_plural = "Shopping carts"


class OrderSeedApplication(models.Model):
    """A model that describes how the customer intends to use the seeds.
    Typical exemples include restoration project, personal garden, school project, etc.
    It provides options that can be selected when placing an order.

    Attributes:
        seed_application (TextField): A brief description of the application (max 255 chars).
        has_max_items (bool): Whether the cart item limit applies.
    """

    seed_application = models.CharField(
        max_length=255, blank=True, verbose_name=_("Seed Application")
    )
    priority = models.SmallIntegerField(
        default=0,
        verbose_name=_("Priority"),
        help_text=_("Lower numbers indicate higher priority. 0 means no priority."),
    )
    has_max_items = models.BooleanField(
        default=True,
        verbose_name=_("Limit cart items"),
        help_text=_("Apply the maximum cart item limit to this application."),
    )

    def __str__(self) -> str:
        return self.seed_application

    class Meta:
        ordering = ["seed_application"]


class Order(models.Model):
    """
    A model representing a customer order for plant seeds.

    This model stores information about orders placed by customers. Each order
    is associated with a customer and tracks the order date, status, and donation.
    Individual items in the order are stored in the OrderItem model.

    Attributes:
        customer (ForeignKey): Reference to the Customer who placed the order.
        order_date (DateTimeField): Timestamp when the order was created.
        status (CharField): Current status of the order (processing, completed, cancelled, etc.).
        donation_amount (DecimalField): Optional donation amount made with the order.
        customer_note (TextField): Optional notes about the order.
        pdf_generated_at (DateTimeField): Timestamp when the order PDF was generated.
        pdf_generated_by (ForeignKey): Reference to the user who generated the PDF.
        pdf_generated_count (PositiveIntegerField): Number of times the PDF has been generated.

    Returns:
        str: String representation of the order in the format "Order #ID - Customer - Date".
    """

    ORDER_STATUS_CHOICES = [
        ("processing", _("Processing")),
        ("completed", _("Completed")),
        ("shipped", _("Shipped")),
        ("cancelled", _("Cancelled")),
    ]

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="orders",
        verbose_name=_("Customer"),
    )
    order_date = models.DateTimeField(auto_now_add=True, verbose_name=_("Order Date"))
    status = models.CharField(
        max_length=20,
        choices=ORDER_STATUS_CHOICES,
        default="processing",
        verbose_name=_("Status"),
    )
    donation_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name=_("Donation Amount"),
        help_text=_("Optional donation amount in addition to seed order."),
    )
    customer_note = models.TextField(blank=True, verbose_name=_("Customer Notes"))
    pdf_generated_at = models.DateTimeField(null=True, blank=True)
    pdf_generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="generated_order_pdfs",
    )
    pdf_generated_count = models.PositiveIntegerField(default=0)

    def __str__(self) -> str:
        return f"Order #{self.id} - {self.customer.first_name} {self.customer.last_name} - {self.order_date.strftime('%Y-%m-%d')}"

    class Meta:
        ordering = ["-order_date"]


class OrderScanImportAudit(Base):
    """Audit scanner import batches used to close orders in bulk."""

    imported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="order_scan_import_audits",
    )
    source_filename = models.CharField(max_length=255, blank=True)
    raw_payload = models.TextField(blank=True)
    parsed_order_ids = models.JSONField(default=list, blank=True)
    closed_order_ids = models.JSONField(default=list, blank=True)
    already_closed_order_ids = models.JSONField(default=list, blank=True)
    skipped_order_ids = models.JSONField(default=list, blank=True)
    missing_order_ids = models.JSONField(default=list, blank=True)
    invalid_entries = models.JSONField(default=list, blank=True)

    def __str__(self) -> str:
        return f"Order scan import #{self.id}"

    class Meta:
        ordering = ["-created"]


class OrderItem(Base):
    """
    A model representing individual items in an order.

    This model stores details about each plant profile in an order, including
    the quantity ordered. Seeds are free, but the quantity is tracked for record-keeping.

    Attributes:
        order (ForeignKey): Reference to the Order this item belongs to.
        plant_profile (ForeignKey): Reference to the PlantProfile being ordered.
        quantity (IntegerField): The quantity of seeds ordered.

    Returns:
        str: String representation in the format "Order #ID - Plant".
    """

    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name=_("Order"),
    )
    plant_profile = models.ForeignKey(
        PlantProfile,
        on_delete=models.PROTECT,
        verbose_name=_("Plant Profile"),
    )
    quantity = models.IntegerField(verbose_name=_("Quantity"))

    def __str__(self) -> str:
        return f"Order #{self.order.id} - {self.plant_profile.latin_name} (qty: {self.quantity})"

    class Meta:
        verbose_name_plural = "Order Items"
        unique_together = ("order", "plant_profile")


class StripeWebhookEvent(Base):
    """Track Stripe webhook events for idempotent processing."""

    stripe_event_id = models.CharField(max_length=255, unique=True)
    event_type = models.CharField(max_length=255)
    livemode = models.BooleanField(default=False)
    payload = models.JSONField(default=dict)
    processing_error = models.TextField(blank=True)

    def __str__(self) -> str:
        return f"{self.event_type} ({self.stripe_event_id})"

    class Meta:
        ordering = ["-created"]


class Donation(Base):
    """Persist successful and failed donation payment attempts from Stripe."""

    STATUS_PENDING = "pending"
    STATUS_SUCCEEDED = "succeeded"
    STATUS_FAILED = "failed"
    STATUS_CANCELLED = "cancelled"

    STATUS_CHOICES = [
        (STATUS_PENDING, _("Pending")),
        (STATUS_SUCCEEDED, _("Succeeded")),
        (STATUS_FAILED, _("Failed")),
        (STATUS_CANCELLED, _("Cancelled")),
    ]

    stripe_checkout_session_id = models.CharField(max_length=255, blank=True)
    stripe_payment_intent_id = models.CharField(max_length=255, blank=True)
    stripe_subscription_id = models.CharField(max_length=255, blank=True)
    stripe_customer_id = models.CharField(max_length=255, blank=True)
    stripe_invoice_id = models.CharField(
        max_length=255, blank=True, null=True, unique=True
    )
    order = models.ForeignKey(
        "Order",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="donations",
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=10, default="cad")
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
    )
    is_recurring = models.BooleanField(default=False)
    donor_email = models.EmailField(blank=True)
    donor_name = models.CharField(max_length=255, blank=True)
    donor_address = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"Donation {self.id} - {self.amount} {self.currency} ({self.status})"

    class Meta:
        ordering = ["-created"]
