from uuid import UUID

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, SuspiciousOperation, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Max, QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from evap.evaluation.auth import reward_user_required, rewards_manager_required
from evap.evaluation.models import UserProfile
from evap.evaluation.tools import AttachmentResponse
from evap.merchandise.exporters import HandoutExporter
from evap.merchandise.forms import AdjustmentForm, HandoutCodeForm, HandoutForm, HandoutLogForm, ItemForm, StatusForm
from evap.merchandise.models import Handout, Item, Status
from evap.merchandise.tools import adjust_stock, entitlements_with_handout, hand_out, handout_code_png, inventory


@reward_user_required
@require_GET
@never_cache
def code(request: HttpRequest) -> HttpResponse:
    assert isinstance(request.user, UserProfile)
    return HttpResponse(handout_code_png(request.user), content_type="image/png")


@rewards_manager_required
@never_cache
@require_http_methods(["GET", "POST"])
def scan(request: HttpRequest) -> HttpResponse:
    form = HandoutCodeForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        return redirect("merchandise:handout", form.cleaned_data["code"])
    return render(request, "merchandise_scan.html", {"form": form})


@rewards_manager_required
@never_cache
@require_http_methods(["GET", "POST"])
def handout(request: HttpRequest, token: UUID | None = None, user_id: int | None = None) -> HttpResponse:
    assert isinstance(request.user, UserProfile)
    if user_id is not None:
        if not request.user.is_manager:
            raise PermissionDenied
        recipient = get_object_or_404(UserProfile, pk=user_id, is_active=True)
    else:
        assert token is not None
        recipient = get_object_or_404(UserProfile, handoutcode__token=token, is_active=True)

    entitlements = list(entitlements_with_handout().filter(user=recipient))
    stock_by_item_id = dict(
        inventory().filter(pk__in=[entitlement.item_id for entitlement in entitlements]).values_list("pk", "stock")
    )
    available = [
        (entitlement, stock_by_item_id[entitlement.item_id])
        for entitlement in entitlements
        if not entitlement.handed_out_at
    ]
    form = HandoutForm(request.POST if request.method == "POST" else None, available=available)
    if form.is_valid():
        try:
            hand_out(recipient, set(form.cleaned_data["entitlement"]), request.user)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, _("Successfully recorded handout."))
            return redirect(request.path)
    return render(
        request,
        "merchandise_handout.html",
        {
            "form": form,
            "recipient": recipient,
            "available": available,
            "handed_out": [entitlement for entitlement in entitlements if entitlement.handed_out_at],
        },
    )


@rewards_manager_required
@require_GET
def index(request: HttpRequest) -> HttpResponse:
    return render(
        request,
        "merchandise_index.html",
        {"items": inventory(), "statuses": Status.objects.select_related("item")},
    )


@rewards_manager_required
@require_http_methods(["GET", "POST"])
def edit_item(request: HttpRequest, item_id: int | None = None) -> HttpResponse:
    item = get_object_or_404(Item, pk=item_id) if item_id else None
    form = ItemForm(request.POST if request.method == "POST" else None, instance=item)
    if form.is_valid():
        form.save()
        messages.success(request, _("Successfully updated item.") if item_id else _("Successfully created item."))
        return redirect("merchandise:index")
    return render(request, "merchandise_item_form.html", {"form": form})


@rewards_manager_required
@require_http_methods(["GET", "POST"])
def edit_status(request: HttpRequest, status_id: int | None = None) -> HttpResponse:
    status = get_object_or_404(Status, pk=status_id) if status_id else None
    form = StatusForm(request.POST if request.method == "POST" else None, instance=status)
    if form.is_valid():
        form.save()
        messages.success(request, _("Successfully updated status.") if status_id else _("Successfully created status."))
        return redirect("merchandise:index")
    return render(request, "merchandise_status_form.html", {"form": form})


@rewards_manager_required
@require_POST
@transaction.atomic
def delete_status(request: HttpRequest, status_id: int) -> HttpResponse:
    status = get_object_or_404(Status.objects.select_for_update(), pk=status_id)
    if not status.can_delete:
        raise SuspiciousOperation("Deleting status not allowed")
    status.delete()
    messages.success(request, _("Successfully deleted status."))
    return redirect("merchandise:index")


def _pagination(request: HttpRequest, records: QuerySet) -> dict:
    paginator = Paginator(records, settings.MERCHANDISE_PAGE_SIZE)
    page = paginator.get_page(request.GET.get("page"))
    return {"page": page, "page_range": paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)}


@rewards_manager_required
@require_http_methods(["GET", "POST"])
def stock(request: HttpRequest, item_id: int) -> HttpResponse:
    assert isinstance(request.user, UserProfile)
    item = get_object_or_404(inventory(), pk=item_id)
    form = AdjustmentForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            adjust_stock(item, form.cleaned_data["delta"], request.user, form.cleaned_data["reason"])
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, _("Successfully updated stock."))
            return redirect("merchandise:stock", item_id)
    adjustments = item.adjustments.select_related("recorded_by").order_by("-pk")
    return render(
        request,
        "merchandise_stock_form.html",
        {"form": form, "item": item, **_pagination(request, adjustments)},
    )


@rewards_manager_required
@never_cache
@require_GET
def handout_log(request: HttpRequest) -> HttpResponse:
    form = HandoutLogForm(request.GET)
    records = form.filter_handouts(
        Handout.objects.select_related("entitlement__user", "entitlement__item", "handed_out_by").order_by(
            "-handed_out_at", "-pk"
        )
    )
    if "export" in request.GET and form.is_valid():
        filename = _("Handouts") + f"-{get_language()}.xls"
        response = AttachmentResponse(filename, content_type="application/vnd.ms-excel")
        HandoutExporter().export(response, records.iterator())
        return response
    totals = (
        Item.objects.filter(entitlement__handout__in=records)
        .annotate(units=Count("entitlement__handout"), last_handout_at=Max("entitlement__handout__handed_out_at"))
        .order_by("sku")
    )
    return render(
        request,
        "merchandise_handout_log.html",
        {"form": form, "totals": totals, **_pagination(request, records)},
    )
