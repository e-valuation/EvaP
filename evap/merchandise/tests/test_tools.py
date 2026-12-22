from django.test import override_settings
from model_bakery import baker

from evap.evaluation.models import Semester, UserProfile
from evap.evaluation.tests.tools import TestCase
from evap.merchandise.models import Entitlement, Status, StockAdjustment
from evap.merchandise.tests.utils import make_statuses
from evap.rewards.models import RewardPointGranting


class TestEntitlements(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_statuses()

    def test_only_newly_crossed_statuses(self):
        user = baker.make(UserProfile)
        semester = baker.make(Semester)
        # Historical points count toward progress even if no entitlement exists for the first status.
        RewardPointGranting.objects.bulk_create([RewardPointGranting(user_profile=user, semester=semester, value=10)])
        granting = baker.make(RewardPointGranting, user_profile=user, semester=semester, value=25)

        self.assertEqual(
            list(
                Entitlement.objects.order_by("threshold_at_granting").values_list("threshold_at_granting", "earned_at")
            ),
            [(25, granting.granting_time), (35, granting.granting_time)],
        )
        self.assertFalse(StockAdjustment.objects.exists())

    def test_excluded_grantings(self):
        user = baker.make(UserProfile)
        excluded = baker.make(Semester)
        with override_settings(STATUS_POINTS_EXCLUDED_SEMESTERS=[excluded.pk]):
            baker.make(RewardPointGranting, user_profile=user, semester=excluded, value=50)
            baker.make(RewardPointGranting, user_profile=user, value=50, contributes_to_status=False)
            self.assertFalse(Entitlement.objects.exists())
            baker.make(RewardPointGranting, user_profile=user, value=10)
        self.assertEqual(Entitlement.objects.get().threshold_at_granting, 10)

    def test_lowering_threshold_is_not_retroactive(self):
        user = baker.make(UserProfile)
        baker.make(RewardPointGranting, user_profile=user, value=8)
        Status.objects.filter(threshold=10).update(threshold=7)
        baker.make(RewardPointGranting, user_profile=user, value=1)
        self.assertFalse(Entitlement.objects.filter(user=user).exists())
