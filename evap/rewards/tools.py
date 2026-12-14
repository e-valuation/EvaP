import logging
from dataclasses import dataclass
from functools import cache

from django.conf import settings
from django.contrib import messages
from django.core.signals import setting_changed
from django.db import models
from django.db.models import Sum
from django.dispatch import receiver
from django.http import HttpRequest
from django.utils.translation import get_language, ngettext
from django.utils.translation import gettext as _

from evap.evaluation.models import Evaluation, Semester, UserProfile
from evap.evaluation.tools import inside_transaction
from evap.rewards.models import RewardPointGranting, RewardPointRedemption, SemesterActivation

logger = logging.getLogger(__name__)


def can_reward_points_be_used_by(user: UserProfile) -> bool:
    return not user.is_external and user.is_participant


def reward_points_of_user(user: UserProfile) -> int:
    count = 0
    for granting in user.reward_point_grantings.all():
        count += granting.value
    for redemption in user.reward_point_redemptions.all():
        count -= redemption.value

    return count


def redeemed_points_of_user(user: UserProfile) -> int:
    return RewardPointRedemption.objects.filter(user_profile=user).aggregate(Sum("value"))["value__sum"] or 0


@cache
def reward_points_progress_bar_steps() -> tuple[tuple[float, int] | tuple[float], ...]:
    steps: list[tuple[float, int] | tuple[float]] = list(settings.REWARD_POINTS)
    # always show 0% and 100% on progress bar
    for value in [0, 1]:
        if not any(step[0] == value for step in steps):
            steps.append((value,))
    return tuple(steps)


def is_semester_activated(semester: Semester) -> bool:
    return SemesterActivation.objects.filter(semester=semester, is_active=True).exists()


def deactivate_semester(semester: Semester) -> None:
    SemesterActivation.objects.filter(semester=semester).update(is_active=False)


def grant_reward_points_if_eligible(user: UserProfile, semester: Semester) -> tuple[RewardPointGranting | None, bool]:
    if not can_reward_points_be_used_by(user):
        return None, False
    if not is_semester_activated(semester):
        return None, False
    # does the user have at least one required evaluation in this semester?
    required_evaluations = Evaluation.objects.filter(participants=user, course__semester=semester, is_rewarded=True)
    if not required_evaluations.exists():
        return None, False

    # How many points have been granted to this user vs how many should they have (this semester)
    # Points not contributing to status are considered as extra points, they don't prevent usual grantings
    granted_points = (
        RewardPointGranting.objects.filter(user_profile=user, semester=semester, contributes_to_status=True).aggregate(
            Sum("value")
        )["value__sum"]
        or 0
    )
    progress = float(required_evaluations.filter(voters=user).count()) / float(required_evaluations.count())
    target_points = max((points for threshold, points in settings.REWARD_POINTS if threshold <= progress), default=0)
    missing_points = target_points - granted_points

    if missing_points > 0:
        granting = RewardPointGranting.objects.create(user_profile=user, semester=semester, value=missing_points)
        return granting, progress >= 1.0
    return None, False


def grant_eligible_reward_points_for_semester(request: HttpRequest, semester: Semester) -> None:
    users = UserProfile.objects.filter(evaluations_voted_for__course__semester=semester)
    reward_point_sum = 0
    for user in users:
        granting, _ = grant_reward_points_if_eligible(user, semester)
        if granting:
            reward_point_sum += granting.value
    if reward_point_sum:
        message = ngettext(
            "{count} reward point was granted on already completed questionnaires.",
            "{count} reward points were granted on already completed questionnaires.",
            reward_point_sum,
        ).format(count=reward_point_sum)
        messages.success(request, message)


@dataclass
class StatusPointsProgress:
    @dataclass
    class Status:
        points: int  # points required for this status
        name: str
        reward: str
        color1: str  # first color for the gradient
        color2: str  # second color for the gradient

    max_status_points: int
    statuses: list[Status]
    current_status: Status | None = None
    earned_points: int = 0

    @staticmethod
    def make_for(user: UserProfile) -> "StatusPointsProgress | None":
        if not settings.STATUS_POINTS:
            return None

        language = get_language()

        statuses = [
            StatusPointsProgress.Status(
                points=points, name=name[language], reward=reward[language], color1=color1, color2=color2
            )
            for points, name, reward, color1, color2 in settings.STATUS_POINTS
        ]
        max_status_points = max(status.points for status in statuses)

        query = (
            RewardPointGranting.objects.filter(user_profile=user, contributes_to_status=True)
            .exclude(semester__id__in=settings.STATUS_POINTS_EXCLUDED_SEMESTERS)
            .aggregate(Sum("value"))
        )
        earned_points = query["value__sum"] or 0
        current_status = max(
            (status for status in statuses if status.points <= earned_points),
            key=lambda status: status.points,
        )

        return StatusPointsProgress(
            max_status_points=max_status_points,
            statuses=statuses,
            current_status=current_status,
            earned_points=earned_points,
        )


@dataclass
class UserSemesterRewardsStats:
    number_of_required_evaluations: int
    number_of_required_evaluations_voted_for: int
    number_of_optional_evaluations: int
    number_of_optional_evaluations_voted_for: int
    earned_reward_points: int

    @staticmethod
    def make_for(user: UserProfile, semester: Semester) -> "UserSemesterRewardsStats":
        query = RewardPointGranting.objects.filter(semester=semester, user_profile=user).aggregate(Sum("value"))
        return UserSemesterRewardsStats(
            semester.evaluations.filter(participants=user, is_rewarded=True).count(),
            semester.evaluations.filter(voters=user, is_rewarded=True).count(),
            semester.evaluations.filter(participants=user, is_rewarded=False).count(),
            semester.evaluations.filter(voters=user, is_rewarded=False).count(),
            query["value__sum"] or 0,
        )


def user_rewards_stats(user: UserProfile) -> dict[Semester, UserSemesterRewardsStats]:
    return {
        semester: UserSemesterRewardsStats.make_for(user, semester)
        for semester in Semester.objects.all()
        if semester.evaluations.filter(participants=user, is_rewarded=True).exists()
    }


# Signal handlers


@receiver(setting_changed)
def clear_reward_points_progress_bar_steps_cache(setting: str, **_kwargs) -> None:
    if setting == "REWARD_POINTS":
        reward_points_progress_bar_steps.cache_clear()


@receiver(Evaluation.evaluation_evaluated)
def grant_reward_points_after_evaluate(request: HttpRequest, semester: Semester, **_kwargs) -> None:
    assert isinstance(request.user, UserProfile)
    user_status_points_progress = StatusPointsProgress.make_for(request.user)
    old_status = user_status_points_progress.current_status if user_status_points_progress else None

    granting, completed_evaluation = grant_reward_points_if_eligible(request.user, semester)
    if granting:
        message = ngettext(
            "You just earned {count} reward point for this semester.",
            "You just earned {count} reward points for this semester.",
            granting.value,
        ).format(count=granting.value)

        if completed_evaluation:
            message += " " + _("You now received all possible reward points for this semester. Great!")
        elif (
            Evaluation.objects.filter(participants=request.user, course__semester=semester, is_rewarded=True)
            .exclude(state__gte=Evaluation.State.EVALUATED, voters=request.user)
            .exists()
        ):
            # at least one evaluation exists that the user hasn't evaluated and is not past its evaluation period
            message += " " + _("We're looking forward to receiving feedback for your other evaluations as well.")

        messages.success(request, message)

        user_status_points_progress = StatusPointsProgress.make_for(request.user)
        new_status = user_status_points_progress.current_status if user_status_points_progress else None

        if old_status and new_status and old_status.name != new_status.name:
            messages.success(
                request, _("You reached a new status: {status}. Congratulations!").format(status=new_status.name)
            )


@receiver(models.signals.m2m_changed, sender=Evaluation.participants.through)
def grant_reward_points_on_participation_change(instance, action: str, reverse: bool, pk_set, **_kwargs) -> None:
    # if users do not need to evaluate anymore, they may have earned reward points
    if action == "post_remove":
        grantings: list[RewardPointGranting] = []

        if reverse:
            # one or more evaluations got removed from a participant
            user = instance

            for semester in Semester.objects.filter(courses__evaluations__pk__in=pk_set):
                granting, __ = grant_reward_points_if_eligible(user, semester)
                if granting:
                    assert not grantings
                    grantings = [granting]
        else:
            # one or more participants got removed from an evaluation
            evaluation = instance

            for user in UserProfile.objects.filter(pk__in=pk_set):
                granting, __ = grant_reward_points_if_eligible(user, evaluation.course.semester)
                if granting:
                    grantings.append(granting)

        if grantings:
            RewardPointGranting.granted_by_participation_removal.send(sender=RewardPointGranting, grantings=grantings)


@receiver(models.signals.pre_delete, sender=Evaluation)
def grant_reward_points_on_evaluation_delete(instance: Evaluation, **_kwargs) -> None:
    if not inside_transaction():
        # This will always be true in a django TestCase, so our tests can't meaningfully catch calls that are not
        # wrapped in a transaction. Requiring a transaction is a precaution so that an (unlikely) failing .delete()
        # execution afterwards doesn't leave us in half-deleted state. Chances are, if deletion fails, staff users
        # will still want to delete the instance.
        # Currently, only staff:evaluation_delete and staff:semester_delete call .delete()
        logger.error("Called while not inside transaction")

    grantings = []

    participants = list(instance.participants.all())
    instance.participants.clear()
    for user in participants:
        granting, __ = grant_reward_points_if_eligible(user, instance.course.semester)
        if granting:
            grantings.append(granting)

    if grantings:
        RewardPointGranting.granted_by_evaluation_deletion.send(sender=RewardPointGranting, grantings=grantings)
