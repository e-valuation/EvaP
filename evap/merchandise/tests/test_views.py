from django.contrib.auth.models import Group
from django.test import override_settings
from django.urls import reverse
from model_bakery import baker

from evap.evaluation.models import UserProfile
from evap.evaluation.tests.tools import WebTestWith200Check
from evap.merchandise.models import Entitlement, Item
from evap.merchandise.tests.utils import make_statuses
from evap.merchandise.tools import adjust_stock
from evap.rewards.models import RewardPointGranting


class RewardsManagerMixin:
    @classmethod
    def setUpTestData(cls):
        cls.actor = baker.make(
            UserProfile, email="actor@institution.example.com", groups=[Group.objects.get(name="Rewards manager")]
        )
        cls.test_users = [cls.actor]


class MerchandiseViewMixin(RewardsManagerMixin):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_statuses()
        cls.student = baker.make(UserProfile, email="recipient@institution.example.com")
        baker.make(RewardPointGranting, user_profile=cls.student, value=10)
        cls.entitlement = Entitlement.objects.get(user=cls.student)


class TestIndexView(MerchandiseViewMixin, WebTestWith200Check):
    url = reverse("merchandise:index")

    def test_index(self):
        page = self.app.get(self.url, user=self.actor)
        self.assertContains(page, self.entitlement.item.sku)


class TestAddItemView(MerchandiseViewMixin, WebTestWith200Check):
    url = reverse("merchandise:add_item")

    def test_add_item(self):
        form = self.app.get(self.url, user=self.actor).forms["merchandise-form"]
        form["sku"] = "A1"
        form["name_en"] = "Notebook"
        form["name_de"] = "Notebook"
        self.assertContains(form.submit().follow(), "Successfully created item.")
        self.assertTrue(Item.objects.filter(sku="A1").exists())


class TestEditItemView(MerchandiseViewMixin, WebTestWith200Check):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.url = reverse("merchandise:edit_item", args=[cls.entitlement.item_id])

    def test_edit_item(self):
        form = self.app.get(self.url, user=self.actor).forms["merchandise-form"]
        form["name_en"] = "Logo sticker"
        self.assertContains(form.submit().follow(), "Successfully updated item.")
        self.assertEqual(Item.objects.get(pk=self.entitlement.item_id).name_en, "Logo sticker")


class TestStockView(MerchandiseViewMixin, WebTestWith200Check):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.url = reverse("merchandise:stock", args=[cls.entitlement.item_id])

    def test_adjustment(self):
        form = self.app.get(self.url, user=self.actor).forms["merchandise-form"]
        form["delta"] = -1
        form["reason"] = "Loss"
        self.assertContains(form.submit(), "Insufficient stock")
        form["delta"] = 4
        form["reason"] = "Delivery"
        response = form.submit().follow()
        self.assertContains(response, "Successfully updated stock.")
        self.assertContains(response, "Delivery")

    @override_settings(MERCHANDISE_PAGE_SIZE=1)
    def test_adjustment_pagination(self):
        for reason in ("First delivery", "Second delivery"):
            adjust_stock(self.entitlement.item, 1, self.actor, reason)
        page = self.app.get(self.url, user=self.actor)
        self.assertContains(page, "Second delivery")
        self.assertNotContains(page, "First delivery")
        self.assertContains(page.click("^2$"), "First delivery")
