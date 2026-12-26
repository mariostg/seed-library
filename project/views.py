import csv
import io
import json
import logging
import re
from datetime import datetime
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from urllib.parse import urlparse

from celery.result import AsyncResult
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group, Permission
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.core.paginator import Paginator
from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, transaction
from django.db.models import Count, Prefetch, RestrictedError, Sum
from django.db.utils import IntegrityError as DbIntegrityError
from django.http import FileResponse, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.html import format_html
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST
from kombu.exceptions import OperationalError
from reportlab.lib.colors import black, red
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas

try:
    import stripe
except ImportError:  # pragma: no cover - dependency should be available in runtime
    stripe = None

from django.views.decorators.cache import cache_page

from project import filters, forms, models, utils, vascan
from project.acl_handler import group_required
from project.models import PlantProfile, ProjectUser
from project.tasks import (
    generate_filtered_orders_pdf_task,
    get_orders_pdf_retention_days,
    send_donation_receipt_task,
    send_order_shipped_task,
)

logger = logging.getLogger(__name__)


# Cache the product catalog for 5 minutes
@cache_page(60 * 5)
def plant_catalog_view(request):
    plants = PlantProfile.objects.all().only("id", "name", "description", "family")
    return render(request, "catalog.html", {"plants": plants})


# Create your views here.
def index(request):
    return render(request, "project/plant-catalogue-intro.html")


@group_required("Library Manager")
def toggle_availability(request, pk):
    plant = utils.single_plant(pk, request)
    plant.seed_availability = not plant.seed_availability
    plant.save()
    plant = utils.single_plant(pk, request)
    context = {"pk": plant.pk, "availability": plant.seed_availability}
    return JsonResponse(context)
    # return render(request, "project/update-availability.html", context)


@group_required("Library Manager")
def toggle_is_active(request, pk):
    plant = utils.single_plant(pk, request)
    plant.is_active = not plant.is_active
    plant.save()
    plant = utils.single_plant(pk, request)
    context = {"pk": plant.pk, "is_active": plant.is_active}
    return JsonResponse(context)


@group_required("Library Manager")
def toggle_seed_needed(request, pk):
    plant = utils.single_plant(pk, request)
    plant.is_needed = not plant.is_needed
    plant.save()
    plant = utils.single_plant(pk, request)
    context = {"pk": plant.pk, "is_needed": plant.is_needed}
    return JsonResponse(context)


@group_required("Library Manager")
def toggle_seed_accepting(request, pk):
    plant = utils.single_plant(pk, request)
    plant.accepting_seed = not plant.accepting_seed
    plant.save()
    plant = utils.single_plant(pk, request)
    context = {"pk": plant.pk, "accepting_seed": plant.accepting_seed}
    return JsonResponse(context)


@group_required("Library Manager")
def toggle_plant_accepted(request, pk):
    plant = utils.single_plant(pk, request)
    plant.is_accepted = not plant.is_accepted
    plant.save()
    plant = utils.single_plant(pk, request)
    context = {"pk": plant.pk, "is_accepted": plant.is_accepted}
    return JsonResponse(context)


def plant_profile_page(request, pk):
    plant: models.PlantProfile = utils.single_plant(pk, request)
    if not plant:
        return render(request, "core/404.html", status=404)

    plant_narratives = models.PlantNarrative.objects.filter(plant_profile=plant)

    image_count = plant.images.all().count()

    is_row_garden = plant.boulevard_garden_tolerant and plant.max_height <= 2
    landscape_use = (
        # garden_suitability
        plant.container_suitable
        or plant.rain_garden
        or plant.rock_garden
        or plant.school_garden
        or plant.shoreline_rehab
        or plant.wetland_garden
        or plant.woodland_garden
        # functional_use
        or plant.ground_cover
        or plant.hedge
        or is_row_garden
    )
    ecological_benefits = (
        # wildlife_interaction
        plant.bird_friendly
        or plant.bee_host
        or plant.butterfly_host
        or plant.nitrogen_fixer
        or plant.keystones_species
    )
    bloom_start = utils.MONTHS[plant.bloom_start]
    bloom_end = utils.MONTHS[plant.bloom_end]
    sow_before = utils.sow_before(plant)
    is_toxic = utils.is_plant_toxic(plant)
    # !This will need to be refactored by including a boolean field in the ConservationStatus model
    endangered_values = (
        "Critically Imperiled",
        "Presumed Extirpated",
        "Imperiled",
        "Vulnerable",
    )

    if plant.conservation_status:
        endangered = plant.conservation_status.conservation_status in endangered_values
    else:
        endangered = False

    # if plant.seed_viability_test length > 100 and it contains more than 2 sentences, split it into a list for better display
    seed_viability_test_list = utils.plant_split_long_string(
        plant.seed_viability_test.__str__()
    )

    # Seed storage check for long text
    seed_storage_list = utils.plant_split_long_string(plant.seed_storage.__str__())

    harvesting_mean_list = utils.plant_split_long_string(
        plant.harvesting_mean.__str__()
    )

    harvesting_indicator_list = utils.plant_split_long_string(
        plant.harvesting_indicator.__str__()
    )

    # check if plant video link is a valid url
    is_valid_video_url = utils.is_valid_url(plant.harvesting_video_link)
    if not is_valid_video_url:
        plant.harvesting_video_link = ""

    # Keep primary image selection logic centralized in utils for consistency.
    plant_image = utils.plant_primary_image(plant)

    context = {
        "plant": plant,
        "image_count": image_count,
        "title": plant.latin_name,
        "bloom_start": bloom_start,
        "bloom_end": bloom_end,
        "landscape_use": landscape_use,
        "is_row_garden": is_row_garden,
        "ecological_benefits": ecological_benefits,
        "sow_before": sow_before,
        "is_toxic": is_toxic,
        "endangered": endangered,
        "seed_viability_test_list": seed_viability_test_list,
        "seed_storage_list": seed_storage_list,
        "harvesting_mean_list": harvesting_mean_list,
        "harvesting_indicator_list": harvesting_indicator_list,
        "plant_image": plant_image,
        "plant_narratives": plant_narratives,
    }
    return render(request, "project/plant_profile/plant-profile-page.html", context)


@group_required("NA")
def plant_profile_add(request):
    context = {
        "title": _("Create Plant Profile"),
        "url_name": "index",
    }
    if request.method == "POST":
        form = forms.PlantProfileForm(request.POST)
        if form.is_valid():
            context["form"] = form
            vascan_result = utils.vascan_query(form.cleaned_data["latin_name"])
            taxon_id = utils.extract_taxon_id(vascan_result)

            obj: models.PlantProfile = form.save(commit=False)
            obj.taxon = taxon_id
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Plant {latin_name} exists already.").format(
                        latin_name=obj.latin_name
                    ),
                )
                return render(
                    request,
                    "project/plant-profile-form.html",
                    context,
                )
            except ValueError as e:
                messages.error(request, e)
        else:
            messages.error(request, "Plant Profile not valid.")
            context["form"] = form
    else:
        context["form"] = forms.PlantProfileForm
    return render(request, "project/plant-profile-form.html", context)


@group_required("NA")
def plant_profile_update(request, pk):
    context = {
        "title": _("Update Plant Profile"),
        "url_name": "index",
    }
    obj = utils.single_plant(pk, request)
    context["form"] = forms.PlantProfileForm(instance=obj)
    if request.method == "POST":
        form = forms.PlantProfileForm(request.POST, instance=obj)
        context["form"] = form
        if form.is_valid():
            form.save()
            return redirect("plant-profile-page", pk=obj.pk)
    return render(request, "project/plant-profile-form.html", context)


@group_required("Plant Profile Manager")
def plant_profile_delete(request, pk):
    plant: models.PlantProfile = utils.single_plant(pk, request)
    if request.method == "POST":
        try:
            plant.delete()
        except RestrictedError:
            messages.info(
                request,
                _(
                    "Plant Profile %(name)s ne peut-être effacée car il existe des éléments associés."
                )
                % {"name": plant.latin_name},
            )
        return redirect("search-plant-name")
    context = {"data": plant, "back": "plant-profile-page", "pk": plant.pk}
    return render(request, "core/delete-object.html", context)


def plant_profile_images(request, pk):
    plant: models.PlantProfile = utils.single_plant(pk, request)
    if not plant:
        return render(request, "core/404.html", status=404)

    images = plant.images.all()

    context = {
        "plant": plant,
        "images": images,
        "title": _("Image Gallery for %(latin_name)s")
        % {"latin_name": plant.latin_name},
    }
    return render(request, "project/plant_profile/plant-profile-images.html", context)


def plant_catalogue_intro(request):
    context = {
        "title": _("Plant Catalogue Introduction"),
        "url_name": "plant-catalogue-intro",
    }
    return render(request, "project/plant_catalogue_intro.html", context)


def butterfly_supporting_plants(request):
    # This view is used to display a list of butterflies with the plants that support them
    butterflies = models.ButterflySpecies.objects.all().order_by("latin_name")
    context = {
        "title": _("Butterfly Supporting Plants"),
        "url_name": "butterfly-supporting-plants",
        "butterflies": butterflies,
    }
    return render(request, "project/butterfly_supporting_plants.html", context)


def bee_supporting_plants(request):
    # This view is used to display a list of bees with the plants that support them
    bees = models.BeeSpecies.objects.all().order_by("latin_name")
    context = {
        "title": _("Bee Supporting Plants"),
        "url_name": "bee-supporting-plants",
        "bees": bees,
    }
    return render(request, "project/bee_supporting_plants.html", context)


def blooming_calendar(request):
    # This view is used to display a blooming calendar
    plants = models.PlantProfile.objects.all().order_by(
        "bloom_start", "bloom_colour", "latin_name"
    )
    blooming_months = dict(list(utils.MONTHS.items())[4:12])

    context = {
        "object_list": plants,
        "title": _("Blooming Calendar"),
        "url_name": "blooming-calendar",
        "months": blooming_months,
    }
    return render(request, "project/blooming-calendar.html", context)


def plants_needing_seeds_csv(request):
    # export a csv file of all plants which seeds are needed.
    response = HttpResponse(
        content_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="plants_seeds_needed.csv"'
        },
    )
    writer = csv.writer(response)
    writer.writerow(["Latin Name", "English Name", "French Name", "Profile URL"])
    plants = models.PlantProfile.objects.filter(is_needed=True).order_by("latin_name")
    for plant in plants:
        url_profile = request.build_absolute_uri(plant.get_absolute_url())
        writer.writerow(
            [plant.latin_name, plant.english_name, plant.french_name, url_profile]
        )
    return response


def search_plant_images(request):
    # Similar to search_plant_name but for images. Using the plant name from the htmx request to filter images.
    if not request.GET:
        data = models.PlantImage.objects.none()
    elif request.user.is_authenticated:
        data = models.PlantImage.objects.all().order_by("plant_profile__latin_name")
    else:
        data = models.PlantImage.objects.filter(plant_profile__is_active=True).order_by(
            "plant_profile__latin_name"
        )
    object_list = filters.PlantImageFilter(request.GET, queryset=data)
    context = {"object_list": object_list.qs}
    template = (
        "project/admin/admin-image-page-results.html"
        if request.htmx
        else "project/admin/admin-images-page.html"
    )
    return render(request, template, context)

    return render(request, "project/admin/admin-images-page.html", context)


def search_plant_name(request):
    filter_params = request.GET.copy()
    if not filter_params and request.library_settings.is_shop_open and not request.htmx:
        filter_params["seed_availability"] = "available-seed"

    if not filter_params:
        data = models.PlantProfile.objects.none()
    elif request.user.is_authenticated:
        data = models.PlantProfile.all_objects.all().order_by("latin_name")
    else:
        data = models.PlantProfile.objects.all().order_by("latin_name")

    object_list = filters.PlantProfileFilter(filter_params, queryset=data)

    paginator = Paginator(object_list.qs, 24)  # Show 24 plants per page
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    # Preserve active filter query parameters in pagination links.
    query_params = filter_params.copy()
    query_params.pop("page", None)
    query_string = query_params.urlencode()

    ecozones = models.Ecozone.objects.all().order_by("ecozone")
    growth_habits = models.GrowthHabit.objects.all().order_by("growth_habit")
    bloom_colours = models.BloomColour.objects.all().order_by("bloom_colour")

    # get a list of favourite plants for the logged in user that are contained in the object_list
    if request.user.is_authenticated:
        favourite_plants = models.PlantCollection.objects.filter(
            owner=request.user, plants__in=page_obj.object_list
        ).values_list("plants__id", flat=True)
    else:
        favourite_plants = None

    # Create lists of different filter categories
    sun_filters = [
        "#full_sun",
        "#part_shade",
        "#full_shade",
    ]
    moisture_filters = [
        "#moisture_dry",
        "#moisture_medium",
        "#moisture_wet",
    ]
    growth_habit_filters = [f"#growth_habit_{habit.id}" for habit in growth_habits]
    growth_habit_filters.append("#growth_habit_reset")
    physical_attributes_filters = [
        "#max_height",
        "#max_width",
    ]
    lifecycle_filters = [
        "#annual",
        "#biennial",
        "#perennial",
        "#spring_ephemeral",
        "#self_seeding",
    ]
    bloom_period_filters = [
        "#bloom_start",
        "#bloom_end",
    ]
    bloom_colour_filters = [f"#bloom_colour_{color.id}" for color in bloom_colours]

    soil_tolerance_filters = [
        "#limestone_tolerant",
        "#sand_tolerant",
        "#acidic_soil_tolerant",
    ]

    harvesting_start_filters = [f"#harvesting_start_{month}" for month in range(4, 13)]
    seed_sharing_filters = [
        "#seed_availability",
        "#accepting_seed",
    ]
    garden_suitability_filters = [
        "#rock_garden",
        "#rain_garden",
        "#shoreline_rehab",
        "#container_suitable",
        "#school_garden",
        "#woodland_garden",
        "#wetland_garden",
        "#boulevard_garden_tolerant",
        "#row_garden",
    ]
    functional_use_filters = [
        "#ground_cover",
        "#hedge",
        "#windbreak_edge",
    ]
    gardening_experience_filters = [
        "#beginner_friendly",
        "#does_not_spread",
        "#transplantation_tolerant",
        "#germinate_easy",
        "#starter_pack_shade",
        "#starter_pack_sun_dry",
        "#starter_pack_sun_wet",
    ]
    wildlife_interaction_filters = [
        "#hummingbird_friendly",
        "#pollinator_garden",
        "#bird_friendly",
        "#deer_tolerant",
        "#rabbit_tolerant",
    ]
    environmental_stress_tolerance_filters = [
        "#drought_tolerant",
        "#salt_tolerant",
        "#foot_traffic_tolerant",
        "#juglone_tolerant",
    ]
    ecosystem_services_filters = [
        "#bee_host",
        "#butterfly_host",
        "#nitrogen_fixer",
        "#keystones_species",
    ]
    conservation_status_filters = [
        "#endangered",
        "#grasp_candidate",
        "#native_to_ottawa_region",
    ]
    safety_and_compatibility_filters = [
        "#septic_tank_safe",
        "#cause_skin_rashes",
        "#produces_burs",
        "#exclude_toxic",
    ]
    region_filters = [
        "#is_native_to_AB",
        "#is_native_to_BC",
        "#is_native_to_MB",
        "#is_native_to_NB",
        "#is_native_to_NL",
        "#is_native_to_NS",
        "#is_native_to_NT",
        "#is_native_to_NU",
        "#is_native_to_ON",
        "#is_native_to_PE",
        "#is_native_to_QC",
        "#is_native_to_SK",
        "#is_native_to_YT",
        "#native_to_ottawa_region",
    ]
    ecozones_filters = [f"#ecozone_{ecozone.id}" for ecozone in ecozones]
    admin_controls_filters = [
        "#is_draft",
        "#is_not_active",
        "#is_accepted",
        "#has_notice",
    ]

    # Merge all filter lists and join with commas
    hx_include = ",".join(
        ["#any_plant_name"]
        + ["#is_active"]
        + sun_filters
        + moisture_filters
        + growth_habit_filters
        + physical_attributes_filters
        + lifecycle_filters
        + bloom_period_filters
        + bloom_colour_filters
        + soil_tolerance_filters
        + harvesting_start_filters
        + ["#stratification_duration"]
        + seed_sharing_filters
        + garden_suitability_filters
        + functional_use_filters
        + gardening_experience_filters
        + wildlife_interaction_filters
        + environmental_stress_tolerance_filters
        + ecosystem_services_filters
        + conservation_status_filters
        + safety_and_compatibility_filters
        + region_filters
        + ecozones_filters
        + admin_controls_filters
    )
    item_count = object_list.qs.count()
    stratification_durations = models.StratificationDuration.objects.all().order_by(
        "stratification_duration"
    )
    context = {
        "growth_habits": growth_habits,
        "ecozones": ecozones,
        "bloom_colours": bloom_colours,
        "stratification_durations": stratification_durations,
        "months": utils.MONTHS.values(),
        "months_numbered": utils.MONTHS.items(),
        "harvesting_period": {
            k: utils.MONTHS[k] for k in range(5, 12)
        },  # from April (index 3) to December (index 11)
        "page_obj": page_obj,
        "favourite_plants": favourite_plants,
        "url_name": "index",
        "title": _("Plant Profile Filter"),
        "item_count": item_count,
        "hx_include": hx_include,
        "query_string": query_string,
        "seed_availability": bool(filter_params.get("seed_availability")),
        "search_active": bool(filter_params),
    }
    template = (
        "project/plant-search-results.html"
        if request.htmx
        else "project/plant-catalog.html"
    )
    return render(request, template, context)


@group_required("Plant Profile Manager")
def search_vascan_taxon_id(request):
    # uses vascan.vascan_query and vascan.extract_taxon_id from an htmx request
    # also get inaturalist taxon id
    if request.method == "GET" and "latin_name" in request.GET:
        latin_name = request.GET["latin_name"]
        vascan_result = vascan.vascan_query(latin_name)
        taxon_id = vascan.extract_taxon_id(vascan_result)
        english_name = vascan.extract_english_name(vascan_result)
        french_name = vascan.extract_french_name(vascan_result)
        inaturalist_taxon = utils.get_inaturalist_taxon_id(latin_name)

        return HttpResponse(
            f"""
            <input id="id_taxon" value="{taxon_id}" hx-swap-oob="true">
            <input id="id_english_name" value="{english_name}" hx-swap-oob="true">
            <input id="id_french_name" value="{french_name}" hx-swap-oob="true">
            <input id="id_inaturalist_taxon" value="{inaturalist_taxon}" hx-swap-oob="true">
        """
        )

    return JsonResponse({"error": "Invalid request"}, status=400)


def export_plant_search_results(request):
    """
    Exports plant search results to a CSV file based on the provided request parameters.
    This view function handles the export of filtered plant profiles to a CSV format.
    It uses the request's GET parameters to filter the plant profiles and returns
    a HttpResponse with the CSV content.
    If no GET parameters are provided, an empty queryset is used.
    If the user is authenticated, all plant profiles (including inactive ones) are included.
    Otherwise, only active plant profiles are included.
    Parameters:
        request (HttpRequest): The HTTP request object containing GET parameters for filtering.
    Returns:
        HttpResponse: A response object with CSV content and appropriate headers
                      for the client to download as 'plant_search_results.csv'.
    CSV Fields Include:
        - Latin Name
        - English Name
        - French Name
        - Is Active (if user is authenticated)
        - Max Height(feet)
        - Max Width(feet)
        - Bloom Start
        - Bloom End
        - Bloom Colour
        - Full Sun
        - Part Shade
        - Full Shade
        - Moisture Dry
        - Moisture Medium
        - Moisture Wet
        - Lifespan
        - Plant Type
        - Soil acidic
        - Soil limestone
        - Soil sand
        - Harvesting Start
        - Seed Event Table
    """

    if not request.GET:
        data = models.PlantProfile.objects.none()
    elif request.user.is_authenticated:
        data = models.PlantProfile.all_objects.all().order_by("latin_name")
    else:
        data = models.PlantProfile.objects.all().order_by("latin_name")

    plant_profiles = filters.PlantProfileFilter(request.GET, queryset=data)
    # Create the CSV response
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="plant_search_results.csv"'
    writer = csv.writer(response)
    # Write the header row
    row_header = [
        "Latin Name",
        "English Name",
        "French Name",
        "Max Height(feet)",
        "Max Width(feet)",
        "Bloom Start",
        "Bloom End",
        "Bloom Colour",
        "Full Sun",
        "Part Shade",
        "Full Shade",
        "Moisture Dry",
        "Moisture Medium",
        "Moisture Wet",
        "Lifespan",
        "Plant Type",
        "Harvesting Start",
        "Seed Event Table",
        "Toxicity",
        "Harvesting Indicator",
        "Harvesting Mean",
        "Seed Viability Test",
        "Seed Storage",
        "Packaging Measure",
        "Stratification requirement",
        "Sowing Depth (inches)",
        "Plant Profile URL",
    ]
    if request.user.is_authenticated:
        row_header.insert(3, "Is Active")
    writer.writerow(row_header)
    # Write the data rows
    for plant in plant_profiles.qs:
        plant: (
            models.PlantProfile
        )  # Type hint for better IDE support and code readability
        row = [
            plant.latin_name,
            plant.english_name,
            plant.french_name,
            plant.max_height,
            plant.max_width,
            plant.bloom_start,
            plant.bloom_end,
            plant.bloom_colour,
            "Yes" if plant.full_sun else "No",
            "Yes" if plant.part_shade else "No",
            "Yes" if plant.full_shade else "No",
            "Yes" if plant.moisture_dry else "No",
            "Yes" if plant.moisture_medium else "No",
            "Yes" if plant.moisture_wet else "No",
            plant.lifespan,
            plant.growth_habit,
            plant.harvesting_start,
            plant.seed_event_table,
            plant.toxicity_indicator,
            plant.harvesting_indicator,
            plant.harvesting_mean,
            plant.seed_viability_test,
            plant.seed_storage,
            plant.packaging_measure,
            f"{plant.stratification_duration},{plant.stratification_detail}",
            plant.sowing_depth,
            request.build_absolute_uri(redirect("plant-profile-page", pk=plant.pk).url),
        ]
        if request.user.is_authenticated:
            row.insert(3, "Yes" if plant.is_active else "No")
        writer.writerow(row)
    return response


@group_required("Library Manager")
def update_availability(request):
    plants = models.PlantProfile.all_objects.all().order_by(
        "seed_event_table", "latin_name"
    )
    context = {"object_list": plants}
    return render(request, "project/update/update-availability.html", context)


@group_required("Library Manager")
def admin_library_settings(request):
    settings, created = models.LibrarySetting.objects.get_or_create(id=1)
    context = {
        "title": _("Library Settings"),
        "url_name": "admin-library-settings",
    }
    if request.method == "POST":
        form = forms.AdminLibrarySettingForm(request.POST, instance=settings)
        if form.is_valid():
            form.save()
            messages.success(request, _("Library settings updated successfully."))
            return redirect("admin-library-settings")
        else:
            messages.error(request, _("Please correct the errors below."))
            context["form"] = form
    else:
        context["form"] = forms.AdminLibrarySettingForm(instance=settings)

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_harvesting_indicator_page(request):
    data = models.HarvestingIndicator.objects.annotate(
        plant_count=Count("plantprofile")
    ).order_by("harvesting_indicator")
    context = {
        "data": data,
        "url_name": "admin-harvesting-indicator-page",
        "title": _("Harvesting Indicators"),
    }
    return render(
        request, "project/admin/admin-harvesting-indicator-page.html", context
    )


@group_required("Library Manager")
def admin_harvesting_mean_page(request):
    data = models.HarvestingMean.objects.annotate(
        plant_count=Count("plantprofile")
    ).order_by("harvesting_mean")
    context = {
        "object_list": data,
        "url_name": "admin-harvesting-mean-page",
        "title": _("Harvesting Means"),
    }
    return render(request, "project/admin/admin-harvesting-mean-page.html", context)


@group_required("Library Manager")
def admin_colour_page(request):
    data = models.BloomColour.objects.annotate(
        plant_count=Count("plantprofile")
    ).order_by("bloom_colour")
    context = {
        "data": data,
        "url_name": "colour-page",
        "title": _("Colours"),
    }
    return render(request, "project/admin/admin-colour-page.html", context)


@group_required("Library Manager")
def admin_colour_add(request):
    context = {
        "title": _("Register New Colour"),
        "url_name": "admin-colour-page",
    }
    if request.method == "POST":
        form = forms.AdminColourForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.BloomColour = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Colour %(colour)s exists already.")
                    % {"colour": obj.bloom_colour},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Colour not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminColourForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_colour_update(request, pk):
    colour = models.BloomColour.objects.get(id=pk)
    form = forms.AdminColourForm(instance=colour)

    if request.method == "POST":
        form = forms.AdminColourForm(request.POST, instance=colour)
        if form.is_valid():
            form.save()
            return redirect("admin-colour-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Colour Update"),
            "url_name": "admin-colour-page",
        },
    )


@group_required("Library Manager")
def admin_colour_delete(request, pk):
    obj: models.BloomColour = models.BloomColour.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.obj)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-colour-page")
    context = {"object": obj, "back": "admin-colour-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_harvesting_indicator_add(request):
    context = {
        "title": _("Register New Harvesting Indicator"),
        "url_name": "admin-harvesting-indicator-page",
    }
    if request.method == "POST":
        form = forms.AdminHarvestingIndicatorForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.HarvestingIndicator = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Harvesting Indicator %(indicator)s exists already.")
                    % {"indicator": obj.harvesting_indicator},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Harvesting Indicator not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminHarvestingIndicatorForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_harvesting_mean_add(request):
    context = {
        "title": _("Register New Harvesting Mean Statement"),
        "url_name": "admin-harvesting-mean-page",
    }
    if request.method == "POST":
        form = forms.AdminHarvestingMeanForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.HarvestingMean = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Harvesting Mean %(harvesting_mean)s exists already.")
                    % {"harvesting_mean": obj.harvesting_mean},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Harvesting Mean not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminHarvestingMeanForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_harvesting_indicator_update(request, pk):
    obj = models.HarvestingIndicator.objects.get(id=pk)
    form = forms.AdminHarvestingIndicatorForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminHarvestingIndicatorForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-harvesting-indicator-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Harvesting Indicator Update"),
            "url_name": "admin-harvesting-indicator-page",
        },
    )


@group_required("Library Manager")
def admin_harvesting_mean_update(request, pk):
    obj = models.HarvestingMean.objects.get(id=pk)
    form = forms.AdminHarvestingMeanForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminHarvestingMeanForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-harvesting-mean-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Harvesting Mean Update"),
            "url_name": "admin-harvesting-mean-page",
        },
    )


@group_required("Library Manager")
def admin_harvesting_indicator_delete(request, pk):
    obj: models.HarvestingIndicator = models.HarvestingIndicator.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.harvesting_indicator)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-harvesting-indicator-page")
    context = {"object": obj, "back": "admin-harvesting-indicator-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_harvesting_mean_delete(request, pk):
    obj: models.HarvestingMean = models.HarvestingMean.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.harvesting_mean)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-harvesting-mean-page")
    context = {"object": obj, "back": "admin-harvesting-mean-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_seed_head_page(request):
    data = models.SeedHead.objects.annotate(plant_count=Count("plantprofile")).order_by(
        "seed_head"
    )
    context = {
        "object_list": data,
        "url_name": "admin-seed-head-page",
        "title": _("Seed Heads"),
    }
    return render(request, "project/admin/admin-seed-head-page.html", context)


@group_required("Library Manager")
def admin_seed_head_add(request):
    context = {
        "title": _("Register New Seed Head"),
        "url_name": "admin-seed-head-page",
    }
    if request.method == "POST":
        form = forms.AdminSeedHeadForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.SeedHead = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Seed Head {seed_head} exists already.")
                    % {"seed_head": obj.seed_head},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Seed Head not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminSeedHeadForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_seed_head_update(request, pk):
    obj = models.SeedHead.objects.get(id=pk)
    form = forms.AdminSeedHeadForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminSeedHeadForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-seed-head-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Seed Head Update"),
            "url_name": "admin-seed-head-page",
        },
    )


@group_required("Library Manager")
def admin_seed_head_delete(request, pk):
    obj: models.SeedHead = models.SeedHead.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.seed_head)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-seed-head-page")
    context = {"object": obj, "back": "admin-seed-head-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_seed_storage_page(request):
    data = models.SeedStorage.objects.annotate(
        plant_count=Count("plantprofile")
    ).order_by("seed_storage")
    context = {
        "object_list": data,
        "url_name": "admin-seed-storage-page",
        "title": _("Seed Storage"),
    }
    return render(request, "project/admin/admin-seed-storage-page.html", context)


@group_required("Library Manager")
def admin_seed_storage_add(request):
    context = {
        "title": _("Register New Seed Storage"),
        "url_name": "admin-seed-storage-page",
    }
    if request.method == "POST":
        form = forms.AdminSeedStorageForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.SeedStorage = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Seed Storage %(seed_storage)s exists already.")
                    % {"seed_storage": obj.seed_storage},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Seed Storage not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminSeedStorageForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_seed_storage_update(request, pk):
    obj = models.SeedStorage.objects.get(id=pk)
    form = forms.AdminSeedStorageForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminSeedStorageForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-seed-storage-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Seed Storage Update"),
            "url_name": "admin-seed-storage-page",
        },
    )


@group_required("Library Manager")
def admin_seed_storage_delete(request, pk):
    obj: models.SeedStorage = models.SeedStorage.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.seed_storage)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-seed-storage-page")
    context = {"object": obj, "back": "admin-seed-storage-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_seed_viability_test_page(request):
    data = models.SeedViabilityTest.objects.annotate(
        plant_count=Count("plantprofile")
    ).order_by("seed_viability_test")
    context = {
        "object_list": data,
        "url_name": "admin-seed-viability-test-page",
        "title": _("Seed Viability Tests"),
    }
    return render(request, "project/admin/admin-seed-viability-test-page.html", context)


@group_required("Library Manager")
def admin_seed_viability_test_add(request):
    context = {
        "title": _("Register New Seed Viability Test"),
        "url_name": "admin-seed-viability-test-page",
    }
    if request.method == "POST":
        form = forms.AdminSeedViabilityTestForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.SeedViabilityTest = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Seed Viability Test %(seed_viability_test)s exists already.")
                    % {"seed_viability_test": obj.seed_viability_test},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Seed Viability Test not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminSeedViabilityTestForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_seed_viability_test_update(request, pk):
    obj = models.SeedViabilityTest.objects.get(id=pk)
    form = forms.AdminSeedViabilityTestForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminSeedViabilityTestForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-seed-viability-test-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Seed Viability Test Update"),
            "url_name": "admin-seed-viability-test-page",
        },
    )


@group_required("Library Manager")
def admin_seed_viability_test_delete(request, pk):
    obj: models.SeedViabilityTest = models.SeedViabilityTest.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.seed_viability_test)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-seed-viability-test-page")
    context = {"object": obj, "back": "admin-seed-viability-test-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_one_cultivar_page(request):
    data = models.OneCultivar.objects.annotate(
        plant_count=Count("plantprofile")
    ).order_by("one_cultivar")
    context = {
        "object_list": data,
        "url_name": "admin-one-cultivar-page",
        "title": _("Cultivars"),
    }
    return render(request, "project/admin/admin-one-cultivar-page.html", context)


@group_required("Library Manager")
def admin_one_cultivar_add(request):
    context = {
        "title": _("Register New Cultivar"),
        "url_name": "admin-one-cultivar-page",
    }
    if request.method == "POST":
        form = forms.AdminOneCultivarForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.OneCultivar = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Cultivar %(cultivar)s exists already.")
                    % {"cultivar": obj.one_cultivar},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Cultivar not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminOneCultivarForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_one_cultivar_update(request, pk):
    obj = models.OneCultivar.objects.get(id=pk)
    form = forms.AdminOneCultivarForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminOneCultivarForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-one-cultivar-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Cultivar Update"),
            "url_name": "admin-one-cultivar-page",
        },
    )


@group_required("Library Manager")
def admin_stratification_duration_page(request):
    data = models.StratificationDuration.objects.annotate(
        plant_count=Count("plantprofile")
    ).order_by("stratification_duration")
    context = {
        "object_list": data,
        "url_name": "admin-stratification-duration-page",
        "title": _("Stratification Durations"),
    }
    return render(
        request, "project/admin/admin-stratification-duration-page.html", context
    )


@group_required("Library Manager")
def admin_stratification_duration_add(request):
    context = {
        "title": _("Register New Stratification Duration"),
        "url_name": "admin-stratification-duration-page",
    }
    if request.method == "POST":
        form = forms.AdminStratificationDurationForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.StratificationDuration = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Stratification Duration %(duration)s exists already.")
                    % {"duration": obj.stratification_duration},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Stratification Detail not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminStratificationDurationForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_stratification_duration_update(request, pk):
    obj = models.StratificationDuration.objects.get(id=pk)
    form = forms.AdminStratificationDurationForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminStratificationDurationForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-stratification-duration-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Stratification Duration Update"),
            "url_name": "admin-stratification-duration-page",
        },
    )


@group_required("Library Manager")
def admin_stratification_duration_delete(request, pk):
    obj: models.StratificationDuration = models.StratificationDuration.objects.get(
        id=pk
    )
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.stratification_detail)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-stratification-duration-page")
    context = {"object": obj, "back": "admin-stratification-duration-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_one_cultivar_delete(request, pk):
    obj: models.OneCultivar = models.OneCultivar.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.one_cultivar)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-one-cultivar-page")
    context = {"object": obj, "back": "admin-one-cultivar-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_sowing_depth_page(request):
    data = models.SowingDepth.objects.annotate(
        plant_count=Count("plantprofile")
    ).order_by("sowing_depth")
    context = {
        "object_list": data,
        "url_name": "admin-sowing-depth-page",
        "title": _("Sowing Depths"),
    }
    return render(request, "project/admin/admin-sowing-depth-page.html", context)


@group_required("Library Manager")
def admin_sowing_depth_add(request):
    context = {
        "title": _("Register New Sowing Depth"),
        "url_name": "admin-sowing-depth-page",
    }
    if request.method == "POST":
        form = forms.AdminSowingDepthForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.SowingDepth = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Sowing Depth {sowing_depth} exists already.")
                    % {"sowing_depth": obj.sowing_depth},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Sowing Depth not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminSowingDepthForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_sowing_depth_update(request, pk):
    obj = models.SowingDepth.objects.get(id=pk)
    form = forms.AdminSowingDepthForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminSowingDepthForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-sowing-depth-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Sowing Depth Update"),
            "url_name": "admin-sowing-depth-page",
        },
    )


@group_required("Library Manager")
def admin_sowing_depth_delete(request, pk):
    obj: models.SowingDepth = models.SowingDepth.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.sowing_depth)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-sowing-depth-page")
    context = {"object": obj, "back": "admin-sowing-depth-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_packaging_measure_page(request):
    data = models.PackagingMeasure.objects.annotate(
        count=Count("plantprofile")
    ).order_by("packaging_measure")
    context = {
        "object_list": data,
        "url_name": "admin-packaging-measure-page",
        "title": _("Packaging Measures"),
    }
    return render(request, "project/admin/admin-packaging-measure-page.html", context)


@group_required("Library Manager")
def admin_packaging_measure_add(request):
    context = {
        "title": _("Register New Packaging Measure"),
        "url_name": "admin-packaging-measure-page",
    }
    if request.method == "POST":
        form = forms.AdminPackagingMeasureForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.PackagingMeasure = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Packaging Measure {packaging_measure} exists already.")
                    % {"packaging_measure": obj.packaging_measure},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Packaging Measure not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminPackagingMeasureForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_packaging_measure_update(request, pk):
    obj = models.PackagingMeasure.objects.get(id=pk)
    form = forms.AdminPackagingMeasureForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminPackagingMeasureForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-packaging-measure-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Packaging Measure Update"),
            "url_name": "admin-packaging-measure-page",
        },
    )


@group_required("Library Manager")
def admin_packaging_measure_delete(request, pk):
    obj: models.PackagingMeasure = models.PackagingMeasure.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.packaging_measure)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-packaging-measure-page")
    context = {"object": obj, "back": "admin-packaging-measure-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_seed_preparation_page(request):
    data = models.SeedPreparation.objects.all().order_by("seed_preparation")
    context = {
        "object_list": data,
        "url_name": "admin-seed-preparation-page",
        "title": _("Seed Preparations"),
    }
    return render(request, "project/admin/admin-seed-preparation-page.html", context)


@group_required("Library Manager")
def admin_seed_preparation_add(request):
    context = {
        "title": _("Register New Seed Preparation"),
        "url_name": "admin-seed-preparation-page",
    }
    if request.method == "POST":
        form = forms.AdminSeedPreparationForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.SeedPreparation = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Seed Preparation {seed_preparation} exists already.")
                    % {"seed_preparation": obj.seed_preparation},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Seed Preparation not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminSeedPreparationForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_seed_preparation_update(request, pk):
    obj = models.SeedPreparation.objects.get(id=pk)
    form = forms.AdminSeedPreparationForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminSeedPreparationForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-seed-preparation-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Seed Preparation Update"),
            "url_name": "admin-seed-preparation-page",
        },
    )


@group_required("Library Manager")
def admin_seed_preparation_delete(request, pk):
    obj: models.SeedPreparation = models.SeedPreparation.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.seed_preparation)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-seed-preparation-page")
    context = {"object": obj, "back": "admin-seed-preparation-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_seed_event_table_page(request):
    data = models.SeedEventTable.objects.annotate(count=Count("plantprofile")).order_by(
        "seed_event_table"
    )
    context = {
        "object_list": data,
        "url_name": "admin-seed-event-table-page",
        "title": _("Seed Event Tables"),
    }
    return render(request, "project/admin/admin-seed-event-table-page.html", context)


@group_required("Library Manager")
def admin_seed_event_table_add(request):
    context = {
        "title": _("Register New Seed Event Table"),
        "url_name": "admin-seed-event-table-page",
    }
    if request.method == "POST":
        form = forms.AdminSeedEventTableForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.SeedEventTable = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Seed Event Table {seed_event_table} exists already.")
                    % {"seed_event_table": obj.seed_event_table},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Seed Event Table not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminSeedEventTableForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_seed_event_table_update(request, pk):
    obj = models.SeedEventTable.objects.get(id=pk)
    form = forms.AdminSeedEventTableForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminSeedEventTableForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-seed-event-table-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Seed Event Table Update"),
            "url_name": "admin-seed-event-table-page",
        },
    )


@group_required("Library Manager")
def admin_seed_event_table_delete(request, pk):
    obj: models.SeedEventTable = models.SeedEventTable.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.seed_event_table)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-seed-event-table-page")
    context = {"object": obj, "back": "admin-seed-event-table-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_toxicity_indicator_page(request):
    data = models.ToxicityIndicator.objects.annotate(
        plant_count=Count("plantprofile")
    ).order_by("toxicity_indicator")
    context = {
        "object_list": data,
        "url_name": "admin-toxicity-indicator-page",
        "title": _("Toxicity Indicators"),
    }
    return render(request, "project/admin/admin-toxicity-indicator-page.html", context)


@group_required("Library Manager")
def admin_toxicity_indicator_add(request):
    context = {
        "title": _("Register New Toxicity Indicator"),
        "url_name": "admin-toxicity-indicator-page",
    }
    if request.method == "POST":
        form = forms.AdminToxicityIndicatorForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.ToxicityIndicator = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Toxicity Indicator %(toxicity_indicator)s exists already.")
                    % {"toxicity_indicator": obj.toxicity_indicator},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Toxicity Indicator not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminToxicityIndicatorForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_toxicity_indicator_update(request, pk):
    obj = models.ToxicityIndicator.objects.get(id=pk)
    form = forms.AdminToxicityIndicatorForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminToxicityIndicatorForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-toxicity-indicator-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Toxicity Indicator Update"),
            "url_name": "admin-toxicity-indicator-page",
        },
    )


@group_required("Library Manager")
def admin_toxicity_indicator_delete(request, pk):
    obj: models.ToxicityIndicator = models.ToxicityIndicator.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.toxicity_indicator)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-toxicity-indicator-page")
    context = {"object": obj, "back": "admin-toxicity-indicator-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_conservation_status_page(request):
    data = models.ConservationStatus.objects.annotate(
        plant_count=Count("plantprofile")
    ).order_by("conservation_status")
    context = {
        "object_list": data,
        "url_name": "admin-conservation-status-page",
        "title": _("Conservation Statuses"),
    }
    return render(request, "project/admin/admin-conservation-status-page.html", context)


@group_required("Library Manager")
def admin_conservation_status_add(request):
    context = {
        "title": _("Register New Conservation Status"),
        "url_name": "admin-conservation-status-page",
    }
    if request.method == "POST":
        form = forms.AdminConservationStatusForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.ConservationStatus = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Conservation Status %(conservation_status)s exists already.")
                    % {"conservation_status": obj.conservation_status},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Conservation Status not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminConservationStatusForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_conservation_status_update(request, pk):
    obj = models.ConservationStatus.objects.get(id=pk)
    form = forms.AdminConservationStatusForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminConservationStatusForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-conservation-status-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Conservation Status Update"),
            "url_name": "admin-conservation-status-page",
        },
    )


@group_required("Library Manager")
def admin_conservation_status_delete(request, pk):
    obj: models.ConservationStatus = models.ConservationStatus.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.conservation_status)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-conservation-status-page")
    context = {"object": obj, "back": "admin-conservation-status-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_butterfly_species_page(request):
    data = models.ButterflySpecies.objects.annotate(
        plant_count=Count("plants")
    ).order_by("latin_name")
    context = {
        "object_list": data,
        "url_name": "admin-butterfly-species-page",
        "title": _("Butterfly Species"),
    }
    return render(request, "project/admin/admin-butterfly-species-page.html", context)


@group_required("Library Manager")
def admin_butterfly_species_add(request):
    context = {
        "title": _("Register New Butterfly Species"),
        "url_name": "admin-butterfly-species-page",
    }
    if request.method == "POST":
        form = forms.AdminButterflySpeciesForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.ButterflySpecies = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Butterfly Species %(butterfly_species)s exists already.")
                    % {"butterfly_species": obj},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Butterfly Species not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminButterflySpeciesForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_butterfly_species_update(request, pk):
    obj = models.ButterflySpecies.objects.get(id=pk)
    form = forms.AdminButterflySpeciesForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminButterflySpeciesForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-butterfly-species-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Butterfly Species Update"),
            "url_name": "admin-butterfly-species-page",
        },
    )


@group_required("Library Manager")
def admin_butterfly_species_delete(request, pk):
    obj: models.ButterflySpecies = models.ButterflySpecies.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.butterfly_species)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-butterfly-species-page")
    context = {"object": obj, "back": "admin-butterfly-species-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_butterfly_species_fetch_inaturalist_taxon_id(request, latin_name: str):
    # Using an htmx call, get the iNaturalist taxon ID for the given Latin name.
    taxon_id = utils.get_inaturalist_taxon_id(latin_name)
    if taxon_id:
        models.ButterflySpecies.objects.filter(latin_name=latin_name).update(
            inaturalist_taxon_id=taxon_id
        )
        href = f"https://www.inaturalist.org/taxa/{taxon_id}"
        anchor = f'<a href="{href}" target="_blank">{taxon_id}</a>'
        return HttpResponse(anchor)
    return HttpResponse("")


@group_required("Library Manager")
def admin_bee_species_fetch_inaturalist_taxon_id(request, latin_name: str):
    # Using an htmx call, get the iNaturalist taxon ID for the given Latin name.
    taxon_id = utils.get_inaturalist_taxon_id(latin_name)
    if taxon_id:
        models.BeeSpecies.objects.filter(latin_name=latin_name).update(
            inaturalist_taxon_id=taxon_id
        )
        href = f"https://www.inaturalist.org/taxa/{taxon_id}"
        anchor = f'<a href="{href}" target="_blank">{taxon_id}</a>'
        return HttpResponse(anchor)
    return HttpResponse("")


@group_required("Library Manager")
def admin_bee_species_page(request):
    data = models.BeeSpecies.objects.annotate(plant_count=Count("plants")).order_by(
        "latin_name"
    )
    context = {
        "object_list": data,
        "url_name": "admin-bee-species-page",
        "title": _("Bee Species"),
    }
    return render(request, "project/admin/admin-bee-species-page.html", context)


@group_required("Library Manager")
def admin_accept_all_seeds(request):
    unaccepted_seed_count = models.PlantProfile.objects.filter(
        accepting_seed=False
    ).count()
    context = {
        "title": _("Accept Seed from All Plants"),
        "unaccepted_seed_count": unaccepted_seed_count,
        "back": "site-admin",
    }
    if request.method == "POST":
        # Set all plants to accepting seed and display how many were updated
        updated_count = models.PlantProfile.objects.filter(accepting_seed=False).update(
            accepting_seed=True
        )
        messages.success(
            request,
            _(
                "All plants set to accepting seed. %(updated_count)s plants were updated."
            )
            % {"updated_count": updated_count},
        )
        return redirect("site-admin")
    return render(
        request,
        "project/admin/admin-accept-all-seeds.html",
        context,
    )


@group_required("Library Manager")
def admin_refuse_all_seeds(request):
    accepting_seed_count = models.PlantProfile.objects.filter(
        accepting_seed=True
    ).count()
    context = {
        "title": _("Refuse Seed from All Plants"),
        "accepting_seed_count": accepting_seed_count,
        "back": "site-admin",
    }
    if request.method == "POST":
        # Set all plants to not accepting seed and display how many were updated
        updated_count = models.PlantProfile.objects.filter(accepting_seed=True).update(
            accepting_seed=False
        )
        messages.success(
            request,
            _(
                "All plants set to not accepting seed. %(updated_count)s plants were updated."
            )
            % {"updated_count": updated_count},
        )
        return redirect("site-admin")
    return render(
        request,
        "project/admin/admin-refuse-all-seeds.html",
        context,
    )


@group_required("Library Manager")
def admin_bee_species_add(request):
    context = {
        "title": _("Register New Bee Species"),
        "url_name": "admin-bee-species-page",
    }
    if request.method == "POST":
        form = forms.AdminBeeSpeciesForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.BeeSpecies = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Bee Species %(bee_species)s exists already.")
                    % {"bee_species": obj},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Bee Species not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminBeeSpeciesForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_bee_species_update(request, pk):
    obj = models.BeeSpecies.objects.get(id=pk)
    form = forms.AdminBeeSpeciesForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminBeeSpeciesForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-bee-species-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Bee Species Update"),
            "url_name": "admin-bee-species-page",
        },
    )


@group_required("Library Manager")
def admin_bee_species_delete(request, pk):
    obj: models.BeeSpecies = models.BeeSpecies.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.bee_species)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-bee-species-page")
    context = {"object": obj, "back": "admin-bee-species-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_non_native_species_page(request):
    data = models.NonNativeSpecies.objects.annotate(
        plant_count=Count("native_alternatives")
    ).order_by("latin_name")
    context = {
        "object_list": data,
        "url_name": "admin-non-native-plant-page",
        "title": _("Non-Native Plants"),
    }
    return render(request, "project/admin/admin-non-native-species-page.html", context)


@group_required("Library Manager")
def admin_non_native_species_add(request):
    context = {
        "title": _("Register New Non-Native Plant"),
        "url_name": "admin-non-native-plant-page",
    }
    if request.method == "POST":
        form = forms.AdminNonNativeSpeciesForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.NonNativeSpecies = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Non-Native Plant %(non_native_plant)s exists already.")
                    % {"non_native_plant": obj},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Non-Native Species not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminNonNativeSpeciesForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_non_native_species_update(request, pk):
    obj = models.NonNativeSpecies.objects.get(id=pk)
    form = forms.AdminNonNativeSpeciesForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminNonNativeSpeciesForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-non-native-species-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Non-Native Species Update"),
            "url_name": "admin-non-native-species-page",
        },
    )


@group_required("Library Manager")
def admin_non_native_species_delete(request, pk):
    obj: models.NonNativeSpecies = models.NonNativeSpecies.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.latin_name)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-non-native-species-page")
    context = {"object": obj, "back": "admin-non-native-species-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_ecozone_page(request):
    data = models.Ecozone.objects.annotate(plant_count=Count("plants")).order_by(
        "ecozone"
    )
    context = {
        "object_list": data,
        "url_name": "admin-ecozone-page",
        "title": _("Ecozones"),
    }
    return render(request, "project/admin/admin-ecozones-page.html", context)


@group_required("Library Manager")
def admin_plant_missing_inaturalist_taxon(request):
    data = models.PlantProfile.objects.filter(inaturalist_taxon="").order_by(
        "latin_name"
    )
    context = {
        "object_list": data,
        "url_name": "admin-plant-missing-inaturalist-taxon-id",
        "title": _("Plants missing iNaturalist Taxon ID"),
    }
    return render(
        request, "project/admin/admin-plant-missing-inaturalist-taxon.html", context
    )


@group_required("Library Manager")
def admin_ecozone_add(request):
    context = {
        "title": _("Register New Ecozone"),
        "url_name": "admin-ecozone-page",
    }
    if request.method == "POST":
        form = forms.AdminEcozoneForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.Ecozone = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Ecozone %(ecozone)s exists already.") % {"ecozone": obj.ecozone},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Ecozone not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminEcozoneForm

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_ecozone_update(request, pk):
    obj = models.Ecozone.objects.get(id=pk)
    form = forms.AdminEcozoneForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminEcozoneForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-ecozone-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Ecozone Update"),
            "url_name": "admin-ecozone-page",
        },
    )


@group_required("Library Manager")
def admin_ecozone_delete(request, pk):
    obj: models.Ecozone = models.Ecozone.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.ecozone)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-ecozone-page")
    context = {"object": obj, "back": "admin-ecozone-page"}
    return render(request, "core/delete-object.html", context)


####
# User
####


def user_login(request):
    if request.method == "POST":
        username = request.POST["username"].lower()
        password = request.POST["password"]

        try:
            user = ProjectUser.objects.get(username=username)
        except ProjectUser.DoesNotExist:
            messages.error(request, _("Username does not exist"))

        user = authenticate(request, username=username, password=password)

        if user is not None:
            login(request, user)
            return redirect(request.GET["next"] if "next" in request.GET else "index")
        else:
            messages.error(request, _("Username OR password is incorrect"))

    return render(request, "project/login.html")


def user_logout(request):
    logout(request)
    return redirect("login")


@login_required
def user_plant_collection(request):
    obj = models.PlantCollection.objects.filter(owner=request.user)

    context = {"object_list": obj}
    return render(request, "project/plant-collection.html", context)


@login_required
def user_plant_update(request, pk):
    obj = models.PlantCollection.objects.get(id=pk)
    if obj.owner != request.user:
        messages.warning(request, _("You are not allowed to modify this user plant"))
    form = forms.PlantCollectionForm(instance=obj)

    if request.method == "POST":
        form = forms.PlantCollectionForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("user-plant-collection")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Colour Update"),
            "url_name": "user-plant-collection",
        },
    )


@login_required
def user_plant_toggle(request, pk):
    plant = utils.single_plant(pk, request)
    user = None
    if request.user.is_authenticated:
        user = request.user
        try:
            user_plant = models.PlantCollection.objects.get(owner=user, plants=plant)
            user_plant.delete()
            user_plant = None
            span_class = "plant-card-is-not-favourite"
        except models.PlantCollection.DoesNotExist:
            user_plant = models.PlantCollection(owner=user, plants=plant)
            user_plant.save()
            span_class = "plant-card-is-favourite"
        hx_get_url = reverse("user-plant-toggle", args=[plant.pk])
        hx_target = f"#favourite-{plant.pk}"
        html = """<span id="favourite-{plant_pk}"
            class="{span_class}"
            hx-get="{hx_get_url}"
            hx-swap="outerHTML"
            hx-trigger="click"
            hx-target="{hx_target}"></span>""".format(
            span_class=span_class,
            plant_pk=plant.pk,
            hx_get_url=hx_get_url,
            hx_target=hx_target,
        )

    # return the html snippet
    return HttpResponse(html)


@login_required
def user_plant_delete(request, pk):
    obj: models.PlantCollection = models.PlantCollection.objects.get(id=pk)
    if obj.owner != request.user:
        messages.warning(
            request,
            _("You are not allowed to delete this plant from the user collection"),
        )
        return render(request, "project/user-plant-collection.html")
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.habit)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("user-plant-collection")
    context = {"object": obj, "back": "user-plant-collection"}
    return render(request, "core/delete-object.html", context)


@group_required("Access Administrator")
def project_user_page(request):
    data = ProjectUser.objects.all().order_by("username")
    # is_user_manager = acl_handler.is_user_manager(request)
    context = {
        "object_list": data,
        "url_name": "project-user-page",
        "title": _("Project Users"),
        # "is_user_manager": is_user_manager,
    }
    return render(request, "project/users/project-user-page.html", context)


def _save_project_user(form):
    try:
        with transaction.atomic():
            form.instance.save()
    except IntegrityError:
        try:
            form.validate_email_unique(form.cleaned_data["email"])
        except ValidationError as error:
            form.add_error("email", error)
            return False
        if (
            ProjectUser.objects.filter(username=form.cleaned_data["username"])
            .exclude(pk=form.instance.pk)
            .exists()
        ):
            form.add_error(
                "username",
                form.instance.unique_error_message(ProjectUser, ["username"]),
            )
            return False
        raise
    return True


@group_required("Access Administrator")
def project_user_add(request):
    context = {
        "title": _("Create Project User"),
        "url_name": "project-user-page",
    }
    if request.method == "POST":
        form = forms.ProjectUserForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: ProjectUser = form.save(commit=False)
            obj.set_password(form.cleaned_data["password"])
            if _save_project_user(form):
                messages.success(
                    request,
                    _("Project User %(username)s created successfully.")
                    % {"username": obj.username},
                )
                return redirect("project-user-page")
        else:
            messages.error(request, _("Project User not valid."))
            context["form"] = form
    else:
        context["form"] = forms.ProjectUserForm()

    return render(request, "project/simple-form.html", context)


@group_required("Access Administrator")
def project_user_update(request, pk):
    obj = ProjectUser.objects.get(id=pk)
    form = forms.ProjectUserForm(instance=obj)

    if request.method == "POST":
        original_password = obj.password
        form = forms.ProjectUserForm(request.POST, instance=obj)
        if form.is_valid():
            obj: ProjectUser = form.save(commit=False)
            if form.cleaned_data["password"]:
                obj.set_password(form.cleaned_data["password"])
            else:
                obj.password = original_password
            if _save_project_user(form):
                messages.success(
                    request,
                    _("Project User %(username)s updated successfully.")
                    % {"username": obj.username},
                )
                return redirect("project-user-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Project User Update"),
            "url_name": "project-user-page",
        },
    )


@group_required("Access Administrator")
def project_user_delete(request, pk):
    obj = ProjectUser.objects.get(id=pk)
    if request.method == "POST":
        obj.delete()
        return redirect("project-user-page")
    return render(
        request,
        "core/delete-object.html",
        {
            "object": obj,
            "title": _("Project User Delete"),
            "url_name": "project-user-page",
            "back": "project-user-page",
        },
    )


@group_required("Access Administrator")
def project_user_groups_update(request, pk):
    user = ProjectUser.objects.get(id=pk)
    unassigned_groups = Group.objects.exclude(user=user)
    assigned_groups = Group.objects.filter(user=user)
    context = {
        "user": user,
        "unassigned_groups": unassigned_groups,
        "assigned_groups": assigned_groups,
        "title": _("Manage Groups for %(username)s") % {"username": user.username},
        "url_name": "project-user-page",
    }
    if request.method == "POST":
        selected_groups = request.POST.getlist("groups")
        # Update user groups without deleteing existing ones first
        user.groups.add(*Group.objects.filter(id__in=selected_groups))
        messages.success(
            request,
            _("Groups updated successfully for user %(username)s.")
            % {"username": user.username},
        )
        return redirect("project-user-groups-update", pk=user.pk)

    return render(request, "project/users/project-user-groups-update.html", context)


@group_required("Access Administrator")
def project_user_groups_delete(request, user_pk, group_pk):
    user = ProjectUser.objects.get(id=user_pk)
    group = Group.objects.get(id=group_pk)
    if request.method == "POST":
        user.groups.remove(group)
        messages.success(
            request,
            _("Group %(group_name)s removed successfully from user %(username)s."),
        )
        return redirect("project-user-groups-update", pk=user.pk)
    context = {
        "object": group,
        "title": _("Remove Group %(group_name)s from User %(username)s")
        % {"group_name": group.name, "username": user.username},
        "url_name": "project-user-page",
        "back": "project-user-page",
    }
    return render(request, "core/delete-object.html", context)


@group_required("Access Administrator")
def project_group_page(request):
    data = Group.objects.all().order_by("name")
    context = {
        "object_list": data,
        "url_name": "project-group-page",
        "title": _("Project Group Management"),
    }
    return render(request, "project/users/project-group-page.html", context)


@group_required("Access Administrator")
def project_group_add(request):
    context = {
        "title": _("Register New Group"),
        "url_name": "project-group-page",
    }
    if request.method == "POST":
        form = forms.GroupForm(request.POST)
        if form.is_valid():
            context["form"] = form
            instance: Group = form.save(commit=False)
            try:
                instance.save()
                form.save_m2m()
                messages.success(
                    request,
                    _("Group %(group_name)s created successfully.")
                    % {"group_name": instance.name},
                )
                return redirect("project-group-page")
            except IntegrityError:
                messages.error(
                    request,
                    _("Group %(group_name)s exists already.")
                    % {"group_name": instance.name},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Group not valid."))
            context["form"] = form
    else:
        context["form"] = forms.GroupForm

    return render(request, "project/simple-form.html", context)


@group_required("Access Administrator")
def project_group_update(request, pk):
    obj = Group.objects.get(id=pk)
    form = forms.GroupForm(instance=obj)

    if request.method == "POST":
        form = forms.GroupForm(request.POST, instance=obj)
        if form.is_valid():
            instance: Group = form.save(commit=False)
            instance.save()
            form.save_m2m()
            messages.success(request, _("Group updated successfully."))
            return redirect("project-group-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Group Update"),
            "url_name": "project-group-page",
        },
    )


@group_required("Access Administrator")
def project_group_delete(request, pk):
    obj = Group.objects.get(id=pk)
    if request.method == "POST":
        obj.delete()
        return redirect("project-group-page")
    return render(
        request,
        "core/delete-object.html",
        {
            "object": obj,
            "title": _("Group Delete"),
            "url_name": "project-group-page",
            "back": "project-group-page",
        },
    )


# view to show permissions not assigned to any group
@group_required("Access Administrator")
def group_permissions_matrix_update(request):
    all_permissions = Permission.objects.all().order_by("content_type__app_label")
    groups = Group.objects.all()

    if request.method == "POST":
        # Assign selected permissions to a group
        # input names are in the format permission_<permission.id>_group_<group.id>
        # e.g., permission_5_group_2
        # Iterate through POST data to find selected permissions
        # for permission that are unchecked, we need to remove them from the group
        # get a list of all permissions assigned to each group and compare to the POST data in order to determine which permissions to add or remove
        for group in groups:
            group_permissions = set(group.permissions.values_list("id", flat=True))
            for permission in all_permissions:
                input_name = f"permission_{permission.id}_group_{group.id}"
                if input_name in request.POST:
                    # Permission is checked, add it to the group if not already present
                    if permission.id not in group_permissions:
                        group.permissions.add(permission)
                else:
                    # Permission is unchecked, remove it from the group if present
                    if permission.id in group_permissions:
                        group.permissions.remove(permission)
        messages.success(request, _("Permissions updated successfully."))
        return redirect("group-permissions-matrix-update")

    context = {
        "groups": groups,
        "object_list": all_permissions,
        "url_name": "group-permissions-matrix-update",
        "title": _("All Permissions"),
    }
    return render(
        request, "project/users/group-permissions-matrix-update.html", context
    )


@login_required
def plant_collection_csv(request):
    data = models.PlantProfile.objects.filter(plantcollection__owner=request.user)

    row_header = [
        "Latin Name",
        "English Name",
        "French Name",
        "Max Height(feet)",
        "Max Width(feet)",
        "Bloom Start",
        "Bloom End",
        "Bloom Colour",
        "Full Sun",
        "Part Shade",
        "Full Shade",
        "Moisture Dry",
        "Moisture Medium",
        "Moisture Wet",
        "Lifespan",
        "Plant Type",
        "Harvesting Start",
        "Seed Event Table",
        "Toxicity",
        "Harvesting Indicator",
        "Harvesting Mean",
        "Seed Viability Test",
        "Seed Storage",
        "Packaging Measure",
        "Stratification requirement",
        "Sowing Depth (inches)",
        "Plant Profile URL",
    ]
    response = HttpResponse(
        content_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="plant-collection.csv"'},
    )

    writer = csv.writer(response)
    writer.writerow(row_header)
    for plant in data:
        plant: (
            models.PlantProfile
        )  # Type hint for better IDE support and code readability
        row = [
            plant.latin_name,
            plant.english_name,
            plant.french_name,
            plant.max_height,
            plant.max_width,
            plant.bloom_start,
            plant.bloom_end,
            plant.bloom_colour,
            "Yes" if plant.full_sun else "No",
            "Yes" if plant.part_shade else "No",
            "Yes" if plant.full_shade else "No",
            "Yes" if plant.moisture_dry else "No",
            "Yes" if plant.moisture_medium else "No",
            "Yes" if plant.moisture_wet else "No",
            plant.lifespan,
            plant.growth_habit,
            plant.harvesting_start,
            plant.seed_event_table,
            plant.toxicity_indicator,
            plant.harvesting_indicator,
            plant.harvesting_mean,
            plant.seed_viability_test,
            plant.seed_storage,
            plant.packaging_measure,
            f"{plant.stratification_duration},{plant.stratification_detail}",
            plant.sowing_depth,
            request.build_absolute_uri(redirect("plant-profile-page", pk=plant.pk).url),
        ]
        writer.writerow(row)
    return response


@group_required(
    [
        "Image Manager",
        "Access Administrator",
        "Plant Profile Manager",
        "Library Manager",
        "Data Analyst",
    ]
)
def siteadmin(request):
    return render(request, "project/admin/admin.html")


@group_required("Library Manager")
def plant_seed_box_label_pdf(request, pk):
    # create a pdf with elements of the plant profile including plant image, a qr code linking to the plant profile page, and formatted for seed box labels

    plant: models.PlantProfile = utils.single_plant(pk, request)
    if not plant:
        return render(request, "core/404.html", status=404)

    plant_profile_url = request.build_absolute_uri(plant.get_absolute_url())
    plant_image = utils.plant_primary_image(plant)

    qrcode_img = utils.create_qr_code_image(plant_profile_url)

    plant_lines = utils.plant_label_lines(plant, request)

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    label_width = 2.75 * inch
    label_height = 5.5 * inch
    margin_top = 0.5 * inch
    margin_left = 0.5 * inch
    c.setFont("Times-Roman", 12)

    # draw a border around the label
    c.rect(margin_left, margin_top, label_width + 2, label_height + 2)

    # Draw plant image at the top
    image_width = 190
    image_height = 190
    image_margin_left = margin_left + (label_width - image_width) / 2
    c.drawInlineImage(
        plant_image.image.path,
        image_margin_left,
        margin_top + label_height - image_height,
        width=image_width,
        height=image_height,
    )

    # Draw plant information just below the image
    text_object = c.beginText(
        margin_left + 20, margin_top + label_height - image_height - 10
    )

    for idx, line in enumerate(plant_lines):
        text_object.setFont(line["font_name"], 10)
        text_object.textLine(line["text"])
        if idx == 2:
            c.drawText(text_object)
            y_pos = margin_top + label_height - image_height - ((idx + 1) * 12)
            c.line(margin_left, y_pos - 2, margin_left + label_width, y_pos - 2)
            text_object = c.beginText(margin_left + 20, y_pos - 15)
        c.drawText(text_object)

    # Draw QR code just below the plant information
    c.drawInlineImage(
        qrcode_img,
        margin_left + (label_width - 55) / 2,
        margin_top,
        width=55,
        height=55,
    )

    c.showPage()
    c.save()

    buffer.seek(0)
    return FileResponse(
        buffer,
        as_attachment=True,
        filename=f"{plant.latin_name.replace(' ', '_')}_seed_box_label.pdf",
    )


def plant_label_pdf(request, pk):
    plant = utils.single_plant(pk, request)
    plant_lines = utils.plant_label_lines(plant, request)
    plant_info_len = len(plant_lines)
    plant_longest_string = max((line["text"] for line in plant_lines), key=len)
    buffer = io.BytesIO()

    c = canvas.Canvas(buffer, pagesize=landscape(letter))
    c.setStrokeColor(black)

    label_width = (
        len(plant_longest_string) * 0.08
    )  # Changed to 0.08 to take into account bold text.
    label_margin_x = 0.1
    label_margin_y = 0.1
    line_spacing = 0.155
    label_height = plant_info_len * line_spacing + line_spacing
    y_range = int(8.5 / label_height) + 1
    x_positions = [label_margin_x * inch * label_width]
    counter = 1
    while x_positions[-1] + (label_margin_x + label_width) * inch < 11 * inch:
        x_positions.append(
            (label_margin_x + label_width * counter + label_margin_x) * inch
        )
        counter += 1
    y_positions = [(y_ + label_margin_y) * inch * label_height for y_ in range(y_range)]

    c.grid(x_positions, y_positions)
    c.setStrokeColor(black)

    def draw_plant_info(
        c, x_position, y_position, label_margin_x, label_margin_y, line_spacing, info
    ):
        for idx, line in enumerate(reversed(info)):
            xpos = x_position + label_margin_x * inch
            ypos = y_position + (label_margin_y + line_spacing * idx) * inch
            c.setFont(line["font_name"], 10)
            c.drawString(xpos, ypos, line["text"])

    for x in range(len(x_positions) - 1):
        for y in range(y_range - 1):
            draw_plant_info(
                c,
                x_positions[x],
                y_positions[y],
                label_margin_x,
                label_margin_y,
                line_spacing,
                plant_lines,
            )

    # Draw packaging size on just above the largest y_positions value and centered
    c.setFont("Times-Bold", 12)
    packaging_text = f"Packaging Size: {plant.packaging_measure}"
    text_width = c.stringWidth(packaging_text, "Times-Bold", 12)
    x_position = (11 * inch - text_width) / 2
    y_position = y_positions[-1] + 0.25 * inch
    c.drawString(x_position, y_position, packaging_text)

    c.setFillColor(red)

    c.showPage()
    c.save()

    buffer.seek(0)
    return FileResponse(
        buffer, as_attachment=True, filename=f"{plant.latin_name.replace(' ', '_')}.pdf"
    )


def plant_catalog(request):
    plants = models.PlantProfile.objects.none()
    context = {
        "title": _("Plant Catalog"),
        "object_list": plants,
        "url_name": "plant-catalog",
    }
    return render(request, "project/plant-catalog.html", context)


# View to update plant profile characteristics


@group_required(["Plant Profile Manager"])
# update the environmental requirements of a plant profile if there is a post request
def plant_environmental_requirement_update(request, pk):
    plant = utils.single_plant(pk, request)
    if request.method == "POST":
        plant.full_sun = request.POST.get("full_sun") == "on"
        plant.part_shade = request.POST.get("part_shade") == "on"
        plant.full_shade = request.POST.get("full_shade") == "on"
        plant.moisture_dry = request.POST.get("moisture_dry") == "on"
        plant.moisture_medium = request.POST.get("moisture_medium") == "on"
        plant.moisture_wet = request.POST.get("moisture_wet") == "on"
        plant.limestone_tolerant = request.POST.get("limestone_tolerant") == "on"
        plant.sand_tolerant = request.POST.get("sand_tolerant") == "on"
        plant.acidic_soil_tolerant = request.POST.get("acidic_soil_tolerant") == "on"
        plant.save()
        messages.success(request, _("Environmental requirements updated successfully."))
        return redirect("plant-profile-page", pk=plant.pk)
    context = {
        "title": _("%(latin_name)s - Environmental Requirements")
        % {"latin_name": plant.latin_name},
        "plant": plant,
    }
    return render(
        request, "project/update/plant-environmental-requirement-update.html", context
    )


@group_required(["Plant Profile Manager", "Library Manager"])
def plant_identification_information_update(request, pk):
    plant = utils.single_plant(pk, request)
    context = {
        "title": _("%(latin_name)s - Identification Information")
        % {"latin_name": plant.latin_name},
        "plant": plant,
    }
    if request.method == "POST":
        form = forms.PlantIdentificationInformationForm(request.POST, instance=plant)
        if form.is_valid():
            form.save()
            messages.success(
                request, _("Identification information updated successfully.")
            )
            return redirect("plant-profile-page", pk=plant.pk)
        else:
            messages.error(request, _("Error updating identification information."))
    return render(
        request, "project/update/plant-identification-information-update.html", context
    )


@group_required(["Plant Profile Manager", "Library Manager"])
def plant_identification_information_create(request):
    context = {
        "title": _("Create Plant Identification Information"),
    }
    if request.method == "POST":
        form = forms.PlantIdentificationInformationForm(request.POST)
        if form.is_valid():
            # Check if the plant already exists and if so, return message error
            latin_name = form.cleaned_data["latin_name"].capitalize()

            if models.PlantProfile.objects.filter(latin_name=latin_name).exists():
                messages.error(
                    request,
                    _(
                        "A plant with this Latin name %(latin_name)s already exists. Please choose a different name."
                    )
                    % {"latin_name": latin_name},
                )
                return render(
                    request,
                    "project/plant-identification-information-create.html",
                    context,
                )

            context["form"] = form
            vascan_result = vascan.vascan_query(form.cleaned_data["latin_name"])
            taxon_id = vascan.extract_taxon_id(vascan_result)
            english_name = vascan.extract_english_name(vascan_result)
            french_name = vascan.extract_french_name(vascan_result)

            plant: models.PlantProfile = form.save(commit=False)
            plant.taxon = taxon_id
            plant.english_name = english_name
            plant.french_name = french_name
            plant.save()
            messages.success(
                request, _("Plant identification information created successfully.")
            )
            return redirect("plant-profile-page", pk=plant.pk)
    else:
        form = forms.PlantIdentificationInformationForm()
    context["form"] = form

    return render(
        request, "project/plant-identification-information-create.html", context
    )


@group_required(["Plant Profile Manager", "Library Manager"])
def plant_growth_characteristics_update(request, pk):
    plant: models.PlantProfile = utils.single_plant(pk, request)
    plants_complements = models.PlantComplementary.objects.filter(plant_profile_id=pk)
    plants = models.PlantProfile.all_objects.exclude(
        pk__in=[p.complement_id for p in plants_complements]
    )
    growth_habits = models.GrowthHabit.objects.all().order_by("growth_habit")
    lifespan_choices = models.PlantLifespan.objects.all().order_by("lifespan")
    bloom_colours = models.BloomColour.objects.all().order_by("bloom_colour")
    bloom_starts = bloom_ends = utils.MONTHS
    context = {
        "title": _("%(latin_name)s - Growth Characteristics")
        % {"latin_name": plant.latin_name},
        "plant": plant,
        "growth_habits": growth_habits,
        "bloom_colours": bloom_colours,
        "bloom_starts": bloom_starts,
        "bloom_ends": bloom_ends,
        "lifespan_choices": lifespan_choices,
        "plants": plants,
        "plant_complements": plants_complements,
    }

    if request.method == "POST":
        form = forms.PlantGrowthCharacteristicsForm(request.POST, instance=plant)
        if form.is_valid():
            # Get the plant complements from the form
            form.save()

            # Clear existing complements
            models.PlantComplementary.objects.filter(plant_profile=plant).delete()

            # Add new complements from the form data
            complement_ids = request.POST.getlist("complements")
            if complement_ids:
                for complement_id in complement_ids:
                    try:
                        complement_plant = models.PlantProfile.objects.get(
                            pk=complement_id
                        )
                        try:
                            models.PlantComplementary.objects.create(
                                plant_profile=plant, complement=complement_plant
                            )
                        except IntegrityError:
                            messages.warning(
                                request,
                                _(
                                    "Complementary plant ID {complement_id} already exists."
                                )
                                % {"complement_id": complement_id},
                            )
                    except models.PlantProfile.DoesNotExist:
                        messages.warning(
                            request,
                            _("Complementary plant ID {complement_id} not found.")
                            % {"complement_id": complement_id},
                        )
            messages.success(request, _("Growth characteristics updated successfully."))
            return redirect("plant-profile-page", pk=plant.pk)
        else:
            import logging

            logger = logging.getLogger("django")

            # Detailed logging
            logger.error("Form validation failed: %s", form.errors.as_json())

            # Also check cleaned_data to see what passed validation
            logger.debug("Cleaned data: %s", form.cleaned_data)
            # Show specific error messages to user
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(
                        request, _("{field}: {error}").format(field=field, error=error)
                    )

    else:
        form = forms.PlantGrowthCharacteristicsForm(instance=plant)
    return render(
        request, "project/update/plant-growth-characteristics-update.html", context
    )


@group_required(["Plant Profile Manager"])
def plant_landscape_use_and_application_update(request, pk):
    plant = utils.single_plant(pk, request)
    context = {
        "title": _("%(latin_name)s - Landscape Use and Application")
        % {"latin_name": plant.latin_name},
        "plant": plant,
    }
    if request.method == "POST":
        form = forms.PlantLandscapeUseAndApplicationForm(request.POST, instance=plant)
        if form.is_valid():
            form.save()
            messages.success(
                request, _("Landscape use and application updated successfully.")
            )
            return redirect("plant-profile-page", pk=plant.pk)
        else:
            messages.error(request, _("Error updating landscape use and application."))
    else:
        form = forms.PlantLandscapeUseAndApplicationForm(instance=plant)
    context["form"] = form
    return render(
        request,
        "project/update/plant-landscape-use-and-application-update.html",
        context,
    )


@group_required(["Plant Profile Manager"])
def plant_substitute_to_update(request, pk):
    plant = utils.single_plant(pk, request)
    unsupported_substitutes = models.NonNativeSpecies.objects.exclude(
        pk__in=plant.substitute_for_non_native.all()
    )
    context = {
        "title": _("%(latin_name)s - Alternative To")
        % {"latin_name": plant.latin_name},
        "plant": plant,
        "unsupported_substitutes": unsupported_substitutes,
    }
    if request.method == "POST":
        form = forms.PlantSubstituteToForm(request.POST, instance=plant)
        if form.is_valid():
            form.save()
            messages.success(request, _("Substitutes updated successfully."))
            return redirect("plant-profile-page", pk=plant.pk)
        else:
            messages.error(request, _("Error updating substitutes."))
    else:
        form = forms.PlantSubstituteToForm(instance=plant)
    context["form"] = form
    return render(request, "project/update/plant-substitute-update.html", context)


@group_required(["Plant Profile Manager"])
def plant_ecological_benefits_update(request, pk):
    plant = utils.single_plant(pk, request)
    unsupported_butterflies = models.ButterflySpecies.objects.exclude(
        pk__in=plant.butterflies.all()
    )
    unsupported_bees = models.BeeSpecies.objects.exclude(pk__in=plant.bees.all())
    context = {
        "title": _("%(latin_name)s - Ecological Benefits")
        % {"latin_name": plant.latin_name},
        "plant": plant,
        "unsupported_butterflies": unsupported_butterflies,
        "unsupported_bees": unsupported_bees,
    }
    if request.method == "POST":
        form = forms.PlantEcologicalBenefitsForm(request.POST, instance=plant)
        if form.is_valid():
            form.save()
            messages.success(request, _("Ecological benefits updated successfully."))
            return redirect("plant-profile-page", pk=plant.pk)
        else:
            messages.error(request, _("Error updating ecological benefits."))
    else:
        form = forms.PlantEcologicalBenefitsForm(instance=plant)
    context["form"] = form
    return render(
        request, "project/update/plant-ecological-benefits-update.html", context
    )


@group_required(["Plant Profile Manager"])
def plant_introductory_gardening_experience_update(request, pk):
    plant = utils.single_plant(pk, request)
    context = {
        "title": _("%(latin_name)s - Introductory Gardening Experience")
        % {"latin_name": plant.latin_name},
        "plant": plant,
    }
    if request.method == "POST":
        form = forms.PlantIntroductoryGardeningExperienceForm(
            request.POST, instance=plant
        )
        if form.is_valid():
            form.save()
            messages.success(
                request, _("Introductory gardening experience updated successfully.")
            )
            return redirect("plant-profile-page", pk=plant.pk)
        else:
            messages.error(
                request, _("Error updating introductory gardening experience.")
            )
    else:
        form = forms.PlantIntroductoryGardeningExperienceForm(instance=plant)
    context["form"] = form
    return render(
        request,
        "project/update/plant-introductory-gardening-experience-update.html",
        context,
    )


@group_required(["Plant Profile Manager"])
def plant_special_features_and_consideration_update(request, pk):
    plant = utils.single_plant(pk, request)
    context = {
        "title": _("%(latin_name)s - Special Features and Considerations")
        % {"latin_name": plant.latin_name},
        "plant": plant,
    }
    if request.method == "POST":
        form = forms.PlantSpecialFeaturesAndConsiderationForm(
            request.POST, instance=plant
        )
        if form.is_valid():
            form.save()
            messages.success(
                request, _("Special features and considerations updated successfully.")
            )
            return redirect("plant-profile-page", pk=plant.pk)
        else:
            messages.error(
                request, _("Error updating special features and considerations.")
            )
    else:
        form = forms.PlantSpecialFeaturesAndConsiderationForm(instance=plant)
    context["form"] = form

    ecozones = models.Ecozone.objects.all().order_by("ecozone")
    context["ecozones"] = ecozones

    ecozones_ids = plant.ecozones.values_list("id", flat=True)
    context["ecozones_ids"] = ecozones_ids
    return render(
        request,
        "project/update/plant-special-features-and-considerations-update.html",
        context,
    )


@group_required(["Plant Profile Manager"])
def plant_harvesting_update(request, pk):
    plant = utils.single_plant(pk, request)
    harvesting_months = utils.MONTHS
    # packaging measures
    # packaging_measures = models.PackagingMeasure.objects.all().order_by(
    #     "packaging_measure"
    # )
    # if not packaging_measures:
    #     messages.warning(
    #         request, "No packaging measures available. Please add some first."
    #     )
    #     return redirect("packaging-measure-table")

    # On Cultivars
    one_cultivars = models.OneCultivar.objects.all().order_by("one_cultivar")
    if not one_cultivars:
        messages.warning(
            request, _("No on cultivars available. Please add some first.")
        )
        return redirect("on-cultivar-table")

    # # Seed Viability Tests
    # seed_viability_tests = models.SeedViabilityTest.objects.all().order_by(
    #     "seed_viability_test"
    # )
    # if not seed_viability_tests:
    #     messages.warning(
    #         request, "No seed viability tests available. Please add some first."
    #     )
    #     return redirect("seed-viability-test-table")

    # Seed Storage
    seed_storages = models.SeedStorage.objects.all().order_by("seed_storage")
    if not seed_storages:
        messages.warning(
            request, _("No seed storage options available. Please add some first.")
        )
        return redirect("seed-storage-table")

    # harvesting indicators
    harvesting_indicators = models.HarvestingIndicator.objects.all().order_by(
        "harvesting_indicator"
    )
    if not harvesting_indicators:
        messages.warning(
            request, _("No harvesting indicators available. Please add some first.")
        )
        return redirect("harvesting-indicator-table")

    # harvesting means
    harvesting_means = models.HarvestingMean.objects.all().order_by("harvesting_mean")
    if not harvesting_means:
        messages.warning(
            request, _("No harvesting means available. Please add some first.")
        )
        return redirect("harvesting-mean-table")

    # # seed heads
    seed_heads = models.SeedHead.objects.all().order_by("seed_head")
    if not seed_heads:
        messages.warning(request, _("No seed heads available. Please add some first."))
        return redirect("seed-head-table")

    # seed viability tests
    seed_viability_tests = models.SeedViabilityTest.objects.all().order_by(
        "seed_viability_test"
    )
    if not seed_viability_tests:
        messages.warning(
            request, _("No seed viability tests available. Please add some first.")
        )
        return redirect("seed-viability-test-table")

    # # seed event table
    # seed_event_table = models.SeedEventTable.objects.all().order_by("seed_event_table")
    # if not seed_event_table:
    #     messages.warning(
    #         request,
    #         "No seed event table available for this plant. Please add some first.",
    #     )
    #     return redirect("seed-event-table-table")

    if request.method == "POST":
        form = forms.PlantHarvestingForm(request.POST, instance=plant)
        if form.is_valid():
            form.save()
            messages.success(
                request, _("Harvesting and seed sharing updated successfully.")
            )
            return redirect("plant-profile-page", pk=plant.pk)
        else:
            messages.error(request, _("Error updating harvesting and seed sharing."))
    else:
        form = forms.PlantHarvestingForm(instance=plant)

    context = {
        "title": _("%(latin_name)s - Harvesting and Seed Sharing")
        % {"latin_name": plant.latin_name},
        "plant": plant,
        # "packaging_measures": packaging_measures,
        "one_cultivars": one_cultivars,
        "seed_viability_tests": seed_viability_tests,
        "seed_storages": seed_storages,
        # "sowing_depth": sowing_depth,
        "harvesting_months": harvesting_months,
        "harvesting_indicators": harvesting_indicators,
        "harvesting_means": harvesting_means,
        "seed_heads": seed_heads,
        # "seed_event_table": seed_event_table,
    }
    return render(request, "project/update/plant-harvesting-update.html", context)


@group_required(["Plant Profile Manager"])
def plant_sowing_update(request, pk):
    plant = utils.single_plant(pk, request)

    # sowing depth
    sowing_depth = models.SowingDepth.objects.all().order_by("sowing_depth")
    if not sowing_depth:
        messages.warning(
            request, _("No sowing depth available. Please add some first.")
        )
        return redirect("sowing-depth-table")
    stratification_duration = models.StratificationDuration.objects.all().order_by(
        "stratification_duration"
    )
    if not stratification_duration:
        messages.warning(
            request, _("No stratification duration available. Please add some first.")
        )
        return redirect("stratification-duration-table")

    if request.method == "POST":
        form = forms.PlantSowingForm(request.POST, instance=plant)
        if form.is_valid():
            form.save()
            messages.success(request, _("Sowing information updated successfully."))
            return redirect("plant-profile-page", pk=plant.pk)
        else:
            messages.error(request, _("Error updating sowing information."))
    else:
        form = forms.PlantSowingForm(instance=plant)

    context = {
        "title": _("%(latin_name)s - Sowing Information")
        % {"latin_name": plant.latin_name},
        "plant": plant,
        "sowing_depth": sowing_depth,
        "stratification_duration": stratification_duration,
        "form": form,
    }
    return render(request, "project/update/plant-sowing-update.html", context)


@group_required(["Plant Profile Manager"])
def plant_seed_distribution_update(request, pk):
    plant = utils.single_plant(pk, request)

    if request.method == "POST":
        form = forms.PlantSeedDistributionForm(request.POST, instance=plant)
        if form.is_valid():
            form.save()
            messages.success(
                request, _("Seed distribution information updated successfully.")
            )
            return redirect("plant-profile-page", pk=plant.pk)
        else:
            messages.error(request, _("Error updating seed distribution information."))
    else:
        form = forms.PlantSeedDistributionForm(instance=plant)

    context = {
        "title": _("%(latin_name)s - Seed Distribution Information")
        % {"latin_name": plant.latin_name},
        "plant": plant,
        "form": form,
    }
    return render(
        request, "project/update/plant-seed-distribution-update.html", context
    )


@group_required("Library Manager")
def plant_ecozones(request):
    # export a csv file of all plants with their ecozones.
    # the first row is the header with the ecozone names.
    # the first column is the latin name.
    # other columns are the ecozones, with a 1 if the plant is in that ecozone, 0 otherwise.
    plants = models.PlantProfile.objects.all().order_by("latin_name")
    ecozones = models.Ecozone.objects.all().order_by("ecozone")
    response = HttpResponse(
        content_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="plant-ecozones.csv"'},
    )
    writer = csv.writer(response)
    header = ["Latin Name"] + [ecozone.ecozone for ecozone in ecozones]
    writer.writerow(header)
    for plant in plants:
        row = [plant.latin_name]
        plant_ecozones = plant.ecozones.values_list("ecozone", flat=True)
        for ecozone in ecozones:
            if ecozone.ecozone in plant_ecozones:
                row.append(1)
            else:
                row.append(0)
        writer.writerow(row)
    return response


@group_required("Library Manager")
def admin_lifespan_page(request):
    obj = models.PlantLifespan.objects.annotate(
        plant_count=Count("plantprofile")
    ).order_by("lifespan")
    context = {
        "title": _("Plant Lifespans"),
        "object_list": obj,
        "url_name": "admin-lifespan-page",
    }
    return render(request, "project/admin/admin-lifespan-page.html", context)


@group_required("Library Manager")
def admin_lifespan_add(request):
    context = {
        "title": _("Register New Plant Lifespan"),
        "url_name": "admin-lifespan-page",
    }
    if request.method == "POST":
        form = forms.AdminLifespanForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(request, f"Lifespan {obj.lifespan} exists already.")
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Lifespan not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminLifespanForm()

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_lifespan_update(request, pk):
    obj = models.PlantLifespan.objects.get(id=pk)
    form = forms.AdminLifespanForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminLifespanForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-lifespan-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Lifespan Update"),
            "url_name": "admin-lifespan-page",
        },
    )


@group_required("Library Manager")
def admin_lifespan_delete(request, pk):
    obj: models.PlantLifespan = models.PlantLifespan.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.lifespan)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-lifespan-page")
    context = {"object": obj, "back": "admin-lifespan-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_growth_habit_page(request):
    obj = models.GrowthHabit.objects.annotate(
        plant_count=Count("plantprofile")
    ).order_by("growth_habit")
    context = {
        "title": _("Growth Habit"),
        "object_list": obj,
        "url_name": "admin-growth-habit-page",
    }
    return render(request, "project/admin/admin-growth-habit-page.html", context)


@group_required("Library Manager")
def admin_growth_habit_add(request):
    context = {
        "title": _("Create Growth Habit"),
        "url_name": "admin-growth-habit-page",
    }
    if request.method == "POST":
        form = forms.HabitForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.GrowthHabit = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Habit %(obj)s exists already.") % {"obj": obj.growth_habit},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Habit not valid."))
            context["form"] = form
    else:
        context["form"] = forms.HabitForm()

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_growth_habit_update(request, pk):
    obj = models.GrowthHabit.objects.get(id=pk)
    form = forms.HabitForm(instance=obj)

    if request.method == "POST":
        form = forms.HabitForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("admin-growth-habit-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Habit Update"),
            "url_name": "admin-growth-habit-page",
        },
    )


@group_required("Library Manager")
def admin_growth_habit_delete(request, pk):
    obj: models.GrowthHabit = models.GrowthHabit.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.growth_habit)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-growth-habit-page")
    context = {"object": obj, "back": "admin-growth-habit-page"}
    return render(request, "core/delete-object.html", context)


@group_required(["Image Manager"])
def admin_images_page(request):
    images_list = models.PlantImage.objects.annotate(
        plant_count=Count("plant_profile")
    ).order_by("plant_profile__latin_name")

    # Set up pagination
    paginator = Paginator(images_list, 18)  # Show 20 images per page
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    context = {
        "is_paginated": page_obj.has_other_pages(),
        "title": _("Images"),
        "object_list": page_obj,
        "page_obj": page_obj,
        "url_name": "admin-images-page",
    }
    return render(request, "project/admin/admin-images-page.html", context)


@group_required(["Image Manager"])
def admin_image_add(request):
    context = {
        "title": _("Register New Image"),
        "url_name": "admin-images-page",
    }
    if request.method == "POST":
        form = forms.AdminImageForm(request.POST, request.FILES)
        if form.is_valid():
            context["form"] = form
            obj: models.PlantImage = form.save(commit=False)

            # check if an image for this plant profile and morphology_aspect already exists
            if models.PlantImage.objects.filter(
                plant_profile=obj.plant_profile, morphology_aspect=obj.morphology_aspect
            ).exists():
                messages.error(
                    request,
                    _(
                        "An image for the plant profile <em>%(plant_profile)s</em> and morphology aspect <em>%(morphology_aspect)s</em> already exists. Please update the existing image instead.  If you want to add a new image, please select a different morphology aspect."
                    )
                    % {
                        "plant_profile": obj.plant_profile,
                        "morphology_aspect": obj.morphology_aspect,
                    },
                )
                return render(
                    request,
                    "project/admin/admin-image-form.html",
                    context,
                )
            # set obj.photo_date to today if not set
            if not obj.photo_date:
                obj.photo_date = datetime.now().date()

            extension = obj.image.name.split(".")[-1]
            plant_name = obj.plant_profile.latin_name.replace(" ", "_").lower()

            # Set the image name with the correct path
            obj.image.name = f"{obj.plant_profile.pk}/{plant_name}.{extension}"

            # set photo_date to today if not set
            if not obj.photo_date:
                obj.photo_date = datetime.now().date()

            obj.save()
            gps_data = utils.flush_gps_coordinates(obj.image.path)
            if gps_data:
                gps_check = utils.get_image_gps_coordinates(obj.image.path)
                if gps_check:
                    msg = _("GPS data not deleted successfully.")
                    messages.warning(request, msg)
                else:
                    msg = _("GPS data deleted successfully.")
                    messages.success(request, msg)

            messages.success(
                request,
                _(
                    "Image for %(plant_profile)s added successfully. GPS Data: %(gps_data)s"
                )
                % {"plant_profile": obj.plant_profile, "gps_data": gps_data},
            )
            return render(
                request,
                "project/admin/admin-image-form.html",
                context,
            )
    else:
        context["form"] = forms.AdminImageForm()

    return render(request, "project/admin/admin-image-form.html", context)


@group_required(["Image Manager"])
def admin_image_update(request, pk):
    obj = models.PlantImage.objects.get(id=pk)
    form = forms.AdminImageForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminImageForm(request.POST, request.FILES, instance=obj)
        if form.is_valid():
            form.save()
            return redirect("plant-profile-images", pk=obj.plant_profile.pk)

    return render(
        request,
        "project/admin/admin-image-form.html",
        {
            "form": form,
            "title": _("Image Update"),
            "url_name": "admin-images-page",
        },
    )


@group_required(["Image Manager"])
def admin_image_delete(request, pk):
    obj: models.PlantImage = models.PlantImage.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.plant_profile)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("plant-profile-images", pk=obj.plant_profile.pk)
    context = {"object": obj, "back": "admin-images-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Image Manager")
def admin_plant_image_add(request, pk):
    plant = models.PlantProfile.objects.get(id=pk)
    context = {
        "title": _("Add Image for %(latin_name)s") % {"latin_name": plant.latin_name},
        "url_name": "plant-profile-page",
        "plant": plant,
    }
    if request.method == "POST":
        form = forms.AdminImageForm(request.POST, request.FILES)
        if form.is_valid():
            context["form"] = form
            obj: models.PlantImage = form.save(commit=False)
            obj.plant_profile = plant

            # check if an image for this plant profile and morphology_aspect already exists
            if models.PlantImage.objects.filter(
                plant_profile=obj.plant_profile, morphology_aspect=obj.morphology_aspect
            ).exists():
                messages.error(
                    request,
                    _(
                        "An image for the plant profile <em>%(plant_profile)s</em> and morphology aspect <em>%(morphology_aspect)s</em> already exists. Please update the existing image instead.  If you want to add a new image, please select a different morphology aspect."
                    )
                    % {
                        "plant_profile": obj.plant_profile,
                        "morphology_aspect": obj.morphology_aspect,
                    },
                )
                return render(
                    request,
                    "project/admin/admin-image-form.html",
                    context,
                )
            # set obj.photo_date to today if not set
            if not obj.photo_date:
                obj.photo_date = datetime.now().date()

            extension = obj.image.name.split(".")[-1]
            plant_name = obj.plant_profile.latin_name.replace(" ", "_").lower()

            # Set the image name with the correct path
            obj.image.name = f"{obj.plant_profile.pk}/{plant_name}.{extension}"

            obj.save()
            messages.success(
                request,
                _("Image for %(plant_profile)s added successfully.")
                % {"plant_profile": obj.plant_profile},
            )
            return redirect("plant-profile-images", pk=plant.pk)
    else:
        context["form"] = forms.AdminImageForm(plant_profile_pk=plant.pk)

    return render(request, "project/admin/admin-image-form.html", context)


@group_required("Library Manager")
def admin_plant_morphology_page(request):
    obj = models.PlantMorphology.objects.annotate(
        image_count=Count("plantimage")
    ).order_by("element")
    context = {
        "title": _("Plant Morphology Elements"),
        "object_list": obj,
        "url_name": "admin-plant-morphology-page",
    }
    return render(request, "project/admin/admin-plant-morphology-page.html", context)


@group_required("Library Manager")
def admin_plant_morphology_add(request):
    context = {
        "title": _("Register New Plant Morphology Element"),
        "url_name": "admin-plant-morphology-page",
    }
    if request.method == "POST":
        form = forms.AdminPlantMorphologyForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.PlantMorphology = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Plant Morphology Element %(element)s exists already.")
                    % {"element": obj.element},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Plant Morphology Element not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminPlantMorphologyForm()

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_plant_morphology_update(request, pk):
    obj = models.PlantMorphology.objects.get(id=pk)
    form = forms.AdminPlantMorphologyForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminPlantMorphologyForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            messages.success(request, _("Plant morphology updated successfully."))
            return redirect("admin-plant-morphology-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Update Plant Morphology"),
            "url_name": "admin-plant-morphology-page",
        },
    )


@group_required("Library Manager")
def admin_plant_morphology_delete(request, pk):
    obj: models.PlantMorphology = models.PlantMorphology.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.element)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-plant-morphology-page")
    context = {"object": obj, "back": "admin-plant-morphology-page"}
    return render(request, "core/delete-object.html", context)


# ==============================
# views to handle seed ordering
# ==============================


def create_customer(request):
    """
    Display a form for creating a new customer and initialize session.
    GET: Display customer creation form
    POST: Create customer, store in session, redirect to cart
    """
    if not request.library_settings.is_shop_open:
        messages.info(request, _("The seed shop is currently closed."))
        return redirect("index")

    if request.method == "POST":
        form = forms.CustomerForm(request.POST)
        if form.is_valid():
            customer = form.save()
            utils.set_customer_in_session(request, customer)
            messages.success(request, _("Welcome! You can now start ordering seeds."))
            return redirect("shopping-cart")
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"Error in {field}: {error}")
    else:
        form = forms.CustomerForm()

    context = {
        "form": form,
        "title": _("Ship to"),
        "mapbox_access_token": getattr(settings, "MAPBOX_ACCESS_TOKEN", ""),
    }
    return render(request, "project/customer-form.html", context)


def how_to_order_seeds(request):
    """
    Display the "How to Order Seeds" page. Normally, this will be used only during the seed ordering process, i.e. when is_shop_open is True.
    """
    return render(request, "project/how-to-order-seeds.html")


def shopping_cart(request):
    """
    Display the shopping cart with all items for current customer.
    Shows cart summary and allows quantity updates.
    """
    if not request.library_settings.is_shop_open:
        messages.info(request, _("The seed shop is currently closed."))
        return redirect("index")

    customer = utils.get_or_create_customer_from_session(request)
    if not customer:
        return redirect("create-customer")

    address_form = forms.CustomerAddressForm(instance=customer)
    if request.method == "POST" and request.POST.get("action") == "update_address":
        address_form = forms.CustomerAddressForm(request.POST, instance=customer)
        if address_form.is_valid():
            previous_customer_ids = request.session.get("previous_customer_ids", [])
            original_customer_id = customer.id
            with transaction.atomic():
                if address_form.has_changed() and customer.orders.exists():
                    customer = models.Customer.objects.create(
                        first_name=customer.first_name,
                        last_name=customer.last_name,
                        email_encrypted=customer.email_encrypted,
                        email_hash=customer.email_hash,
                        application=customer.application,
                        staying_in_touch=customer.staying_in_touch,
                        accept_substitutes=customer.accept_substitutes,
                        **address_form.cleaned_data,
                    )
                    models.ShoppingCart.objects.filter(
                        customer_id=request.session["customer_id"]
                    ).update(customer=customer)
                else:
                    customer = address_form.save()
            utils.set_customer_in_session(request, customer)
            if customer.id != original_customer_id:
                request.session["previous_customer_ids"] = [
                    *previous_customer_ids,
                    original_customer_id,
                ]
            messages.success(request, _("Your shipping address has been updated."))
            return redirect("shopping-cart")
        customer.refresh_from_db()

    cart_items = utils.get_cart_items(request)
    item_count = utils.get_cart_total(request)

    context = {
        "customer": customer,
        "address_form": address_form,
        "edit_address": request.GET.get("edit_address") == "1",
        "cart_items": cart_items,
        "item_count": item_count,
        "max_items": utils.get_cart_item_limit(customer),
    }
    return render(request, "project/shopping-cart.html", context)


def add_to_cart(request, pk):
    """
    Add a plant to the shopping cart.
    Expects customer_id in session.
    if no customer in session, redirect to create customer page.
    if shop is closed, redirect to index page.
    GET: Add default quantity (1)
    POST: Add with specified quantity from form
    """
    is_htmx = request.headers.get("HX-Request") == "true"

    if not request.library_settings.is_shop_open:
        messages.info(request, _("The seed shop is currently closed."))
        if is_htmx:
            response = HttpResponse(status=200)
            response["HX-Redirect"] = reverse("index")
            return response
        return redirect("index")

    customer = utils.get_or_create_customer_from_session(request)
    if not customer:
        messages.info(
            request,
            _(
                "Please fill your personal information first, and then you will be able to edit your cart."
            ),
        )
        if is_htmx:
            response = HttpResponse(status=200)
            response["HX-Redirect"] = reverse("create-customer")
            return response
        return redirect("create-customer")

    plant = utils.single_plant(pk, request)
    if not plant:
        messages.error(request, _("Plant not found."))
        if is_htmx:
            response = HttpResponse(status=200)
            response["HX-Redirect"] = reverse("plant-catalogue")
            return response
        return redirect("plant-catalogue")

    quantity = 1
    if request.method == "POST":
        try:
            quantity = int(request.POST.get("quantity", 1))
            if quantity < 1:
                quantity = 1
        except (ValueError, TypeError):
            quantity = 1

    max_items = utils.get_cart_item_limit(customer)

    cart_item = utils.add_to_cart(request, plant, quantity)
    if not cart_item:
        new_count = utils.get_cart_total(request)
        if max_items is not None and new_count + quantity > max_items:
            messages.error(
                request,
                _(
                    "You can only order up to %(max_items)d items with your current application."
                )
                % {"max_items": max_items},
            )
        else:
            messages.error(
                request,
                _("Could not add %(quantity)d %(plant)s to cart.")
                % {"quantity": quantity, "plant": plant.latin_name},
            )
        if is_htmx:
            response = render(request, "core/_cart_messages.html", status=200)
            response["HX-Trigger"] = json.dumps({"cartChanged": new_count})
            response["HX-Retarget"] = "#cart-messages"
            response["HX-Reswap"] = "innerHTML"
            return response
        next_url = request.POST.get("next", request.GET.get("next", "shopping-cart"))
        return redirect(next_url)

    new_count = utils.get_cart_total(request)
    show_limit_message = False
    if max_items is not None and new_count >= max_items:
        current_total = new_count - quantity
        if current_total < max_items:
            messages.info(
                request,
                _(
                    "You have reached the maximum of %(max_items)d items for your current application."
                )
                % {"max_items": max_items},
            )
            show_limit_message = True

    if is_htmx:
        # For HTMX requests, return a small trigger header with the updated cart count
        # so client can update the cart indicator without a full page refresh.
        if show_limit_message:
            response = render(request, "core/_cart_messages.html", status=200)
            response["HX-Retarget"] = "#cart-messages"
            response["HX-Reswap"] = "innerHTML"
        else:
            response = HttpResponse(status=200)
        response["HX-Trigger"] = json.dumps({"cartChanged": new_count})
        return response

    # For regular requests, redirect
    next_url = request.POST.get("next", request.GET.get("next", "shopping-cart"))
    return redirect(next_url)


def update_cart_item(request, pk):
    """
    Update the quantity of an item in the shopping cart.
    POST only: Expects 'quantity' in POST data
    """
    if not request.library_settings.is_shop_open:
        messages.info(request, _("The seed shop is currently closed."))
        return redirect("index")

    customer = utils.get_or_create_customer_from_session(request)
    if not customer:
        return redirect("create-customer")

    if request.method != "POST":
        return redirect("shopping-cart")

    plant = utils.single_plant(pk, request)
    if not plant:
        messages.error(request, _("Plant not found."))
        return redirect("shopping-cart")

    try:
        quantity = int(request.POST.get("quantity", 0))
    except (ValueError, TypeError):
        quantity = 0

    if quantity <= 0:
        utils.remove_from_cart(request, plant)
        messages.success(request, _("Item removed from cart."))
    else:
        updated_item = utils.update_cart_item(request, plant, quantity)
        if updated_item:
            messages.success(request, _("Cart updated."))
        else:
            max_items = utils.get_cart_item_limit(customer)
            if max_items is None:
                messages.error(request, _("Could not update cart."))
            else:
                messages.error(
                    request,
                    _(
                        "You can only order up to %(max_items)d items with your current application."
                    )
                    % {"max_items": max_items},
                )

    return redirect("shopping-cart")


def remove_from_cart(request, pk):
    """
    Remove an item from the shopping cart.
    POST only for safety.
    """
    if not request.library_settings.is_shop_open:
        messages.info(request, _("The seed shop is currently closed."))
        return redirect("index")

    customer = utils.get_or_create_customer_from_session(request)
    if not customer:
        return redirect("create-customer")

    if request.method != "POST":
        return redirect("shopping-cart")

    plant = utils.single_plant(pk, request)
    if not plant:
        messages.error(request, _("Plant not found."))
        return redirect("shopping-cart")

    utils.remove_from_cart(request, plant)
    messages.success(
        request, _("%(plant)s removed from cart.") % {"plant": plant.latin_name}
    )

    return redirect("shopping-cart")


def checkout(request):
    """
    Display checkout form for reviewing order and adding donation.
    GET: Display checkout review page
    POST: Process order creation
    """
    if not request.library_settings.is_accepting_donations:
        messages.info(request, _("Donations are currently not accepted."))
        return redirect("shopping-cart")

    customer = utils.get_or_create_customer_from_session(request)
    if not customer:
        return redirect("create-customer")

    cart_items = utils.get_cart_items(request)
    if not cart_items.exists():
        messages.warning(request, _("Your cart is empty. Add seeds before checkout."))
        return redirect("shopping-cart")

    if request.method == "POST":
        raw_donation = request.POST.get("donation_amount", "0").strip()
        donation_amount = Decimal("0.00")
        if raw_donation:
            try:
                parsed_amount = Decimal(raw_donation.replace(",", "."))
            except (InvalidOperation, ValueError):
                messages.error(request, _("Enter a valid donation amount."))
                return redirect("checkout")
            if not parsed_amount.is_finite():
                messages.error(request, _("Enter a valid donation amount."))
                return redirect("checkout")
            if parsed_amount < 0:
                messages.error(request, _("Donation amount cannot be negative."))
                return redirect("checkout")
            if parsed_amount > Decimal("99999"):
                messages.error(request, _("Donation amount is too large."))
                return redirect("checkout")
            if parsed_amount != parsed_amount.to_integral_value():
                messages.error(request, _("Please enter a whole dollar amount."))
                return redirect("checkout")
            donation_amount = parsed_amount.quantize(Decimal("0.01"))
        if donation_amount is not None and donation_amount > 0:
            if donation_amount < _get_min_donation_amount():
                messages.error(
                    request,
                    _("The minimum donation is $%(amount)s.")
                    % {"amount": _get_min_donation_amount()},
                )
                return redirect("checkout")
            if not settings.STRIPE_SECRET_KEY or stripe is None:
                messages.error(
                    request,
                    _(
                        "The order can be submitted, but donation checkout is unavailable."
                    ),
                )
                donation_amount = Decimal("0.00")

        customer_note = request.POST.get("customer_note", "").strip()

        order = utils.create_order_from_cart(
            request,
            customer_note=customer_note,
        )

        if order:
            if donation_amount and donation_amount > 0:
                donation = models.Donation.objects.create(
                    order=order,
                    amount=donation_amount,
                    currency=settings.STRIPE_DONATION_CURRENCY,
                    status=models.Donation.STATUS_PENDING,
                    donor_email=customer.safe_email,
                    donor_name=f"{customer.first_name} {customer.last_name}".strip(),
                    donor_address=", ".join(
                        part
                        for part in (
                            customer.address,
                            customer.city,
                            customer.province,
                            customer.postal_code,
                        )
                        if part
                    ),
                )
                stripe.api_key = settings.STRIPE_SECRET_KEY
                order_confirmation_url = request.build_absolute_uri(
                    reverse("order-confirmation", kwargs={"pk": order.id})
                )
                try:
                    session = stripe.checkout.Session.create(
                        mode="payment",
                        line_items=[
                            {
                                "price_data": {
                                    "currency": settings.STRIPE_DONATION_CURRENCY,
                                    "unit_amount": int(donation_amount * 100),
                                    "product_data": {
                                        "name": _("Optional donation with seed order")
                                    },
                                },
                                "quantity": 1,
                            }
                        ],
                        customer_email=customer.safe_email,
                        success_url=f"{order_confirmation_url}?donation=success",
                        cancel_url=f"{order_confirmation_url}?donation=cancelled",
                        client_reference_id=str(order.id),
                        metadata={
                            "donation_id": str(donation.id),
                            "order_id": str(order.id),
                            "is_recurring": "false",
                        },
                    )
                    donation.stripe_checkout_session_id = session.id
                    donation.save(
                        update_fields=["stripe_checkout_session_id", "modified"]
                    )
                    return redirect(session.url, permanent=False)
                except Exception:
                    logger.exception(
                        "Stripe Checkout session creation failed for seed order %s "
                        "and donation %s",
                        order.id,
                        donation.id,
                    )
                    donation.status = models.Donation.STATUS_FAILED
                    donation.save(update_fields=["status", "modified"])
                    messages.warning(
                        request,
                        _(
                            "Your seed order was submitted, but the donation payment could not be started."
                        ),
                    )
            messages.success(
                request,
                _("Order created successfully! Order #%(order_id)d")
                % {"order_id": order.id},
            )
            return redirect("order-confirmation", pk=order.id)
        else:
            messages.error(request, _("Could not create order. Please try again."))

    item_count = utils.get_cart_total(request)
    context = {
        "customer": customer,
        "cart_items": cart_items,
        "item_count": item_count,
    }
    return render(request, "project/checkout.html", context)


def _parse_donation_amount(raw_amount):
    normalized = (raw_amount or "").strip().replace(",", ".")
    if not normalized:
        return None

    try:
        amount = Decimal(normalized)
    except (InvalidOperation, ValueError):
        return None

    if not amount.is_finite() or amount <= 0:
        return None

    return amount


def _get_min_donation_amount():
    raw_min = getattr(settings, "STRIPE_DONATION_MIN_AMOUNT", Decimal("1.00"))
    try:
        return Decimal(str(raw_min)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal("1.00")


def _amount_from_minor_units(minor_units):
    if minor_units is None:
        return Decimal("0.00")
    return (Decimal(minor_units) / Decimal("100")).quantize(Decimal("0.01"))


def _format_donor_address(address):
    if not isinstance(address, dict):
        return ""
    return ", ".join(
        str(part).strip()
        for part in (
            address.get("line1"),
            address.get("line2"),
            address.get("city"),
            address.get("state"),
            address.get("postal_code"),
            address.get("country"),
        )
        if part and str(part).strip()
    )


def _is_true(value):
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _upsert_donation_from_checkout_session(session):
    amount = _amount_from_minor_units(session.get("amount_total"))
    metadata = session.get("metadata") or {}
    customer_details = session.get("customer_details") or {}
    address = customer_details.get("address") or {}
    order = None
    donation = None
    donation_id = metadata.get("donation_id")
    if donation_id:
        donation = (
            models.Donation.objects.filter(pk=donation_id)
            .select_related("order", "order__customer")
            .first()
        )
    if donation:
        order = donation.order

    if donation is None:
        donation, _ = models.Donation.objects.get_or_create(
            stripe_checkout_session_id=session.get("id", ""),
            defaults={
                "amount": amount,
                "currency": (
                    session.get("currency") or settings.STRIPE_DONATION_CURRENCY
                ),
                "status": models.Donation.STATUS_PENDING,
                "is_recurring": session.get("mode") == "subscription"
                or _is_true(metadata.get("is_recurring")),
                "stripe_payment_intent_id": session.get("payment_intent") or "",
                "stripe_subscription_id": session.get("subscription") or "",
                "stripe_customer_id": session.get("customer") or "",
                "donor_email": customer_details.get("email", ""),
                "donor_name": customer_details.get("name", ""),
                "donor_address": _format_donor_address(address),
                "metadata": metadata,
            },
        )

    payment_succeeded = session.get("payment_status", "paid") == "paid"
    donation.stripe_checkout_session_id = session.get("id", "")
    donation.amount = amount
    donation.currency = session.get("currency") or settings.STRIPE_DONATION_CURRENCY
    donation.status = (
        models.Donation.STATUS_SUCCEEDED
        if payment_succeeded
        else models.Donation.STATUS_PENDING
    )
    donation.is_recurring = session.get("mode") == "subscription" or _is_true(
        metadata.get("is_recurring")
    )
    donation.stripe_payment_intent_id = session.get("payment_intent") or ""
    donation.stripe_subscription_id = session.get("subscription") or ""
    donation.stripe_customer_id = session.get("customer") or ""
    if order:
        customer = order.customer
        donation.donor_email = customer.safe_email
        donation.donor_name = f"{customer.first_name} {customer.last_name}".strip()
        donation.donor_address = ", ".join(
            part
            for part in (
                customer.address,
                customer.city,
                customer.province,
                customer.postal_code,
            )
            if part
        )
    else:
        donation.donor_email = customer_details.get("email", "")
        donation.donor_name = customer_details.get("name", "")
        donation.donor_address = _format_donor_address(address)
    donation.metadata = metadata
    if payment_succeeded:
        donation.paid_at = donation.paid_at or timezone.now()
    donation.save()
    if order and payment_succeeded:
        order.donation_amount = amount
        order.save(update_fields=["donation_amount"])
    return donation


def _upsert_donation_from_invoice(invoice, status):
    amount = _amount_from_minor_units(
        invoice.get("amount_paid") or invoice.get("amount_due")
    )
    invoice_id = invoice.get("id") or ""
    if not invoice_id:
        return

    subscription_id = invoice.get("subscription") or ""
    prior_donation = (
        models.Donation.objects.filter(stripe_subscription_id=subscription_id)
        .exclude(donor_email="")
        .first()
        if subscription_id
        else None
    )
    customer_address = invoice.get("customer_address") or {}

    donation, _ = models.Donation.objects.get_or_create(
        stripe_invoice_id=invoice_id,
        defaults={
            "amount": amount,
            "currency": (invoice.get("currency") or settings.STRIPE_DONATION_CURRENCY),
            "status": status,
            "is_recurring": bool(invoice.get("subscription")),
            "stripe_subscription_id": invoice.get("subscription") or "",
            "stripe_customer_id": invoice.get("customer") or "",
            "stripe_payment_intent_id": invoice.get("payment_intent") or "",
            "donor_email": invoice.get("customer_email")
            or (prior_donation.donor_email if prior_donation else ""),
            "donor_name": invoice.get("customer_name")
            or (prior_donation.donor_name if prior_donation else ""),
            "donor_address": _format_donor_address(customer_address)
            or (prior_donation.donor_address if prior_donation else ""),
            "paid_at": (
                timezone.now() if status == models.Donation.STATUS_SUCCEEDED else None
            ),
            "metadata": {"billing_reason": invoice.get("billing_reason", "")},
        },
    )

    donation.amount = amount
    donation.currency = invoice.get("currency") or settings.STRIPE_DONATION_CURRENCY
    donation.status = status
    donation.is_recurring = bool(invoice.get("subscription"))
    donation.stripe_subscription_id = invoice.get("subscription") or ""
    donation.stripe_customer_id = invoice.get("customer") or ""
    donation.stripe_payment_intent_id = invoice.get("payment_intent") or ""
    donation.donor_email = invoice.get("customer_email") or donation.donor_email
    donation.donor_name = invoice.get("customer_name") or donation.donor_name
    donation.donor_address = (
        _format_donor_address(customer_address) or donation.donor_address
    )
    donation.metadata = {"billing_reason": invoice.get("billing_reason", "")}
    if status == models.Donation.STATUS_SUCCEEDED:
        donation.paid_at = donation.paid_at or timezone.now()
    donation.save()


def _process_donation_webhook_event(event):
    event_type = event.get("type", "")
    data_object = (event.get("data") or {}).get("object") or {}

    if event_type == "checkout.session.completed":
        _upsert_donation_from_checkout_session(data_object)
    elif event_type == "invoice.paid":
        _upsert_donation_from_invoice(data_object, models.Donation.STATUS_SUCCEEDED)
    elif event_type == "invoice.payment_failed":
        _upsert_donation_from_invoice(data_object, models.Donation.STATUS_FAILED)


@csrf_exempt
def stripe_webhook(request):
    if request.method != "POST":
        return HttpResponse(status=405)

    if stripe is None:
        return HttpResponse(status=503)

    payload = request.body
    signature = request.headers.get("stripe-signature", "")
    webhook_secret = settings.STRIPE_WEBHOOK_SECRET
    if not webhook_secret:
        return HttpResponse(status=503)

    try:
        event = stripe.Webhook.construct_event(payload, signature, webhook_secret)
    except Exception:
        return HttpResponse(status=400)

    if hasattr(event, "to_dict"):
        event = event.to_dict()
    event = json.loads(json.dumps(event, cls=DjangoJSONEncoder))

    try:
        webhook_event, created = models.StripeWebhookEvent.objects.get_or_create(
            stripe_event_id=event.get("id", ""),
            defaults={
                "event_type": event.get("type", ""),
                "livemode": bool(event.get("livemode", False)),
                "payload": event,
            },
        )
    except DbIntegrityError:
        return HttpResponse(status=200)

    if not created and not webhook_event.processing_error:
        return HttpResponse(status=200)

    try:
        _process_donation_webhook_event(event)
        event_data = (event.get("data") or {}).get("object") or {}
        if event.get("type") == "checkout.session.completed" and event_data.get(
            "mode"
        ) in {"payment", "subscription"}:
            donation = models.Donation.objects.filter(
                stripe_checkout_session_id=event_data.get("id", ""),
                status=models.Donation.STATUS_SUCCEEDED,
            ).first()
            if donation:
                if donation.order_id:
                    from project.tasks import send_donation_thank_you_task

                    send_donation_thank_you_task.delay(donation.order_id, donation.id)
                else:
                    send_donation_receipt_task.delay(donation.id)
        if webhook_event.processing_error:
            webhook_event.processing_error = ""
            webhook_event.save(update_fields=["processing_error", "modified"])
    except Exception as exc:
        webhook_event.processing_error = str(exc)
        webhook_event.save(update_fields=["processing_error", "modified"])
        return HttpResponse(status=500)

    return HttpResponse(status=200)


def donation_page(request):
    if not request.library_settings.is_accepting_donations:
        messages.info(request, _("Donations are currently not being accepted."))
        return redirect("index")
    min_amount = _get_min_donation_amount()
    context = {
        "preset_amounts": (5, 10, 20, 50, 100),
        "min_whole_amount": max(
            1, min_amount.to_integral_value(rounding=ROUND_CEILING)
        ),
        "stripe_publishable_key": settings.STRIPE_PUBLISHABLE_KEY,
    }
    return render(request, "project/donations.html", context)


def create_donation_checkout_session(request):
    if request.method != "POST":
        return redirect("donation-page")

    if stripe is None:
        messages.error(
            request,
            _("Donation system is currently unavailable. Please try again later."),
        )
        return redirect("donation-page")

    amount = _parse_donation_amount(request.POST.get("donation_amount"))
    min_amount = _get_min_donation_amount()
    if amount is not None and amount != amount.to_integral_value():
        messages.error(request, _("Please enter a whole dollar amount."))
        return redirect("donation-page")
    if amount is None or amount < min_amount:
        messages.error(
            request,
            _("Please enter a valid donation amount of at least $%(amount)s.")
            % {"amount": min_amount},
        )
        return redirect("donation-page")

    if not settings.STRIPE_SECRET_KEY or not settings.STRIPE_PUBLISHABLE_KEY:
        messages.error(
            request,
            _("Donations are temporarily unavailable. Stripe keys are not configured."),
        )
        return redirect("donation-page")

    is_recurring = request.POST.get("is_recurring") == "on"
    stripe.api_key = settings.STRIPE_SECRET_KEY

    donation_name = (
        _("Monthly Donation - Ottawa Wildflower Seed Library")
        if is_recurring
        else _("One-time Donation - Ottawa Wildflower Seed Library")
    )

    line_item = {
        "price_data": {
            "currency": settings.STRIPE_DONATION_CURRENCY,
            "unit_amount": int(amount * 100),
            "product_data": {
                "name": donation_name,
            },
        },
        "quantity": 1,
    }

    if is_recurring:
        line_item["price_data"]["recurring"] = {"interval": "month"}

    try:
        session = stripe.checkout.Session.create(
            mode="subscription" if is_recurring else "payment",
            line_items=[line_item],
            billing_address_collection="required",
            success_url=request.build_absolute_uri(reverse("donation-success")),
            cancel_url=request.build_absolute_uri(reverse("donation-cancel")),
            metadata={
                "is_recurring": str(is_recurring).lower(),
                "donation_amount": str(amount),
            },
        )
    except Exception:
        messages.error(
            request,
            _("We could not start Stripe checkout. Please try again in a moment."),
        )
        return redirect("donation-page")

    return redirect(session.url, permanent=False)


def donation_success(request):
    return render(request, "project/donation-success.html")


def donation_cancel(request):
    return render(request, "project/donation-cancel.html")


def order_confirmation(request, pk):
    """
    Display order confirmation and summary.
    Shows order details, items, and donation amount.
    """
    if not request.library_settings.is_shop_open:
        messages.info(request, _("The seed shop is currently closed."))
        return redirect("index")

    try:
        order = models.Order.objects.get(id=pk)
    except models.Order.DoesNotExist:
        messages.error(request, _("Order not found."))
        return redirect("shopping-cart")

    # Verify customer match (security check)
    customer = utils.get_or_create_customer_from_session(request)
    customer_ids = (
        [customer.id, *request.session.get("previous_customer_ids", [])]
        if customer
        else []
    )
    if customer and order.customer_id not in customer_ids:
        messages.error(request, _("You do not have permission to view this order."))
        return redirect("shopping-cart")

    order_items = order.items.all().select_related("plant_profile")

    context = {
        "order": order,
        "order_items": order_items,
    }
    return render(request, "project/order-confirmation.html", context)


@group_required("Library Manager")
def admin_order_seed_application_page(request):
    """Dsisplay the use or application for seed ordering used to populate the selection options in the order seed application form."""

    # Get all orders grouped by application and count the number of orders for each application.  Orders has a foreing key for customer which has a foreign key for application.  We want to count the number of orders for each application.  We can do this by using the values() method to group by application and then use annotate() to count the number of orders for each application.

    # we need also to get the seed application even if there are no orders for that application.  We can do this by using the values() method to group by application and then use annotate() to count the number of orders for each application.  We can then use the union() method to combine the two querysets.

    application_orders_breakdown = (
        models.OrderSeedApplication.objects.annotate(
            orders_count=Count("customers__orders")
        )
        .values(
            "orders_count",
            "seed_application",
            "priority",
            "has_max_items",
            "id",
        )
        .order_by("priority")
    )

    context = {
        "object_list": application_orders_breakdown,
        "title": _("Seed Order Application"),
        "url_name": "admin-order-seed-application-page",
    }

    if request.method == "POST":
        form = forms.AdminOrderSeedApplicationForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(
                request, _("Seed order application submitted successfully.")
            )
            return redirect("plant-catalogue")
        else:
            messages.error(request, _("Please correct the errors below."))
    else:
        form = forms.AdminOrderSeedApplicationForm()

    context["form"] = form
    return render(
        request, "project/admin/admin-order-seed-application-page.html", context
    )


@group_required("Library Manager")
def admin_order_seed_application_add(request):
    context = {
        "title": _("Register New Seed Order Application"),
        "url_name": "admin-order-seed-application-page",
    }
    if request.method == "POST":
        form = forms.AdminOrderSeedApplicationForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.OrderSeedApplication = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Seed Order Application %(application)s exists already.")
                    % {"application": obj.use_or_application},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Seed Order Application not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminOrderSeedApplicationForm()

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_order_seed_application_update(request, pk):
    """Update an existing seed order application used to populate the selection options in the order seed application form."""
    obj = models.OrderSeedApplication.objects.get(id=pk)
    form = forms.AdminOrderSeedApplicationForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminOrderSeedApplicationForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            messages.success(request, _("Seed order application updated successfully."))
            return redirect("admin-order-seed-application-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Update Seed Order Application"),
            "url_name": "admin-order-seed-application-page",
        },
    )


@group_required("Library Manager")
def admin_order_seed_application_delete(request, pk):
    """Delete an existing seed order application used to populate the selection options in the order seed application form."""
    obj: models.OrderSeedApplication = models.OrderSeedApplication.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.use_or_application)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-order-seed-application-page")
    context = {"object": obj, "back": "admin-order-seed-application-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_narrative_type_page(request):
    obj = models.NarrativeType.objects.annotate(
        plant_narrative_count=Count("plantnarrative")
    ).order_by("narrative_type")
    context = {
        "title": _("Narrative Types"),
        "object_list": obj,
        "url_name": "admin-narrative-type-page",
    }
    return render(request, "project/admin/admin-narrative-type-page.html", context)


@group_required("Library Manager")
def admin_narrative_type_add(request):
    context = {
        "title": _("Register New Narrative Type"),
        "url_name": "admin-narrative-type-page",
    }
    if request.method == "POST":
        form = forms.AdminPlantNarrativeTypeForm(request.POST)
        if form.is_valid():
            context["form"] = form
            obj: models.NarrativeType = form.save(commit=False)
            try:
                form.save()
            except IntegrityError:
                messages.error(
                    request,
                    _("Narrative Type %(narrative_type)s exists already.")
                    % {"narrative_type": obj.narrative_type},
                )
                return render(
                    request,
                    "project/simple-form.html",
                    context,
                )
        else:
            messages.error(request, _("Narrative Type not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminPlantNarrativeTypeForm()

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_narrative_type_update(request, pk):
    obj = models.NarrativeType.objects.get(id=pk)
    form = forms.AdminPlantNarrativeTypeForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminPlantNarrativeTypeForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            messages.success(request, _("Narrative type updated successfully."))
            return redirect("admin-narrative-type-page")

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Update Narrative Type"),
            "url_name": "admin-narrative-type-page",
        },
    )


@group_required("Library Manager")
def admin_narrative_type_delete(request, pk):
    obj: models.NarrativeType = models.NarrativeType.objects.get(id=pk)
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.narrative_type)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-narrative-type-page")
    context = {"object": obj, "back": "admin-narrative-type-page"}
    return render(request, "core/delete-object.html", context)


@group_required("Library Manager")
def admin_plant_narrative_page(request, pk):
    plant = models.PlantProfile.objects.get(id=pk)
    obj = models.PlantNarrative.objects.filter(plant_profile=plant).order_by(
        "narrative_type__narrative_type"
    )
    plant_profile_url = reverse("plant-profile-page", kwargs={"pk": plant.pk})
    ahref = format_html('<a href="{}">{}</a>', plant_profile_url, plant.latin_name)
    context = {
        "title": format_html(_("Plant Narratives for {}"), ahref),
        "object_list": obj,
        "url_name": "admin-plant-narrative-page",
        "plant": plant,
    }
    return render(request, "project/admin/admin-plant-narrative-page.html", context)


@group_required("Library Manager")
def admin_plant_narrative_add(request, pk):
    plant = models.PlantProfile.objects.get(id=pk)
    context = {
        "title": _("Add Plant Narrative for %(latin_name)s")
        % {"latin_name": plant.latin_name},
        "url_name": "admin-plant-narrative-page",
        "url_plant_profile": reverse("plant-profile-page", kwargs={"pk": plant.pk}),
        "url_item": plant.pk,
        "plant": plant,
    }
    if request.method == "POST":
        form = forms.AdminPlantNarrativeForm(
            request.POST, initial={"plant_profile": plant}
        )
        if form.is_valid():
            context["form"] = form
            obj: models.PlantNarrative = form.save(commit=False)
            obj.plant_profile = plant
            try:
                obj.save()
            except IntegrityError:
                messages.error(
                    request,
                    _(
                        "A narrative of type <em>%(narrative_type)s</em> already exists for this plant profile. Please update the existing narrative instead.  If you want to add a new narrative, please select a different narrative type."
                    )
                    % {
                        "narrative_type": obj.narrative_type,
                    },
                )
                return render(
                    request,
                    "project/admin/admin-plant-narrative-page.html",
                    context,
                )
        else:
            messages.error(request, _("Plant narrative not valid."))
            context["form"] = form
    else:
        context["form"] = forms.AdminPlantNarrativeForm(
            initial={"plant_profile": plant}
        )

    return render(request, "project/simple-form.html", context)


@group_required("Library Manager")
def admin_plant_narrative_update(request, pk):
    obj = models.PlantNarrative.objects.get(id=pk)
    plant = obj.plant_profile
    form = forms.AdminPlantNarrativeForm(instance=obj)

    if request.method == "POST":
        form = forms.AdminPlantNarrativeForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            messages.success(request, _("Plant narrative updated successfully."))
            return redirect("admin-plant-narrative-page", pk=plant.pk)

    return render(
        request,
        "project/simple-form.html",
        {
            "form": form,
            "title": _("Update Plant Narrative for %(latin_name)s")
            % {"latin_name": plant.latin_name},
            "url_name": "admin-plant-narrative-page",
            "url_item": plant.pk,
        },
    )


@group_required("Library Manager")
def admin_plant_narrative_delete(request, pk):
    obj: models.PlantNarrative = models.PlantNarrative.objects.get(id=pk)
    plant = obj.plant_profile
    if request.method == "POST":
        try:
            obj.delete()
        except RestrictedError as e:
            msg = e.args[0].split(":")[0] + " : "
            fkeys = []
            for fk in e.restricted_objects:
                fkeys.append(fk.narrative_type)
            msg = msg + ", ".join(fkeys)
            messages.warning(request, msg)
        return redirect("admin-plant-narrative-page", pk=plant.pk)
    context = {
        "object": obj,
        "back": "admin-plant-narrative-page",
        "pk": plant.pk,
    }
    return render(request, "core/delete-object.html", context)


def _queue_order_shipped_notification(pk):
    try:
        send_order_shipped_task.delay(pk)
    except (OperationalError, OSError):
        logger.exception("Could not queue shipping notification for order %s", pk)
        return False
    return True


@group_required("Shop Manager")
@require_POST
def admin_order_confirm_shipped(request, pk):
    """Mark a completed order shipped and queue its notification after commit."""
    get_object_or_404(models.Order, pk=pk)
    with transaction.atomic():
        updated = models.Order.objects.filter(pk=pk, status="completed").update(
            status="shipped"
        )
        if not updated:
            messages.warning(
                request,
                _("Order cannot be marked as shipped because it is not completed."),
            )
        else:

            def queue_notification():
                if not _queue_order_shipped_notification(pk):
                    messages.error(
                        request,
                        _(
                            "Order marked as shipped, but the shipping notification "
                            "could not be queued. Please notify the customer manually."
                        ),
                    )
                else:
                    messages.success(
                        request,
                        _("Order marked as shipped and shipping notification queued."),
                    )

            transaction.on_commit(queue_notification)
    return redirect("admin-order-management-page")


@group_required("Shop Manager")
@require_http_methods(["GET", "POST"])
def admin_orders_confirm_shipped(request):
    """Confirm and ship all currently completed orders."""
    completed_orders = models.Order.objects.filter(status="completed")
    if request.method == "GET":
        return render(
            request,
            "project/admin/admin-orders-confirm-shipped.html",
            {"completed_count": completed_orders.count()},
        )

    with transaction.atomic():
        shipped_ids = []
        order_ids = list(completed_orders.order_by("pk").values_list("pk", flat=True))
        for pk in order_ids:
            if models.Order.objects.filter(pk=pk, status="completed").update(
                status="shipped"
            ):
                shipped_ids.append(pk)

        if shipped_ids:

            def queue_notifications():
                failed_ids = [
                    pk
                    for pk in shipped_ids
                    if not _queue_order_shipped_notification(pk)
                ]
                messages.success(
                    request,
                    _(
                        "Orders marked as shipped: %(count)s. Shipping notifications queued: %(queued)s."
                    )
                    % {
                        "count": len(shipped_ids),
                        "queued": len(shipped_ids) - len(failed_ids),
                    },
                )
                if failed_ids:
                    messages.error(
                        request,
                        _(
                            "Shipping notifications could not be queued for orders: %(orders)s. Please notify these customers manually."
                        )
                        % {"orders": ", ".join(map(str, failed_ids))},
                    )

            transaction.on_commit(queue_notifications)
        else:
            messages.warning(request, _("There are no completed orders to ship."))

    return redirect("admin-order-management-page")


@group_required("Shop Manager")
@require_POST
def admin_order_cancel(request, pk):
    """Cancel an order unless it has already shipped."""
    order = get_object_or_404(models.Order, pk=pk)
    updated = models.Order.objects.filter(
        pk=pk, status__in=("processing", "completed")
    ).update(status="cancelled")

    if updated:
        messages.success(request, _("Order cancelled."))
    else:
        order.refresh_from_db(fields=["status"])
        if order.status == "shipped":
            messages.warning(request, _("Shipped orders cannot be cancelled."))
        else:
            messages.warning(request, _("Order cannot be cancelled."))

    return redirect("admin-order-management-page")


@group_required("Shop Manager")
def admin_order_management_page(request):
    """Display orders placed by customers for management purposes. Includes pagination and order status filtering."""
    orders = (
        models.Order.objects.select_related("customer__application")
        .prefetch_related("items__plant_profile")
        .annotate(
            orderitem_count=Count("items", distinct=True),
            total_seed_quantity=Sum("items__quantity"),
        )
        .order_by("id")
    )

    sanitized_params = filters.order_filter_params_with_defaults(request.GET)
    pdf_status = sanitized_params.get("pdf_status")
    if pdf_status == "printed":
        orders = orders.filter(pdf_generated_at__isnull=False)
    elif pdf_status == "not_printed":
        orders = orders.filter(pdf_generated_at__isnull=True)

    order_filter = filters.OrderFilter(sanitized_params, queryset=orders)
    try:
        order_filter.validate_order_seed_application()
    except ValueError:
        return HttpResponseBadRequest(_("Invalid order seed application."))
    filtered_orders = (
        order_filter.qs.none()
        if "order_id" in order_filter.form.errors
        else order_filter.qs
    )

    order_count = filtered_orders.count()
    order_status_choices = models.Order.ORDER_STATUS_CHOICES
    seed_application = models.OrderSeedApplication.objects.all()

    # Preserve active filter query parameters in pagination links.
    query_params = sanitized_params.copy()
    query_params.pop("page", None)
    query_string = query_params.urlencode()

    # Pagination
    paginator = Paginator(filtered_orders, 20)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    context = {
        "title": _("Order Management"),
        "page_obj": page_obj,
        "order_filter": order_filter,
        "order_status_choices": order_status_choices,
        "query_string": query_string,
        "url_name": "admin-order-management-page",
        "order_count": order_count,
        "seed_application": seed_application,
        "filter_params": sanitized_params,
    }
    return render(request, "project/admin/admin-order-management-page.html", context)


def _paid_donations_for_report(request):
    donations = (
        models.Donation.objects.filter(status=models.Donation.STATUS_SUCCEEDED)
        .exclude(is_recurring=True, stripe_checkout_session_id__gt="")
        .order_by("-paid_at", "-created")
    )
    date_from = request.GET.get("date_from", "")
    date_to = request.GET.get("date_to", "")
    parsed_from = parse_date(date_from) if date_from else None
    parsed_to = parse_date(date_to) if date_to else None
    if parsed_from:
        donations = donations.filter(paid_at__date__gte=parsed_from)
    if parsed_to:
        donations = donations.filter(paid_at__date__lte=parsed_to)
    return donations, date_from, date_to


@group_required(["Shop Manager", "Data Analyst"])
def admin_donation_report_page(request):
    donations, date_from, date_to = _paid_donations_for_report(request)
    return render(
        request,
        "project/admin/admin-donation-report.html",
        {
            "title": _("Donor Thank-You Report"),
            "donations": donations,
            "date_from": date_from,
            "date_to": date_to,
            "query_string": request.GET.urlencode(),
        },
    )


@group_required("Shop Manager")
def admin_donation_report_csv(request):
    donations, _, _ = _paid_donations_for_report(request)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        'attachment; filename="donor-thank-you-report.csv"'
    )
    writer = csv.writer(response)
    writer.writerow(["Full name", "Donation amount", "Email", "Donation date"])
    for donation in donations:
        writer.writerow(
            [
                donation.donor_name,
                donation.amount,
                donation.donor_email,
                donation.paid_at,
            ]
        )
    return response


@group_required(["Shop Manager", "Data Analyst"])
def admin_customers_in_touch_page(request):
    """Display customers who wants to stay in touch."""
    customers = models.Customer.objects.filter(staying_in_touch=True).order_by(
        "last_name", "first_name"
    )

    # Pagination
    paginator = Paginator(customers, 20)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    context = {
        "title": _("Customers In Touch"),
        "page_obj": page_obj,
        "url_name": "admin-customers-in-touch-page",
    }
    return render(request, "project/admin/admin-customers-in-touch-page.html", context)


@group_required("Shop Manager")
def admin_order_filtered_to_pdf(request):
    """Queue generation of filtered-orders PDF and return to order management page."""
    filter_params = filters.order_filter_params_with_defaults(request.GET)
    order_filter = filters.OrderFilter(
        filter_params, queryset=models.Order.objects.all()
    )
    try:
        order_filter.validate_order_seed_application()
    except ValueError:
        return HttpResponseBadRequest(_("Invalid order seed application."))
    try:
        order_filter.validate_order_number()
    except ValueError:
        return HttpResponseBadRequest(order_filter.form.errors["order_id"][0])
    task = generate_filtered_orders_pdf_task.delay(
        filter_params=filter_params.dict(),
        generated_by_user_id=request.user.id,
    )
    download_url = reverse(
        "admin-order-filtered-pdf-download", kwargs={"task_id": task.id}
    )
    messages.info(
        request,
        format_html(
            '{} <a href="{}">{}</a>',
            _("Filtered-orders PDF generation started."),
            download_url,
            _("Download when ready"),
        ),
    )
    return redirect("admin-order-management-page")


@group_required("Shop Manager")
def admin_order_filtered_pdf_download(request, task_id):
    """Download a generated filtered-orders PDF when the Celery task is complete."""
    task_result = AsyncResult(task_id)

    if not task_result.ready():
        messages.info(request, _("Filtered-orders PDF is still generating."))
        return redirect("admin-order-management-page")

    if task_result.failed():
        messages.error(request, _("Could not generate PDF."))
        return redirect("admin-order-management-page")

    file_path = task_result.result
    if not file_path or not default_storage.exists(file_path):
        messages.error(request, _("Generated PDF file is no longer available."))
        return redirect("admin-order-management-page")

    response = FileResponse(
        default_storage.open(file_path, "rb"), content_type="application/pdf"
    )
    response["Content-Disposition"] = 'inline; filename="Filtered_Orders.pdf"'
    return response


@group_required("Shop Manager")
def admin_order_list_generated_pdfs(request):
    """Display a list of generated filtered-orders PDFs for download."""
    generated_pdfs = utils.get_generated_filtered_orders_pdfs()
    context = {
        "title": _("Generated Filtered Orders PDFs"),
        "generated_pdfs": generated_pdfs,
        "retention_days": get_orders_pdf_retention_days(),
        "url_name": "admin-order-list-generated-pdfs",
    }
    return render(
        request, "project/admin/admin-order-list-generated-pdfs.html", context
    )


@group_required("Shop Manager")
def admin_order_detail_page(request, pk):
    """Display detailed information about a specific order for management purposes."""
    try:
        order = (
            models.Order.objects.select_related("customer")
            .prefetch_related("items__plant_profile")
            .get(id=pk)
        )
    except models.Order.DoesNotExist:
        messages.error(request, _("Order not found."))
        return redirect("admin-order-management-page")

    context = {
        "title": _("Order #%(order_id)d") % {"order_id": order.id},
        "order": order,
        "order_items": order.items.all().order_by("plant_profile__english_name"),
        "url_name": "admin-order-management-page",
    }
    return render(request, "project/admin/admin-order-detail-page.html", context)


def _resolve_admin_order_detail_redirect(scanned_value: str):
    scanned_value = scanned_value.strip()
    if not scanned_value:
        return None

    if scanned_value.isdigit():
        return reverse("admin-order-detail-page", kwargs={"pk": scanned_value})

    parsed_url = urlparse(scanned_value)
    scanned_path = parsed_url.path or scanned_value
    match = re.search(r"/admin-order-detail-page/(?P<pk>\d+)/?$", scanned_path)
    if match:
        return reverse("admin-order-detail-page", kwargs={"pk": match.group("pk")})

    return None


def _extract_order_id_from_scan_value(scanned_value: str) -> int | None:
    scanned_value = scanned_value.strip()
    if not scanned_value:
        return None

    if scanned_value.isdigit():
        return int(scanned_value)

    redirect_path = _resolve_admin_order_detail_redirect(scanned_value)
    if not redirect_path:
        return None

    match = re.search(r"/admin-order-detail-page/(?P<pk>\d+)/?$", redirect_path)
    if not match:
        return None
    return int(match.group("pk"))


def _parse_scanned_order_payload(raw_payload: str) -> tuple[list[int], list[str]]:
    order_ids: list[int] = []
    invalid_entries: list[str] = []
    seen_ids: set[int] = set()

    for raw_line in raw_payload.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        candidates = [line]
        candidates.extend(part for part in re.split(r"[\s,;\t]+", line) if part)

        extracted_id = None
        for candidate in candidates:
            extracted_id = _extract_order_id_from_scan_value(candidate)
            if extracted_id is not None:
                break

        if extracted_id is None:
            invalid_entries.append(line)
            continue

        if extracted_id not in seen_ids:
            seen_ids.add(extracted_id)
            order_ids.append(extracted_id)

    return order_ids, invalid_entries


def _build_order_scan_import_preview(raw_payload: str, source_filename: str):
    parsed_order_ids, invalid_entries = _parse_scanned_order_payload(raw_payload)
    order_rows = models.Order.objects.filter(id__in=parsed_order_ids).values(
        "id", "status"
    )
    statuses_by_id = {row["id"]: row["status"] for row in order_rows}

    closable_order_ids: list[int] = []
    already_closed_order_ids: list[int] = []
    skipped_order_ids: list[int] = []
    missing_order_ids: list[int] = []

    for order_id in parsed_order_ids:
        status = statuses_by_id.get(order_id)
        if status is None:
            missing_order_ids.append(order_id)
        elif status == "processing":
            closable_order_ids.append(order_id)
        elif status in ("completed", "shipped"):
            already_closed_order_ids.append(order_id)
        else:
            skipped_order_ids.append(order_id)

    return {
        "source_filename": source_filename,
        "raw_payload": raw_payload,
        "parsed_order_ids": parsed_order_ids,
        "invalid_entries": invalid_entries,
        "closable_order_ids": closable_order_ids,
        "already_closed_order_ids": already_closed_order_ids,
        "skipped_order_ids": skipped_order_ids,
        "missing_order_ids": missing_order_ids,
    }


@group_required("Shop Manager")
def admin_order_barcode_scan_page(request):
    """Display a scan page that redirects a scanned order barcode to its detail page."""
    if request.method == "POST":
        scanned_value = request.POST.get("barcode_value", "")
        redirect_url = _resolve_admin_order_detail_redirect(scanned_value)
        if redirect_url:
            return redirect(redirect_url)

        messages.error(request, _("Could not recognize that order barcode."))
        return redirect("admin-order-barcode-scan-page")

    context = {
        "title": _("Order Barcode Scan"),
        "url_name": "admin-order-barcode-scan-page",
    }
    return render(request, "project/admin/admin-order-barcode-scan-page.html", context)


@group_required("Shop Manager")
def admin_order_scan_import_page(request):
    """Import scanner-exported values, preview effects, and bulk-close processing orders."""
    form = forms.AdminOrderScanImportForm()
    preview = None
    signed_preview_payload = ""

    if request.method == "POST":
        action = request.POST.get("action", "preview")

        if action == "confirm":
            signed_preview_payload = request.POST.get("preview_payload", "")
            try:
                preview = signing.loads(signed_preview_payload, max_age=3600)
            except signing.BadSignature:
                messages.error(
                    request,
                    _("The import preview expired. Please upload and preview again."),
                )
                return redirect("admin-order-scan-import-page")

            closable_order_ids = preview.get("closable_order_ids", [])
            processing_order_ids = list(
                models.Order.objects.filter(
                    id__in=closable_order_ids,
                    status="processing",
                ).values_list("id", flat=True)
            )
            models.Order.objects.filter(id__in=processing_order_ids).update(
                status="completed"
            )

            models.OrderScanImportAudit.objects.create(
                imported_by=request.user,
                source_filename=preview.get("source_filename", ""),
                raw_payload=preview.get("raw_payload", ""),
                parsed_order_ids=preview.get("parsed_order_ids", []),
                closed_order_ids=processing_order_ids,
                already_closed_order_ids=preview.get("already_closed_order_ids", []),
                skipped_order_ids=preview.get("skipped_order_ids", []),
                missing_order_ids=preview.get("missing_order_ids", []),
                invalid_entries=preview.get("invalid_entries", []),
            )

            messages.success(
                request,
                _("Closed %(count)d processing orders from scanner import.")
                % {"count": len(processing_order_ids)},
            )
            return redirect("admin-order-management-page")

        form = forms.AdminOrderScanImportForm(request.POST, request.FILES)
        if form.is_valid():
            scan_values = form.cleaned_data.get("scan_values", "").strip()
            scan_file = form.cleaned_data.get("scan_file")
            file_payload = ""
            source_filename = ""

            if scan_file:
                source_filename = scan_file.name
                file_payload = scan_file.read().decode("utf-8", errors="replace")

            raw_payload_parts = [part for part in [file_payload, scan_values] if part]
            raw_payload = "\n".join(raw_payload_parts)
            preview = _build_order_scan_import_preview(raw_payload, source_filename)
            signed_preview_payload = signing.dumps(preview)

    context = {
        "title": _("Import Scanned Orders"),
        "url_name": "admin-order-scan-import-page",
        "form": form,
        "preview": preview,
        "preview_payload": signed_preview_payload,
    }
    return render(request, "project/admin/admin-order-scan-import-page.html", context)


@group_required("Shop Manager")
def admin_order_detail_pdf(request, pk):
    """Generate a PDF summary of a specific order for management purposes."""
    try:
        order = (
            models.Order.objects.select_related("customer")
            .prefetch_related(
                Prefetch(
                    "items",
                    queryset=models.OrderItem.objects.select_related(
                        "plant_profile"
                    ).order_by("plant_profile__english_name"),
                )
            )
            .get(id=pk)
        )
    except models.Order.DoesNotExist:
        messages.error(request, _("Order not found."))
        return redirect("admin-order-management-page")

    pdf = utils.order_to_pdf(order, generated_by=request.user)
    if pdf:
        response = HttpResponse(pdf, content_type="application/pdf")
        filename = f"Order_{order.id}.pdf"
        content = f"inline; filename={filename}"
        response["Content-Disposition"] = content
        return response
    messages.error(request, _("Could not generate PDF."))
    return redirect("admin-order-detail-page", pk=order.id)


@group_required(["Shop Manager", "Data Analyst"])
def admin_order_statistics_page(request):
    """Display order statistics for management purposes."""
    stats = utils.get_order_statistics()
    context = {
        "title": _("Order Statistics"),
        "order_statistics": stats,
        "url_name": "admin-order-statistics-page",
    }
    return render(request, "project/admin/admin-order-statistics-page.html", context)


# a view to display the order statistics by cities and postal codes.  The view should display a table with the following columns: city, postal code, number of orders, total donation amount.  The view should also display a chart with the number of orders by city and postal code.
def _location_statistics_from_request(request):
    order_date_after = request.GET.get("order_date_after", "")
    order_date_before = request.GET.get("order_date_before", "")
    stats = utils.get_order_statistics_by_location(
        order_date_after=parse_date(order_date_after) if order_date_after else None,
        order_date_before=parse_date(order_date_before) if order_date_before else None,
    )
    return stats, order_date_after, order_date_before


@group_required(["Shop Manager", "Data Analyst"])
def admin_order_statistics_by_location_page(request):
    """Display order statistics by city and postal code for management purposes."""
    stats, order_date_after, order_date_before = _location_statistics_from_request(
        request
    )
    query_params = request.GET.copy()
    query_params.pop("page", None)
    context = {
        "title": _("Order Statistics by Location"),
        "order_statistics": stats,
        "order_count": stats.count(),
        "url_name": "admin-order-statistics-by-location-page",
        "order_date_after": order_date_after,
        "order_date_before": order_date_before,
        "query_string": query_params.urlencode(),
    }
    return render(
        request, "project/admin/admin-order-statistics-by-location-page.html", context
    )


@group_required("Shop Manager")
def admin_order_statistics_by_location_csv(request):
    """Export the filtered or unfiltered location statistics as CSV."""
    stats, _after, _before = _location_statistics_from_request(request)

    def safe_cell(value):
        # Prevent spreadsheet formula injection from customer-entered text.
        text = "" if value is None else str(value)
        return "'" + text if text[:1] in ("=", "+", "-", "@") else text

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        'attachment; filename="order-statistics-by-location.csv"'
    )
    writer = csv.writer(response)
    writer.writerow(
        [
            "Province",
            "City",
            "Postal Code",
            "Number of Orders",
            "Total Donation Amount",
        ]
    )
    for stat in stats:
        writer.writerow(
            [
                safe_cell(stat["customer__province"]),
                safe_cell(stat["customer__city"]),
                safe_cell(stat["customer__postal_code"]),
                stat["number_of_orders"],
                f"{Decimal(stat['total_donation_amount'] or 0):.2f}",
            ]
        )
    return response


@group_required(["Shop Manager", "Data Analyst"])
def admin_most_ordered_seeds_page(request):
    """Display the most ordered seeds for management purposes."""
    most_ordered_seeds = utils.get_most_ordered_seeds(top_n=25)
    context = {
        "title": _("Most Ordered Seeds"),
        "most_ordered_seeds": most_ordered_seeds,
        "url_name": "admin-most-ordered-seeds-page",
    }
    return render(request, "project/admin/admin-most-ordered-seeds-page.html", context)


def order_history(request):
    """
    Display order history for the current customer.
    Shows all past orders with item counts and donation amounts.
    """
    customer = utils.get_or_create_customer_from_session(request)
    if not customer:
        return redirect("create-customer")

    customer_ids = [customer.id, *request.session.get("previous_customer_ids", [])]
    orders = models.Order.objects.filter(customer_id__in=customer_ids).prefetch_related(
        "items"
    )

    # Pagination
    paginator = Paginator(orders, 10)
    page_number = request.GET.get("page")
    orders_page = paginator.get_page(page_number)

    context = {
        "customer": customer,
        "orders": orders_page,
    }
    return render(request, "project/order-history.html", context)


def clear_cart(request):
    """
    Clear all items from the shopping cart.
    POST only for safety.
    """
    if request.method != "POST":
        return redirect("shopping-cart")

    customer = utils.get_or_create_customer_from_session(request)
    if not customer:
        return redirect("create-customer")

    count = utils.clear_cart(request)
    messages.success(
        request,
        _("Cleared %(count)d item(s) from cart.") % {"count": count},
    )
    return redirect("shopping-cart")
