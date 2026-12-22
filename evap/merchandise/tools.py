from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, TypedDict

from django.conf import settings
from django.db.models import F, QuerySet, Sum

from evap.evaluation.models import UserProfile
from evap.merchandise.models import Entitlement, Status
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
