from django.core.exceptions import ValidationError
from django.test import override_settings
from model_bakery import baker

from evap.evaluation.models import Semester, UserProfile
from evap.evaluation.tests.tools import TestCase
from evap.merchandise.models import Entitlement, Handout, Status, StockAdjustment
from evap.merchandise.tests.utils import make_statuses
from evap.merchandise.tools import adjust_stock, entitlements_with_handout, hand_out, inventory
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


class TestInventory(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_statuses()
        cls.actor, cls.user = baker.make(UserProfile, _quantity=2)
        baker.make(RewardPointGranting, user_profile=cls.user, value=25)
        cls.first, cls.second = entitlements_with_handout().filter(user=cls.user)
        adjust_stock(cls.first.item, 5, cls.actor, "Delivery")

    def test_stock_counts_handouts_even_after_account_deletion(self):
        hand_out(self.user, {self.first.pk}, self.actor)
        with self.assertRaises(ValidationError):
            hand_out(self.user, {self.first.pk}, self.actor)
        with self.assertRaises(ValidationError):
            adjust_stock(self.first.item, -5, self.actor, "Loss")
        self.assertEqual(StockAdjustment.objects.count(), 1)
        self.assertEqual(inventory().get(pk=self.first.item_id).stock, 4)
        self.assertEqual(inventory().get(pk=self.second.item_id).outstanding, 1)
        self.user.delete()
        self.assertEqual(inventory().get(pk=self.first.item_id).stock, 4)
        self.assertEqual(inventory().get(pk=self.second.item_id).outstanding, 0)
        self.assertIsNone(Handout.objects.get().entitlement.user)

    def test_batch_with_shared_item(self):
        self.second.item = self.first.item
        self.second.save()
        selection = {self.first.pk, self.second.pk}
        adjust_stock(self.first.item, -4, self.actor, "Loss")
        with self.assertRaises(ValidationError):
            hand_out(self.user, selection, self.actor)
        self.assertFalse(Handout.objects.exists())
        adjust_stock(self.first.item, 1, self.actor, "Delivery")
        hand_out(self.user, selection, self.actor)
        self.assertEqual(Handout.objects.count(), 2)
        self.assertEqual(StockAdjustment.objects.count(), 3)
        item = inventory().get(pk=self.first.item_id)
        self.assertEqual(item.stock, 0)
        self.assertEqual(item.outstanding, 0)
