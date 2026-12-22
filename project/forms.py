from django import forms
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.forms import ModelForm
from django.utils.dates import MONTHS
from django.utils.translation import gettext_lazy as _

from project import models
from project.email_security import email_hash


class TextAreaField(forms.CharField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault(
            "widget",
            forms.Textarea(
                attrs={"class": "input-textarea", "rows": 4, "style": "width: 500px;"}
            ),
        )
        super().__init__(*args, **kwargs)


class PlantProfileForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile

        fields = [
            "english_name",  #
            "french_name",  #
            "latin_name",  #
            "bloom_start",  #
            "bloom_end",  #
            "max_height",  #
            "stratification_detail",  #
            "stratification_duration",  #
            "sowing_depth",  #
            "harvesting_start",  #
            "harvesting_indicator",  #
            "harvesting_mean",  #
            "seed_head",  #
            "remove_non_seed_material",  #
            "seed_viability_test",  #
            "seed_storage",  #
            "one_cultivar",  #
            "packaging_measure",  #
            "seed_preparation",  #
            "envelope_label_link",  #
            "harvesting_video_link",  #
            "seed_storage_label_info",  #
            "notes",  #
            "germinate_easy",  #
            "rock_garden",  #
            "rain_garden",  #
            "shoreline_rehab",  #
            "container_suitable",  #
            "ground_cover",  #
            "woodland_garden",  #
            "seed_availability",  #
            "keystones_species",  #
            "drought_tolerant",  #
            "salt_tolerant",  #
            "deer_tolerant",  #
            "easy_to_contain",  #
            "bloom_colour",
            "growth_habit",  #
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for __, field in self.fields.items():
            field.widget.attrs.update({"class": "input"})
            field.required = False

    def clean(self):
        cleaned_data = super().clean()
        min_height = cleaned_data.get("min_height")
        max_height = cleaned_data.get("max_height")
        latin_name = cleaned_data.get("latin_name")
        if min_height and max_height and min_height > max_height:
            raise ValidationError(
                _(
                    "%(latin_name): Minimum height (%(min_height)) must be smaller than maximum height (%(max_height))"
                )
                % {
                    "latin_name": latin_name,
                    "min_height": min_height,
                    "max_height": max_height,
                }
            )

        bloom_start = cleaned_data.get("bloom_start")
        bloom_end = cleaned_data.get("bloom_end")
        if bloom_end and bloom_start and bloom_start > bloom_end:
            raise ValidationError(
                _(
                    "Beginning of blooming period (%(bloom_start)) must be before end of blooming period (%(bloom_end))"
                )
                % {
                    "bloom_start": MONTHS[bloom_start],
                    "bloom_end": MONTHS[bloom_end],
                }
            )


class PlantProfileSearchForm(forms.Form):
    plant_name = forms.CharField(max_length=100)


class SearchPlantForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile

        fields = [
            "english_name",
            "french_name",
            "latin_name",
            "bloom_start",
            "bloom_end",
            "max_height",
            "stratification_duration",
            "harvesting_start",
            "germinate_easy",
            "seed_availability",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for __, field in self.fields.items():
            field.widget.attrs.update({"class": "input"})
            field.required = False


class AdminLibrarySettingForm(forms.ModelForm):
    class Meta:
        model = models.LibrarySetting
        fields = ["is_shop_open", "is_accepting_seeds", "is_accepting_donations"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminOrderSeedApplicationForm(forms.ModelForm):
    class Meta:
        model = models.OrderSeedApplication
        fields = ["seed_application", "priority", "has_max_items"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminOrderScanImportForm(forms.Form):
    scan_file = forms.FileField(required=False, label=_("Scanner export file"))
    scan_values = forms.CharField(
        required=False,
        label=_("Scanned values"),
        widget=forms.Textarea(
            attrs={"class": "input-textarea", "rows": 10, "style": "width: 500px;"}
        ),
        help_text=_(
            "Optional: paste one value per line when no file export is available."
        ),
    )

    def clean(self):
        cleaned_data = super().clean()
        scan_file = cleaned_data.get("scan_file")
        scan_values = (cleaned_data.get("scan_values") or "").strip()
        if not scan_file and not scan_values:
            raise ValidationError(
                _("Upload a scanner export file or paste at least one scanned value.")
            )
        return cleaned_data


class AdminColourForm(forms.ModelForm):
    class Meta:
        model = models.BloomColour
        fields = ["bloom_colour_en", "bloom_colour_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminLifespanForm(forms.ModelForm):
    class Meta:
        model = models.PlantLifespan
        fields = ["lifespan_en", "definition_en", "lifespan_fr", "definition_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class EnvironmentalRequirementsForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile
        fields = [
            "full_sun",
            "part_shade",
            "full_shade",
            "moisture_dry",
            "moisture_medium",
            "moisture_wet",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class HabitForm(forms.ModelForm):
    class Meta:
        model = models.GrowthHabit
        fields = ["growth_habit_en", "growth_habit_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminHarvestingIndicatorForm(forms.ModelForm):
    harvesting_indicator_en = TextAreaField(label=_("Harvesting Indicator (English)"))
    harvesting_indicator_fr = TextAreaField(label=_("Harvesting Indicator (French)"))

    class Meta:
        model = models.HarvestingIndicator
        fields = ["harvesting_indicator_en", "harvesting_indicator_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminHarvestingMeanForm(forms.ModelForm):
    harvesting_mean_en = TextAreaField(label=_("Harvesting Mean (English)"))
    harvesting_mean_fr = TextAreaField(label=_("Harvesting Mean (French)"))

    class Meta:
        model = models.HarvestingMean
        fields = ["harvesting_mean_en", "harvesting_mean_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminSeedHeadForm(forms.ModelForm):
    class Meta:
        model = models.SeedHead
        fields = ["seed_head_en", "seed_head_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminSeedViabilityTestForm(forms.ModelForm):
    class Meta:
        model = models.SeedViabilityTest
        fields = ["seed_viability_test_en", "seed_viability_test_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminSeedStorageForm(forms.ModelForm):
    # seed_storage = forms.CharField(
    #     label="Seed Storage",
    #     max_length=120,
    #     widget=forms.Textarea(
    #         attrs={"class": "input", "style": "width: 500px;", "rows": "4"},
    #     ),
    # )
    seed_storage_en = TextAreaField(label=_("Seed Storages (English)"))
    seed_storage_fr = TextAreaField(label=_("Seed Storages (French)"))

    class Meta:
        model = models.SeedStorage
        fields = ["seed_storage_en", "seed_storage_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminOneCultivarForm(forms.ModelForm):
    one_cultivar_en = forms.CharField(
        label=_("Cultivar (English)"),
        max_length=120,
        widget=forms.Textarea(
            attrs={"class": "input", "style": "width: 500px;", "rows": "4"},
        ),
    )
    one_cultivar_fr = forms.CharField(
        label=_("Cultivar (French)"),
        max_length=120,
        widget=forms.Textarea(
            attrs={"class": "input", "style": "width: 500px;", "rows": "4"},
        ),
    )

    class Meta:
        model = models.OneCultivar
        fields = ["one_cultivar_en", "one_cultivar_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminSowingDepthForm(forms.ModelForm):
    class Meta:
        model = models.SowingDepth
        fields = ["sowing_depth_en", "sowing_depth_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminStratificationDurationForm(forms.ModelForm):
    class Meta:
        model = models.StratificationDuration
        fields = ["stratification_duration"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminPackagingMeasureForm(forms.ModelForm):
    class Meta:
        model = models.PackagingMeasure
        fields = ["packaging_measure_en", "packaging_measure_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminSeedPreparationForm(forms.ModelForm):
    class Meta:
        model = models.SeedPreparation
        fields = ["seed_preparation_en", "seed_preparation_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminSeedEventTableForm(forms.ModelForm):
    class Meta:
        model = models.SeedEventTable
        fields = ["seed_event_table_en", "seed_event_table_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminToxicityIndicatorForm(forms.ModelForm):
    class Meta:
        model = models.ToxicityIndicator
        fields = ["toxicity_indicator_en", "toxicity_indicator_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminConservationStatusForm(forms.ModelForm):
    class Meta:
        model = models.ConservationStatus
        fields = ["conservation_status_en", "conservation_status_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminButterflySpeciesForm(forms.ModelForm):
    class Meta:
        model = models.ButterflySpecies
        fields = [
            "latin_name",
            "english_name",
            "french_name",
            "french_name_source",
            "inaturalist_taxon_id",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminBeeSpeciesForm(forms.ModelForm):
    class Meta:
        model = models.BeeSpecies
        fields = [
            "latin_name",
            "english_name",
            "french_name",
            "french_name_source",
            "inaturalist_taxon_id",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminNonNativeSpeciesForm(forms.ModelForm):
    class Meta:
        model = models.NonNativeSpecies
        fields = ["latin_name", "english_name_en", "english_name_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminEcozoneForm(forms.ModelForm):
    class Meta:
        model = models.Ecozone
        fields = ["ecozone_en", "ecozone_fr"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminImageForm(forms.ModelForm):
    class Meta:
        model = models.PlantImage
        fields = [
            "image",
            "morphology_aspect",
            "title",
            "description",
            "plant_profile",
            "photo_author",
        ]

    def __init__(self, *args, **kwargs):
        plant_profile_pk = kwargs.pop("plant_profile_pk", None)
        super().__init__(*args, **kwargs)
        if plant_profile_pk:
            self.fields["plant_profile"].initial = plant_profile_pk


class AdminPlantMorphologyForm(forms.ModelForm):
    class Meta:
        model = models.PlantMorphology
        fields = [
            "element_en",
            "element_fr",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class ProjectUserForm(ModelForm):
    class Meta:
        model = models.ProjectUser
        fields = ["username", "email", "first_name", "last_name", "password"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["password"].widget = forms.PasswordInput()
        if self.instance.pk:
            self.fields["password"].required = False
            self.fields["password"].label = _(
                "New password (leave blank to keep the current password)"
            )

        for __, field in self.fields.items():
            field.widget.attrs.update({"class": "input"})

    def validate_email_unique(self, email):
        digest = email_hash(email)
        if (
            digest
            and models.ProjectUser.objects.filter(email_hash=digest)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise ValidationError(
                _("A user with this email address already exists."),
                code="duplicate",
            )

    def clean_email(self):
        email = self.cleaned_data["email"]
        self.validate_email_unique(email)
        return email


class GroupForm(forms.ModelForm):
    name = forms.CharField(label=_("Group Name"), max_length=150)
    permissions = forms.ModelMultipleChoiceField(
        queryset=Permission.objects.all(),
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label=_("Group Permissions"),
    )

    class Meta:
        model = Group
        fields = ["name", "permissions"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class PlantCollectionForm(forms.ModelForm):
    class Meta:
        model = models.PlantCollection
        fields = ["details"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class PlantIdentificationInformationForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile
        fields = [
            "is_draft",
            "is_active",
            "is_needed",
            "is_accepted",
            "not_accepted_reason",
            "has_notice",
            "notice_detail",
            "show_bees_supported_info",
            "show_butterflies_supported_info",
            "show_complementary_plants_info",
            "show_ecological_benefits_info",
            "show_ecozones_info",
            "show_env_requirements_info",
            "show_gardener_friendly_info",
            "show_harvesting_info",
            "show_inaturalist_link_info",
            "show_landscape_uses_info",
            "show_obsolete_names_info",
            "show_sowing_info",
            "show_tolerates_info",
            "show_vascan_map_info",
            "show_alternative_to_info",
            "latin_name",
            "english_name",
            "french_name",
            "taxon",
            "inaturalist_taxon",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # latin_name required
        self.fields["latin_name"].required = True


class PlantGrowthCharacteristicsForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile
        fields = [
            "bloom_start",
            "bloom_end",
            "bloom_colour",
            "max_height",
            "max_width",
            "lifespan",
            "spring_ephemeral",
            "growth_habit",
            "spread_by_rhizome",
            "does_not_spread",
            "dioecious",
            "germinate_easy",
            "self_seeding",
            "beginner_friendly",
            "transplantation_tolerant",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class PlantLandscapeUseAndApplicationForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile
        fields = [
            "pollinator_garden",
            "rock_garden",
            "rain_garden",
            "shoreline_rehab",
            "container_suitable",
            "school_garden",
            "ground_cover",
            "woodland_garden",
            "boulevard_garden_tolerant",
            "wetland_garden",
            "easy_to_contain",
            "hedge",
            "foot_traffic_tolerant",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class PlantEcologicalBenefitsForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile
        fields = [
            "bees",
            "bee_host",
            "bird_friendly",
            "butterflies",
            "butterfly_host",
            "hummingbird_friendly",
            "keystones_species",
            "pollinator_garden",
            "deer_tolerant",
            "rabbit_tolerant",
            "drought_tolerant",
            "foot_traffic_tolerant",
            "juglone_tolerant",
            "nitrogen_fixer",
            "salt_tolerant",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class PlantSubstituteToForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile
        fields = [
            "substitute_for_non_native",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class PlantSpecialFeaturesAndConsiderationForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile
        fields = [
            "septic_tank_safe",
            "produces_burs",
            "cause_skin_rashes",
            "toxicity_indicator",
            "toxicity_indicator_notes",
            "alternative_to_notes",
            "grasp_candidate",
            "grasp_candidate_notes",
            "conservation_status",
            "native_to_ottawa_region",
            "ecozones",
            "is_native_to_AB",
            "is_native_to_BC",
            "is_native_to_MB",
            "is_native_to_NB",
            "is_native_to_NL",
            "is_native_to_NS",
            "is_native_to_ON",
            "is_native_to_PE",
            "is_native_to_QC",
            "is_native_to_SK",
            "is_native_to_YT",
            "is_native_to_NT",
            "is_native_to_NU",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class PlantHarvestingForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile
        fields = [
            "harvesting_start",
            "seed_per_envelope",
            "harvesting_indicator",
            "harvesting_mean",
            "seed_viability_test",
            "seed_head",
            "remove_non_seed_material",
            "seed_storage",
            "one_cultivar",
            "harvesting_video_link",
            "harvesting_notes",
        ]


class PlantSowingForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile
        fields = [
            "sowing_depth",
            "stratification_detail",
            "stratification_duration",
            "double_dormancy",
            "sowing_notes",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class PlantSeedDistributionForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile
        fields = [
            "packaging_measure",
            "seed_preparation",
            "sowing_label_instructions",
            "sowing_notes",
            "envelope_label_link",
            "seed_storage",
            "seed_event_table",
            "notes",
            "accepting_seed",
            "seed_availability",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class PlantIntroductoryGardeningExperienceForm(forms.ModelForm):
    class Meta:
        model = models.PlantProfile
        fields = [
            "beginner_friendly",
            "does_not_spread",
            "germinate_easy",
            "self_seeding",
            "starter_pack_shade",
            "starter_pack_sun_dry",
            "starter_pack_sun_wet",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class ShoppingCartForm(forms.ModelForm):
    """
    Form for managing shopping cart items.

    This form allows users to create and update shopping cart entries by selecting
    a customer, a plant profile, and specifying the desired quantity.

    Attributes:
        customer: ForeignKey field linking to the Customer model.
        plant_profile: ForeignKey field linking to the PlantProfile model.
        quantity: IntegerField representing the number of items in the cart.
    """

    class Meta:
        model = models.ShoppingCart
        fields = [
            "customer",
            "plant_profile",
            "quantity",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminPlantNarrativeForm(forms.ModelForm):
    class Meta:
        model = models.PlantNarrative
        fields = [
            "plant_profile",
            "narrative_type",
            "description",
            "published",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class AdminPlantNarrativeTypeForm(forms.ModelForm):
    class Meta:
        model = models.NarrativeType
        fields = [
            "narrative_type_en",
            "narrative_type_fr",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class CustomerAddressForm(forms.ModelForm):
    class Meta:
        model = models.Customer
        fields = ["address", "city", "province", "postal_code"]
        labels = {
            "address": _("Street Address"),
            "city": _("City"),
            "province": _("Province"),
            "postal_code": _("Postal Code"),
        }
        help_texts = {
            "address": _(
                "Please manually add your appartment or PO Box number in this field as necessary."
            ),
        }
        widgets = {
            "address": forms.TextInput(attrs={"autocomplete": "street-address"}),
            "city": forms.TextInput(attrs={"autocomplete": "address-level2"}),
            "province": forms.TextInput(attrs={"autocomplete": "address-level1"}),
            "postal_code": forms.TextInput(attrs={"autocomplete": "postal-code"}),
        }


class CustomerForm(forms.ModelForm):
    """
    Form for creating a customer profile.
    Used for customers who want to order seeds without creating a user account.
    """

    email = forms.EmailField(
        required=True,
        label=_("Email Address"),
        widget=forms.EmailInput(
            attrs={"class": "form-control", "placeholder": _("Email Address")}
        ),
    )

    class Meta:
        model = models.Customer
        fields = [
            "first_name",
            "last_name",
            "application",
            "address",
            "city",
            "province",
            "postal_code",
            "staying_in_touch",
            "accept_substitutes",
        ]
        widgets = {
            "first_name": forms.TextInput(
                attrs={"class": "form-control", "placeholder": _("First Name")}
            ),
            "last_name": forms.TextInput(
                attrs={"class": "form-control", "placeholder": _("Last Name")}
            ),
            "application": forms.Select(
                attrs={"class": "form-control", "required": "required"}
            ),
            "address": forms.TextInput(
                attrs={"class": "form-control", "placeholder": _("Street Address")}
            ),
            "city": forms.TextInput(
                attrs={"class": "form-control", "placeholder": _("City")}
            ),
            "province": forms.TextInput(
                attrs={"class": "form-control", "placeholder": _("Province")}
            ),
            "postal_code": forms.TextInput(
                attrs={"class": "form-control", "placeholder": _("Postal Code")}
            ),
            "staying_in_touch": forms.CheckboxInput(
                attrs={
                    "class": "form-control",
                    "id": "staying_in_touch",
                }
            ),
            "accept_substitutes": forms.CheckboxInput(
                attrs={
                    "class": "form-control",
                    "id": "accept_substitutes",
                }
            ),
        }
        labels = {
            "first_name": _("First Name"),
            "last_name": _("Last Name"),
            "application": _("Order Application"),
            "address": _("Street Address"),
            "postal_code": _("Postal Code"),
            "staying_in_touch": _(
                "I agree to be notified by the Seed Library when plant and seed giveaways are held and when the seed mailout is launched."
            ),
            "accept_substitutes": _(
                "I agree that the Seed Library volunteers can substitute species when what I ordered is not available anymore."
            ),
        }

    def clean_email(self):
        """Validate email format."""
        email = self.cleaned_data.get("email", "").strip()
        if not email:
            raise ValidationError(_("Email is required."))
        return email

    def save(self, commit=True):
        """Override save method to handle email encryption and hashing."""
        instance = super().save(commit=False)
        instance.email = self.cleaned_data["email"]
        instance.staying_in_touch = self.cleaned_data.get("staying_in_touch", False)
        if commit:
            instance.save()
        return instance

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["application"].queryset = (
            models.OrderSeedApplication.objects.order_by("priority", "seed_application")
        )
        if (
            self.instance and self.instance.pk
        ):  # If the instance exists (i.e., we are editing an existing customer), set the initial value of the email field to the decrypted email.
            self.fields["email"].initial = self.instance.email
