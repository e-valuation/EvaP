from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from email.message import MIMEPart
from functools import partial
from io import BytesIO
from typing import TYPE_CHECKING, TypedDict

import segno
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, F, OuterRef, Q, QuerySet, Subquery, Sum
from django.db.models.functions import Coalesce
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.urls import reverse
from django.utils.translation import gettext as _

from evap.evaluation.models import EmailTemplate, UserProfile
from evap.merchandise.models import Entitlement, Handout, HandoutCode, Item, Status, StockAdjustment
from evap.rewards.models import RewardPointGranting

if TYPE_CHECKING:
    from django_stubs_ext import WithAnnotations


def earned_status_points(user: UserProfile) -> int:
    return (
        RewardPointGranting.objects.filter(user_profile=user, contributes_to_status=True)
        .exclude(semester_id__in=settings.STATUS_POINTS_EXCLUDED_SEMESTERS)
        .aggregate(total=Sum("value", default=0))["total"]
    )


@dataclass
class StatusPointsProgress:
    statuses: list[Status]
    current_status: Status
    earned_points: int

    @property
    def max_status_points(self) -> int:
        return self.statuses[-1].threshold

    @classmethod
    def make_for(cls, user: UserProfile) -> "StatusPointsProgress | None":
        statuses = list(Status.objects.select_related("item"))
        if not statuses:
            return None
        points = earned_status_points(user)
        current = next((status for status in reversed(statuses) if status.threshold <= points), None)
        return cls(statuses, current, points) if current else None


@transaction.atomic
def grant_entitlements(granting: RewardPointGranting) -> list[Entitlement]:
    """Grant one entitlement per status crossed by this new granting."""
    if not granting.contributes_to_status or granting.semester_id in settings.STATUS_POINTS_EXCLUDED_SEMESTERS:
        return []

    user = UserProfile.objects.select_for_update(no_key=True).get(pk=granting.user_profile_id)
    total = earned_status_points(user)
    crossed_statuses = Status.objects.filter(threshold__gt=total - granting.value, threshold__lte=total).exclude(
        entitlement__user=user
    )
    return Entitlement.objects.bulk_create(
        [
            Entitlement(
                user=user,
                status=status,
                threshold_at_granting=status.threshold,
                item_id=status.item_id,
                earned_at=granting.granting_time,
            )
            for status in crossed_statuses
            if status.item_id is not None
        ]
    )


def merchandise_merge_errors(main_user: UserProfile, other_user: UserProfile) -> list[str]:
    errors = []
    if other_user.is_rewards_manager:
        errors.append("rewards_manager")
    if Entitlement.objects.filter(user=other_user, status__entitlement__user=main_user).exists():
        errors.append("entitlements")
    return errors


class HandoutDetails(TypedDict):
    handed_out_at: datetime | None


def entitlements_with_handout() -> "QuerySet[WithAnnotations[Entitlement, HandoutDetails]]":
    return (
        Entitlement.objects.annotate(handed_out_at=F("handout__handed_out_at"))
        .select_related("item")
        .order_by("threshold_at_granting")
    )


class StockDetails(TypedDict):
    stock: int
    outstanding: int


def inventory() -> "QuerySet[WithAnnotations[Item, StockDetails]]":
    # Sum adjustments separately so joining multiple entitlements cannot multiply the stock
    adjustments = StockAdjustment.objects.filter(item=OuterRef("pk")).values("item").annotate(total=Sum("delta"))
    return Item.objects.annotate(
        stock=Coalesce(Subquery(adjustments.values("total")), 0) - Count("entitlement__handout"),
        outstanding=Count("entitlement", filter=Q(entitlement__user__isnull=False, entitlement__handout__isnull=True)),
    ).order_by("sku")


def _check_stock(required: dict[int, int]) -> None:
    # Serialize withdrawals before reading balances. Lock in a consistent order for batches.
    items = list(Item.objects.select_for_update().filter(pk__in=required).order_by("pk"))
    balances = dict(inventory().filter(pk__in=required).values_list("pk", "stock"))
    for item in items:
        if balances[item.pk] < required[item.pk]:
            raise ValidationError(_("Insufficient stock for %(item)s.") % {"item": item})


@transaction.atomic
def adjust_stock(item: Item, delta: int, actor: UserProfile, reason: str) -> None:
    if not delta or not reason.strip():
        raise ValidationError(_("Enter a nonzero change and a reason."))
    if delta < 0:
        _check_stock({item.pk: -delta})
    StockAdjustment.objects.create(item=item, delta=delta, recorded_by=actor, reason=reason)


@transaction.atomic
def hand_out(recipient: UserProfile, selection: set[int], actor: UserProfile) -> None:
    entitlements = list(Entitlement.objects.select_for_update().filter(user=recipient, pk__in=selection).order_by("pk"))
    if not entitlements or len(entitlements) != len(selection):
        raise ValidationError(_("Select outstanding entitlements for this recipient."))
    if Handout.objects.filter(entitlement__in=entitlements).exists():
        raise ValidationError(_("A selected entitlement already has a handout. Please review the list."))

    _check_stock(Counter(entitlement.item_id for entitlement in entitlements))
    Handout.objects.bulk_create([Handout(entitlement=entitlement, handed_out_by=actor) for entitlement in entitlements])


def handout_code_png(user: UserProfile) -> bytes:
    code, _ = HandoutCode.objects.get_or_create(user=user)
    buffer = BytesIO()
    segno.make_qr(str(code.token)).save(buffer, kind="png", scale=6)
    return buffer.getvalue()


def send_notification(user_id: int, item_ids: list[int]) -> None:
    user = UserProfile.objects.filter(pk=user_id, is_active=True).first()
    if not user or not user.email:
        return
    items = Item.objects.in_bulk(item_ids)
    base = settings.PAGE_URL.rstrip("/")
    if "://" not in base:
        base = f"http://{base}"
    template = EmailTemplate.objects.get(name=EmailTemplate.STATUS_REWARDS)
    context = {
        "user": user,
        "items": [items[item_id] for item_id in item_ids],
        "rewards_url": base + reverse("rewards:index"),
        "qr_src": "cid:handout@evap",
    }
    mail = template.construct_mail(user.email, [], context, context)
    image = MIMEPart()
    image.set_content(
        handout_code_png(user),
        maintype="image",
        subtype="png",
        cid="<handout@evap>",
        disposition="inline",
        filename="collection.png",
    )
    mail.attach(image)
    mail.send()


@receiver(post_save, sender=RewardPointGranting)
def handle_granting(instance: RewardPointGranting, created: bool, raw: bool, **_kwargs) -> None:
    if raw or not created:
        return
    entitlements = grant_entitlements(instance)
    if entitlements:
        item_ids = [entitlement.item_id for entitlement in entitlements]
        transaction.on_commit(partial(send_notification, instance.user_profile_id, item_ids), robust=True)
