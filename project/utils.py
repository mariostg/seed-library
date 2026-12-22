import base64
import logging
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Literal, TypedDict

import qrcode
import requests
from django.conf import settings
from django.db.models import Count, F, Q, Sum
from django.db.models.functions import ExtractYear
from django.http import HttpRequest
from django.utils import timezone
from exif import Image
from PIL import Image as PILImage
from reportlab.graphics.barcode import code128
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.doctemplate import ActionFlowable

from project.models import Order, PlantImage, PlantProfile, ProjectUser

logger = logging.getLogger(__name__)

MONTHS = {
    0: "",
    1: "Jan",
    2: "Feb",
    3: "Mar",
    4: "Apr",
    5: "May",
    6: "Jun",
    7: "Jul",
    8: "Aug",
    9: "Sep",
    10: "Oct",
    11: "Nov",
    12: "Dec",
}

MAX_CART_ITEMS = 25

LABEL_FONT_ROMAN = "Times-Roman"
LABEL_FONT_BOLD = "Times-Bold"
LABEL_FONT_ITALIC = "Times-Italic"

LabelFontName = Literal[
    "Times-Roman",
    "Times-Bold",
    "Times-Italic",
]


class LabelLine(TypedDict):
    text: str
    font_name: LabelFontName


def _label_line(text: str, font_name: LabelFontName = LABEL_FONT_ROMAN) -> LabelLine:
    return {"text": text, "font_name": font_name}


def all_plants(request):
    return PlantProfile.objects.all()


def single_plant(pk, request: HttpRequest):
    if request.user.is_authenticated:
        plant = PlantProfile.all_objects.get(pk=pk)
    else:
        try:
            plant = PlantProfile.objects.get(pk=pk)
        except PlantProfile.DoesNotExist:
            plant = None

    # plant.bloom_start = MONTHS.get(plant.bloom_start, "")
    # plant.bloom_end = MONTHS.get(plant.bloom_end, "")

    # plant.harvesting_start = MONTHS[plant.harvesting_start]
    return plant


def plant_primary_image(plant: PlantProfile):
    # Avoid hardcoded FK IDs; they can differ between environments.
    plant_image = PlantImage.objects.filter(
        plant_profile=plant, morphology_aspect__element__iexact="Plant"
    ).first()
    if plant_image:
        return plant_image

    return PlantImage.objects.filter(plant_profile=plant).first()


def resize_image(image_path: str, max_width: int, max_height: int):
    with PILImage.open(image_path) as img:
        img.thumbnail((max_width, max_height))
        buffered = BytesIO()
        img.save(buffered, format="PNG")
        buffered.seek(0)
        return buffered


def plant_light_range(plant: PlantProfile):
    if plant.full_sun and plant.full_shade:
        return "Full Sun to Full Shade"
    elif plant.full_sun and plant.part_shade:
        return "Full Sun to Part Shade"
    elif plant.part_shade and plant.full_shade:
        return "Part Shade to Full Shade"
    elif plant.full_sun:
        return "Full Sun"
    elif plant.part_shade:
        return "Part Shade"
    elif plant.full_shade:
        return "Full Shade"
    return "Unknown Light Range"


def plant_moisture_range(plant: PlantProfile):
    if plant.moisture_dry and plant.moisture_wet:
        return "Dry to Wet"
    elif plant.moisture_dry and plant.moisture_medium:
        return "Dry to Medium"
    elif plant.moisture_medium and plant.moisture_wet:
        return "Medium to Wet"
    elif plant.moisture_dry:
        return "Dry"
    elif plant.moisture_medium:
        return "Medium"
    elif plant.moisture_wet:
        return "Wet"
    return "Unknown Moisture Range"


def plant_split_long_string(input_string: str, max_length: int = 100) -> list[str]:
    """Splits a long string into a list of strings if the string contains 2 periods or more and input_string longer than 100 characters."""
    if input_string and len(input_string) > max_length and input_string.count(".") >= 2:
        return [
            sentence.strip() for sentence in input_string.split(".") if sentence.strip()
        ]
    return [input_string] if input_string else []


def plant_sowing_notes(plant: PlantProfile):
    if plant.sowing_notes:

        note_list = plant.sowing_notes.split(".")
        note_list = [note.strip() for note in note_list if note.strip()]
        return note_list
    return []


def plant_label_lines(plant: PlantProfile, request: HttpRequest) -> list[LabelLine]:
    double_dormancy = None
    light_range = plant_light_range(plant)
    moisture_range = f"Moisture: {plant_moisture_range(plant)}"
    plant_size = f"{str(plant.max_height)}' tall, {str(plant.max_width)}' wide"
    bloom_period = f"Bloom: {MONTHS.get(plant.bloom_start, '')} - {MONTHS.get(plant.bloom_end, '')}"
    sowing_notes = plant_sowing_notes(plant)
    sowing_time = sow_before(plant)
    sowing_depth = plant.sowing_depth.sowing_depth if plant.sowing_depth else None

    if plant.double_dormancy:
        double_dormancy = "Double Dormancy"

    label_lines = [
        _label_line(plant.latin_name, LABEL_FONT_ITALIC),
        _label_line(plant.english_name, LABEL_FONT_BOLD),
        _label_line(plant.french_name),
        _label_line(light_range),
        _label_line(moisture_range),
        _label_line(plant_size),
        _label_line(bloom_period),
        *[_label_line(note) for note in sowing_notes],
    ]

    if sowing_time:
        label_lines.append(_label_line(sowing_time))

    if sowing_depth:
        label_lines.append(_label_line(sowing_depth))

    _stratification_need = stratification_need(plant)
    if _stratification_need:
        label_lines.append(_label_line(_stratification_need))

    if double_dormancy:
        label_lines.append(_label_line(double_dormancy))

    return [line for line in label_lines if line["text"]]


def plant_label_info(plant: PlantProfile, request: HttpRequest) -> list[str]:
    return [line["text"] for line in reversed(plant_label_lines(plant, request))]


def stratification_need(plant: PlantProfile):
    # consider plant.stratification_detail and plant.stratification_duration and return appropriate string
    stratification_detail = None
    stratification_duration = None

    if plant.double_dormancy:
        stratification_duration = "Stratify for 2 years"
        return stratification_duration

    if plant.stratification_detail:
        stratification_detail = plant.stratification_detail

    if (
        plant.stratification_duration
        and plant.stratification_duration.stratification_duration
    ):
        stratification_duration = plant.stratification_duration.__str__()

    if stratification_detail and stratification_duration:
        return f"{stratification_detail} {stratification_duration}"

    elif stratification_detail:
        return stratification_detail

    elif stratification_duration:
        return f"Stratify for {stratification_duration}"

    return None


def sow_before(plant: PlantProfile):
    if not plant.stratification_duration:
        return "Sow anytime"
    duration = plant.stratification_duration.stratification_duration
    if not duration or duration == 0:
        return "Sow anytime"
    if duration == 30:
        return "Sow by March"
    elif duration == 60:
        return "Sow by February"
    elif duration == 90:
        return "Sow by January"
    elif duration == 120:
        return "Sow by December"
    elif duration == 180:
        return "Sow by November"
    else:
        return None


def is_plant_toxic(plant: PlantProfile):
    """Check if a plant is toxic based on its toxicity indicator."""
    not_toxic_options = ["Not known to be toxic", "Unknown", "None", ""]
    return str(plant.toxicity_indicator) not in not_toxic_options


def get_plants_without_images():
    # Returns a queryset of PlantProfile instances without associated PlantImage entries.
    return PlantProfile.all_objects.filter(images__isnull=True)


def is_valid_url(url: str) -> bool:
    """Check if a given string is a valid URL."""
    from django.core.exceptions import ValidationError
    from django.core.validators import URLValidator

    validate = URLValidator()
    try:
        validate(url)
        return True
    except ValidationError:
        return False


def get_image_gps_coordinates(image_path: Path) -> dict | None:
    try:
        with open(image_path, "rb") as img_f:
            img = Image(img_f)
            if img.has_exif:
                if hasattr(img, "gps_latitude") and hasattr(img, "gps_longitude"):

                    lat = img.gps_latitude
                    lon = img.gps_longitude
                    lat_ref = img.gps_latitude_ref
                    lon_ref = img.gps_longitude_ref

                    lat_decimal = (
                        lat[0] + lat[1] / 60 + lat[2] / 3600
                        if lat_ref == "N"
                        else -(lat[0] + lat[1] / 60 + lat[2] / 3600)
                    )
                    lon_decimal = (
                        lon[0] + lon[1] / 60 + lon[2] / 3600
                        if lon_ref == "E"
                        else -(lon[0] + lon[1] / 60 + lon[2] / 3600)
                    )

                    return {
                        "latitude": lat_decimal,
                        "longitude": lon_decimal,
                    }

    except FileNotFoundError:
        raise FileNotFoundError(f"File not found: {image_path}")
    except Exception:
        raise Exception(f"Error processing file {image_path}")

    return None


def flush_gps_coordinates(image_path: Path) -> dict | None:

    gps_coordinates = get_image_gps_coordinates(image_path)
    if not gps_coordinates:
        return None

    try:
        with open(image_path, "rb") as img_f:
            img = Image(img_f)
            if hasattr(img, "gps_latitude"):
                del img.gps_latitude

            if hasattr(img, "gps_longitude"):
                del img.gps_longitude

            if hasattr(img, "gps_latitude_ref"):
                del img.gps_latitude_ref

            if hasattr(img, "gps_longitude_ref"):
                del img.gps_longitude_ref

        with open(image_path, "wb") as new_img_f:
            new_img_f.write(img.get_file())

    except Exception:
        raise Exception(f"Error processing file {image_path}")

    return gps_coordinates


def create_qr_code(data: str, box_size: int = 10, border: int = 4):
    # createn a QR code and return as a base64 string
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=box_size,
        border=border,
    )
    qr.add_data(data)
    qr.make(fit=True)

    img = qr.make_image(fill_color="black", back_color="white")
    buffered = BytesIO()
    img.save(buffered, format="PNG")
    img_str = base64.b64encode(buffered.getvalue()).decode()

    return img_str


def create_qr_code_image(data: str, box_size: int = 10, border: int = 4):
    # create a QR code and return as a PIL Image
    # good for direct embedding in PDFs
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=box_size,
        border=border,
    )
    qr.add_data(data)
    qr.make(fit=True)

    img = qr.make_image(fill_color="black", back_color="white")
    return img


def get_inaturalist_taxon_id(plant_name: str) -> str:
    search_url = f"https://api.inaturalist.org/v1/taxa?q={plant_name}&rank=species"
    response = requests.get(search_url)
    if response.status_code == 200:
        data = response.json()
        if data["total_results"] > 0:
            taxon_id = data["results"][0]["id"]
            return str(taxon_id)
    return ""


# ============================================================================
# SHOPPING CART & CHECKOUT UTILITIES
# ============================================================================


def get_or_create_customer_from_session(request):
    """
    Get the Customer object associated with the current session.
    If no customer_id in session, returns None.

    Args:
        request: Django request object

    Returns:
        Customer object or None
    """
    from project.models import Customer

    customer_id = request.session.get("customer_id")
    if not customer_id:
        return None

    try:
        return Customer.objects.get(id=customer_id)
    except Customer.DoesNotExist:
        return None


def set_customer_in_session(request, customer):
    """
    Store customer ID in the session.

    Args:
        request: Django request object
        customer: Customer object or customer ID
    """
    customer_id = customer if isinstance(customer, int) else customer.id
    if request.session.get("customer_id") != customer_id:
        request.session.pop("previous_customer_ids", None)
    request.session["customer_id"] = customer_id
    request.session.modified = True


def get_cart_item_limit(customer):
    if customer.application and not customer.application.has_max_items:
        return None
    return MAX_CART_ITEMS


def add_to_cart(request, plant_profile, quantity=1):
    """
    Add a plant to the shopping cart or update quantity if already exists.

    Args:
        request: Django request object
        plant_profile: PlantProfile object or ID
        quantity: Quantity to add (default 1)

    Returns:
        ShoppingCart object or None if no customer is in session or the limit is exceeded
    """
    from project.models import PlantProfile as PlantProfileModel
    from project.models import ShoppingCart

    customer = get_or_create_customer_from_session(request)
    if not customer:
        return None

    max_items = get_cart_item_limit(customer)
    if max_items is not None and get_cart_total(request) + quantity > max_items:
        return None

    if isinstance(plant_profile, int):
        plant_profile = PlantProfileModel.objects.get(id=plant_profile)

    cart_item, created = ShoppingCart.objects.get_or_create(
        customer=customer, plant_profile=plant_profile, defaults={"quantity": quantity}
    )

    if not created:
        cart_item.quantity += quantity
        cart_item.save()

    return cart_item


def update_cart_item(request, plant_profile, quantity):
    """
    Update the quantity of an item in the shopping cart.

    Args:
        request: Django request object
        plant_profile: PlantProfile object or ID
        quantity: New quantity (0 or negative removes the item)

    Returns:
        ShoppingCart object or None
    """
    from project.models import PlantProfile as PlantProfileModel
    from project.models import ShoppingCart

    customer = get_or_create_customer_from_session(request)
    if not customer:
        return None

    if isinstance(plant_profile, int):
        plant_profile = PlantProfileModel.objects.get(id=plant_profile)

    try:
        cart_item = ShoppingCart.objects.get(
            customer=customer, plant_profile=plant_profile
        )

        if quantity <= 0:
            cart_item.delete()
            return None

        max_items = get_cart_item_limit(customer)
        if max_items is not None:
            current_total = get_cart_total(request)
            desired_total = current_total - cart_item.quantity + quantity
            if desired_total > max_items:
                return None

        cart_item.quantity = quantity
        cart_item.save()
        return cart_item
    except ShoppingCart.DoesNotExist:
        return None


def remove_from_cart(request, plant_profile):
    """
    Remove an item from the shopping cart.

    Args:
        request: Django request object
        plant_profile: PlantProfile object or ID

    Returns:
        Boolean indicating if item was removed
    """
    from project.models import PlantProfile as PlantProfileModel
    from project.models import ShoppingCart

    customer = get_or_create_customer_from_session(request)
    if not customer:
        return False

    if isinstance(plant_profile, int):
        plant_profile = PlantProfileModel.objects.get(id=plant_profile)

    try:
        cart_item = ShoppingCart.objects.get(
            customer=customer, plant_profile=plant_profile
        )
        cart_item.delete()
        return True
    except ShoppingCart.DoesNotExist:
        return False


def get_cart_items(request):
    """
    Get all items in the shopping cart for the current customer.

    Args:
        request: Django request object

    Returns:
        QuerySet of ShoppingCart items or empty QuerySet
    """
    from project.models import ShoppingCart

    customer = get_or_create_customer_from_session(request)
    if not customer:
        return ShoppingCart.objects.none()

    return ShoppingCart.objects.filter(customer=customer).select_related(
        "plant_profile"
    )


def get_cart_total(request):
    """
    Get the item count in the cart.
    Since seeds are free, this just returns the number of items.

    Args:
        request: Django request object

    Returns:
        Integer count of items in cart
    """
    cart_items = get_cart_items(request)
    return sum(item.quantity for item in cart_items)


def create_order_from_cart(request, donation_amount=0, customer_note=""):
    """
    Convert shopping cart items into an Order and OrderItems.
    Clears the cart after order creation.
    Seeds are free, but an optional donation can be included.

    Args:
        request: Django request object
        donation_amount: Retained for compatibility; donations are recorded only after Stripe confirms payment.
        customer_note: Optional customer note for the order
    Returns:
        Order object or None if cart is empty or customer not found
    """
    from decimal import Decimal

    from project.models import Order, OrderItem

    customer = get_or_create_customer_from_session(request)
    if not customer:
        return None

    cart_items = get_cart_items(request)
    if not cart_items.exists():
        return None

    # Ensure donation_amount is a Decimal
    if not isinstance(donation_amount, Decimal):
        donation_amount = Decimal(str(donation_amount))

    from django.db import transaction

    from project.tasks import send_order_confirmation_task

    # Create the order and items inside an atomic transaction, and
    # enqueue email tasks after the transaction commits to avoid races.
    with transaction.atomic():
        order = Order.objects.create(
            customer=customer,
            donation_amount=0,
            customer_note=customer_note,
            status="processing",
        )

        # Create OrderItems from cart items (seeds are free)
        order_items = [
            OrderItem(
                order=order,
                plant_profile=cart_item.plant_profile,
                quantity=cart_item.quantity,
            )
            for cart_item in cart_items
        ]
        OrderItem.objects.bulk_create(order_items, batch_size=100)

        # Clear the shopping cart
        cart_items.delete()

        # Schedule Celery tasks to run after successful commit
        transaction.on_commit(lambda: send_order_confirmation_task.delay(order.id))

    return order


def clear_cart(request):
    """
    Clear all items from the shopping cart.

    Args:
        request: Django request object

    Returns:
        Number of items deleted
    """
    cart_items = get_cart_items(request)
    count, _ = cart_items.delete()
    return count


def clear_session(request):
    """
    Clear customer ID from the session.

    Args:
        request: Django request object
    """
    if "customer_id" in request.session:
        del request.session["customer_id"]
    request.session.pop("previous_customer_ids", None)
    request.session.modified = True


# ============================================================================
# Order management utilities
# ============================================================================
class _OrderTitle(Paragraph):
    def __init__(self, order_id, style):
        super().__init__(f"Order #{order_id} Details", style)
        self.order_id = order_id

    def draw(self):
        # Set the order only when its title actually fits on the page.
        self.canv._current_order_id = self.order_id
        super().draw()


class _EndOrder(ActionFlowable):
    def apply(self, doc):
        doc.canv._current_order_id = None


def _draw_order_continuation_header(canvas, doc):
    order_id = getattr(canvas, "_current_order_id", None)
    if order_id is not None:
        canvas.saveState()
        canvas.setFont("Helvetica-Bold", 9)
        canvas.drawRightString(
            doc.pagesize[0] - doc.rightMargin,
            doc.pagesize[1] - 18,
            f"Order #{order_id}",
        )
        canvas.restoreState()


def order_to_pdf(
    order: Order,
    generated_by: ProjectUser | None = None,
    elements: list | None = None,
    styles=None,
    add_page_break: bool = False,
) -> bytes | None:
    """
    Render a customer Order to PDF using reportlab.

    Args:
        order: Order instance to render.
        elements: Optional list of reportlab flowables to append to. If None,
            this function creates a new document and returns the PDF bytes.
        styles: Optional reportlab stylesheet. If None, a sample stylesheet is used.
        add_page_break: If True and elements is provided, append a PageBreak.

    Returns:
        bytes | None: PDF bytes when ``elements`` is None; otherwise ``None`` after
        appending flowables.
    """

    def _append_order_elements(target_elements, target_styles):
        # Order title
        title = _OrderTitle(order.id, target_styles["Title"])
        target_elements.append(title)

        # Code 128 of the bare order ID, for scanners in record mode
        target_elements.append(Spacer(1, 12))
        target_elements.append(
            Paragraph("Order barcode (order ID):", target_styles["Heading2"])
        )

        purpose_of_barcode = Paragraph(
            "Scan to record this barcode for closing this order.",
            target_styles["Normal"],
        )
        target_elements.append(purpose_of_barcode)

        target_elements.append(
            code128.Code128(
                str(order.id), barHeight=50, barWidth=1.5, humanReadable=True
            )
        )

        # Order Date & pdf generation date
        order_date = timezone.localtime(order.order_date).date()
        pdf_generation_date = timezone.localdate()
        target_elements.append(
            Paragraph(
                f"<br/><b>Order Date:</b> {order_date}, <b>PDF Generated:</b> {pdf_generation_date} by {generated_by if generated_by else 'N/A'} ",
                target_styles["Normal"],
            )
        )

        # Order Priority
        try:
            if order.donation_amount:
                _priority = "<b>Priority</b>: 1 "
            else:
                _priority = f"<b>Priority</b>: {order.customer.application.priority} "
        except AttributeError:
            _priority = "<b>Priority</b>: N/A "
        priority = Paragraph(_priority, target_styles["Normal"])
        target_elements.append(priority)

        # Application Type
        application_value = (
            str(order.customer.application) if order.customer.application else "N/A"
        )
        application_type = Paragraph(
            f"<b>Application Type</b>: {application_value} ",
            target_styles["Normal"],
        )
        target_elements.append(application_type)

        target_elements.append(Spacer(1, 12))

        # shipping and billing addresses
        shipping_data = [["Bill To:", "Ship To:"]]
        bill_to_address = order.customer.shipping_address().split(",")

        address = order.customer.shipping_address()
        ship_to = []

        for line in address.split(","):
            ship_to.append(Paragraph(line, target_styles["Normal"]))

        # put shipping_data, customer_full_name and addess into a table
        shipping_data.append(
            [
                Paragraph("<br/>".join(bill_to_address), target_styles["Normal"]),
                ship_to,
            ]
        )
        shipping_table = Table(shipping_data, colWidths=[220, 220])
        shipping_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.white),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.black),
                    ("ALIGN", (0, 0), (-1, -1), "LEFT"),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("BOTTOMPADDING", (0, 0), (-1, 0), 12),
                    ("BACKGROUND", (0, 1), (-1, -1), colors.white),
                    ("GRID", (0, 0), (-1, -1), 1, colors.black),
                ]
            )
        )

        target_elements.append(shipping_table)

        target_elements.append(Paragraph("Order Items:", target_styles["Heading2"]))
        # Table of order items
        data = [["No", "Plant", "Quantity"]]
        for index, item in enumerate(order.items.all(), start=1):
            data.append([index, item.plant_profile.english_name, str(item.quantity)])
        table = Table(data)
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.white),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.black),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("BOTTOMPADDING", (0, 0), (-1, 0), 12),
                    ("BACKGROUND", (0, 1), (-1, -1), colors.white),
                    ("GRID", (0, 0), (-1, -1), 1, colors.black),
                ]
            )
        )
        target_elements.append(table)

        if order.customer_note:
            target_elements.append(Spacer(1, 12))
            target_elements.append(Paragraph("Order Notes:", target_styles["Heading2"]))
            target_elements.append(
                Paragraph(order.customer_note, target_styles["Normal"])
            )
        if order.customer.accept_substitutes:
            target_elements.append(Spacer(1, 12))
            target_elements.append(
                Paragraph("Accept Substitutes:", target_styles["Heading2"])
            )
            target_elements.append(Paragraph("Yes", target_styles["Normal"]))

        target_elements.append(_EndOrder())

    if elements is None:
        buffer = BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=letter,
            rightMargin=30,
            leftMargin=30,
            topMargin=30,
            bottomMargin=18,
        )
        elements = []
        styles = getSampleStyleSheet()
        _append_order_elements(elements, styles)
        doc.build(elements, onLaterPages=_draw_order_continuation_header)
        if generated_by is not None:
            mark_orders_pdf_generated([order], generated_by=generated_by)
        pdf = buffer.getvalue()
        buffer.close()
        return pdf

    if styles is None:
        styles = getSampleStyleSheet()

    _append_order_elements(elements, styles)
    if add_page_break:
        elements.append(PageBreak())
    return None


def mark_orders_pdf_generated(orders: list[Order], generated_by=None):
    """
    Mark one or more orders as having a generated PDF.
    """
    if not orders:
        return

    Order.objects.filter(pk__in=[order.pk for order in orders]).update(
        pdf_generated_at=timezone.now(),
        pdf_generated_by=generated_by,
        pdf_generated_count=F("pdf_generated_count") + 1,
    )


def render_many_orders_to_pdf(
    orders: list[Order], generated_by: ProjectUser = None
) -> BytesIO:
    """
    Render multiple customer orders as defined in Order model using reportlab.

    Args:
        orders: List of Order objects to render
    Returns:
        PDF as BytesIO object
    """
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate

    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter)
    elements = []
    styles = getSampleStyleSheet()

    orders = list(orders)
    for index, order in enumerate(orders):
        order_to_pdf(
            order,
            generated_by=generated_by,
            elements=elements,
            styles=styles,
            add_page_break=index < len(orders) - 1,
        )
    doc.build(elements, onLaterPages=_draw_order_continuation_header)

    if generated_by is not None:
        mark_orders_pdf_generated(orders, generated_by=generated_by)

    pdf = buffer.getvalue()
    buffer.close()
    return pdf


def get_generated_filtered_orders_pdfs():
    """
    Get a list of generated filtered orders PDFs from the storage directory.
    Returns a list of dictionaries with keys: 'filename', 'filepath', 'generated_at', 'generated_by'.
    """
    pdf_dir = Path(settings.MEDIA_ROOT, settings.GENERATED_ORDERS_PDF_DIR)
    if not pdf_dir.exists():
        return []

    pdf_files = []
    for pdf_file in pdf_dir.glob("*.pdf"):
        generated_at = datetime.fromtimestamp(pdf_file.stat().st_mtime)
        generated_by = (
            None  # You may want to store this info in a metadata file or database
        )
        pdf_files.append(
            {
                "filename": pdf_file.name,
                "filepath": str(pdf_file),
                "generated_at": generated_at,
                "generated_by": generated_by,
            }
        )
    return sorted(pdf_files, key=lambda x: x["generated_at"], reverse=True)


def get_order_statistics():
    """Get order statistics for dashboard display.
    Returns the following totals by year:
        total orders, counts by status, and total donations by year.
    """

    orders = (
        Order.objects.annotate(year=ExtractYear("order_date"))
        .values("year")
        .annotate(
            total_orders=Count("id"),
            processing_orders=Count("id", filter=Q(status="processing")),
            completed_orders=Count("id", filter=Q(status="completed")),
            shipped_orders=Count("id", filter=Q(status="shipped")),
            cancelled_orders=Count("id", filter=Q(status="cancelled")),
            total_donations=Sum("donation_amount"),
        )
        .order_by("-year")
    )
    return orders


def get_most_ordered_seeds(top_n=10):
    """Get the most ordered seed plant profiles.

    Args:
        top_n: Number of top ordered seeds to return (default 10)

    Returns:
        QuerySet of OrderItem with annotated order_count
    """
    from project.models import OrderItem

    most_ordered = (
        OrderItem.objects.values(
            "plant_profile__english_name", "plant_profile__latin_name"
        )
        .annotate(order_item_count=Sum("quantity"), order_count=Count("order"))
        .filter(order_item_count__gt=0)
        .order_by("-order_item_count")[:top_n]
    )
    return most_ordered


# order statistics by cities and postal codes.  The view should display a table with the following columns: city, postal code, number of orders, total donation amount.
def get_order_statistics_by_location(order_date_after=None, order_date_before=None):
    """Get location-grouped order statistics, optionally limited to an order-date range."""
    orders = Order.objects.all()
    if order_date_after:
        orders = orders.filter(order_date__date__gte=order_date_after)
    if order_date_before:
        orders = orders.filter(order_date__date__lte=order_date_before)

    return (
        orders.values("customer__province", "customer__city", "customer__postal_code")
        .annotate(
            number_of_orders=Count("id"),
            total_donation_amount=Sum("donation_amount"),
        )
        .order_by("customer__province", "customer__city", "customer__postal_code")
    )


# ============================================================================
# EMAIL UTILITIES
# ============================================================================


def send_order_confirmation_email(order):
    """
    Send order confirmation email to the customer.

    Args:
        order: Order object to send confirmation for

    Returns:
        Boolean indicating success
    """
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string
    from django.utils.translation import gettext as _

    try:
        logger.debug("Preparing order confirmation email for Order #%s", order.id)
        # Prepare email context
        order_items = order.items.all().select_related("plant_profile")
        context = {
            "order": order,
            "order_items": order_items,
            "customer": order.customer,
        }

        # Render email templates
        subject = _("Your seed order has been received - Order #%(order_id)d") % {
            "order_id": order.id
        }
        logger.debug("Rendering email templates for Order #%s", order.id)
        html_content = render_to_string(
            "project/emails/order_confirmation.html", context
        )
        text_content = render_to_string(
            "project/emails/order_confirmation.txt", context
        )

        # Create email
        logger.debug("Creating email message for %s", order.customer.email)
        bcc_email = getattr(settings, "DEFAULT_BCC_EMAIL", None) or getattr(
            settings, "EMAIL_BCC", None
        )
        email = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=None,  # Uses DEFAULT_FROM_EMAIL from settings
            to=[order.customer.email],
            bcc=[bcc_email] if bcc_email else None,
        )
        email.attach_alternative(html_content, "text/html")

        # Send email
        logger.info(
            "Email backend=%s host=%s port=%s bcc=%s",
            settings.EMAIL_BACKEND,
            getattr(settings, "EMAIL_HOST", None),
            getattr(settings, "EMAIL_PORT", None),
            bool(bcc_email),
        )
        logger.info(
            "Sending order confirmation email for Order #%s to %s",
            order.id,
            order.customer.email,
        )
        email.send(fail_silently=False)
        logger.info(
            "Order confirmation email sent successfully for Order #%s", order.id
        )
        return True

    except Exception as e:
        logger.exception(
            "Error sending order confirmation email for Order #%s: %s",
            order.id,
            e,
        )
        return False


def send_order_shipped_email(order):
    """Send a shipping notification; propagate failures to the Celery task."""
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string
    from django.utils.translation import gettext as _

    try:
        logger.debug("Preparing order shipped email for Order #%s", order.id)
        context = {
            "order": order,
            "order_items": order.items.select_related("plant_profile"),
            "customer": order.customer,
        }
        subject = _("Your seed order has been shipped - Order #%(order_id)d") % {
            "order_id": order.id
        }
        logger.debug("Rendering email templates for Order #%s", order.id)
        html_content = render_to_string("project/emails/order_shipped.html", context)
        text_content = render_to_string("project/emails/order_shipped.txt", context)

        logger.debug("Creating email message for Order #%s", order.id)
        email = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=None,
            to=[order.customer.email],
        )
        email.attach_alternative(html_content, "text/html")
        logger.info(
            "Email backend=%s host=%s port=%s bcc=%s (shipping Order #%s)",
            settings.EMAIL_BACKEND,
            getattr(settings, "EMAIL_HOST", None),
            getattr(settings, "EMAIL_PORT", None),
            bool(email.bcc),
            order.id,
        )
        logger.info("Sending order shipped email for Order #%s", order.id)
        if email.send(fail_silently=False) != 1:
            raise RuntimeError(
                f"Shipping notification for order {order.id} was not sent"
            )
        logger.info("Order shipped email sent successfully for Order #%s", order.id)
        return True
    except Exception:
        logger.exception("Error sending order shipped email for Order #%s", order.id)
        raise


def send_donation_thank_you_email(order, donation=None):
    """
    Send thank you email for a donation.

    Args:
        order: Order object associated with the donation
        donation: Payment record, when the triggering payment is known

    Returns:
        Boolean indicating success
    """
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string
    from django.utils.translation import gettext as _

    donation_amount = donation.amount if donation is not None else order.donation_amount
    if donation_amount <= 0:
        logger.debug(
            "Skipping donation email for Order #%s: donation_amount is %s",
            order.id,
            donation_amount,
        )
        return False

    try:
        logger.debug(
            "Preparing donation thank you email for Order #%s (Amount: $%s)",
            order.id,
            donation_amount,
        )

        # Prepare email context
        context = {
            "order": order,
            "customer": order.customer,
            "donor_name": order.customer.first_name,
            "donation_amount": donation_amount,
            "donation_currency": donation.currency if donation is not None else None,
            "paid_at": donation.paid_at if donation is not None else None,
        }

        # Render email templates
        subject = _("Thank You for Your Donation!")
        logger.debug("Rendering donation email templates for Order #%s", order.id)
        html_content = render_to_string(
            "project/emails/donation_thank_you.html", context
        )
        text_content = render_to_string(
            "project/emails/donation_thank_you.txt", context
        )

        # Create email
        logger.debug("Creating donation thank you email for %s", order.customer.email)
        email = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=None,  # Uses DEFAULT_FROM_EMAIL from settings
            to=[order.customer.email],
        )
        email.attach_alternative(html_content, "text/html")

        # Send email
        logger.info(
            "Sending donation thank you email for Order #%s ($%s) to %s",
            order.id,
            donation_amount,
            order.customer.email,
        )
        email.send(fail_silently=False)
        logger.info(
            "Donation thank you email sent successfully for Order #%s (Amount: $%s)",
            order.id,
            donation_amount,
        )
        return True

    except Exception as e:
        logger.exception(
            "Error sending donation thank you email for Order #%s: %s",
            order.id,
            e,
        )
        return False


def send_donation_receipt_email(donation):
    """Send a thank-you receipt for a standalone donation."""
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string
    from django.utils.translation import gettext as _

    if not donation.donor_email:
        logger.warning(
            "Skipping donation receipt for Donation #%s: donor email is missing",
            donation.id,
        )
        return False

    try:
        context = {
            "donor_name": donation.donor_name,
            "donation_amount": donation.amount,
            "donation_currency": donation.currency,
            "paid_at": donation.paid_at,
        }
        email = EmailMultiAlternatives(
            subject=_("Thank You for Your Donation!"),
            body=render_to_string("project/emails/donation_thank_you.txt", context),
            from_email=None,
            to=[donation.donor_email],
        )
        email.attach_alternative(
            render_to_string("project/emails/donation_thank_you.html", context),
            "text/html",
        )
        email.send(fail_silently=False)
        logger.info(
            "Donation receipt sent successfully for Donation #%s to %s",
            donation.id,
            donation.donor_email,
        )
        return True
    except Exception as exc:
        logger.exception(
            "Error sending donation receipt for Donation #%s: %s", donation.id, exc
        )
        return False
