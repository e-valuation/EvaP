from unittest.mock import patch

import segno
from django.contrib.auth.models import Group
from django.test import override_settings
from django.urls import reverse
from django.utils.formats import date_format
from model_bakery import baker

from evap.evaluation.models import Evaluation, UserProfile
from evap.evaluation.tests.tools import WebTestWith200Check, make_manager
from evap.merchandise.models import Entitlement, Handout, HandoutCode, Item
from evap.merchandise.tests.utils import make_statuses
from evap.merchandise.tools import adjust_stock
from evap.rewards.models import RewardPointGranting
from evap.staff.tests.utils import WebTestStaffModeWith200Check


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


class TestCodeView(WebTestWith200Check):
    url = reverse("merchandise:code")

    @classmethod
    def setUpTestData(cls):
        cls.student = baker.make(UserProfile, email="recipient@institution.example.com")
        baker.make(Evaluation, participants=[cls.student])
        cls.test_users = [cls.student]

    @patch("evap.merchandise.tools.segno.make_qr", wraps=segno.make_qr)
    def test_code(self, make_qr):
        response = self.app.get(self.url, user=self.student)
        code = HandoutCode.objects.get(user=self.student)
        make_qr.assert_called_once_with(str(code.token))
        self.assertEqual(response.content_type, "image/png")
        self.assertIn("no-store", response.headers["Cache-Control"])


class TestScanView(MerchandiseViewMixin, WebTestWith200Check):
    url = reverse("merchandise:scan")

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.code = HandoutCode.objects.create(user=cls.student)
        cls.handout_url = reverse("merchandise:handout", args=[cls.code.token])

    def test_scan(self):
        self.app.get(self.url, user=self.student, status=403)
        self.app.get(self.url, user=make_manager(), status=403)
        form = self.app.get(self.url, user=self.actor).forms["scan-form"]
        for code in (str(self.code.token), str(self.code.token).upper()):
            form["code"] = code
            self.assertEqual(form.submit().location, self.handout_url)

    def test_invalid_codes(self):
        form = self.app.get(self.url, user=self.actor).forms["scan-form"]
        for code in ("", "z" * 36, "00000000-0000-0000-0000-000000000000", self.code.token.hex):
            with self.subTest(code=code):
                form["code"] = code
                self.assertContains(form.submit(), "Unknown handout ID")

    def test_inactive_recipient(self):
        self.student.is_active = False
        self.student.save()
        form = self.app.get(self.url, user=self.actor).forms["scan-form"]
        form["code"] = str(self.code.token)
        self.assertContains(form.submit(), "Unknown handout ID")
        self.app.get(self.handout_url, user=self.actor, status=404)


class TestUserHandoutView(MerchandiseViewMixin, WebTestStaffModeWith200Check):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.manager = make_manager()
        cls.manager.groups.add(Group.objects.get(name="Rewards manager"))
        cls.test_users = [cls.manager]
        cls.url = reverse("merchandise:user_handout", args=[cls.student.pk])

    def test_requires_manager_role(self):
        self.app.get(self.url, user=self.actor, status=403)


class TestHandoutView(MerchandiseViewMixin, WebTestWith200Check):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        code = HandoutCode.objects.create(user=cls.student)
        cls.url = reverse("merchandise:handout", args=[code.token])

    def test_handout(self):
        self.app.get(self.url, user=self.student, status=403)
        self.client.force_login(make_manager())
        self.assertEqual(self.client.post(self.url, {"entitlement": self.entitlement.pk}).status_code, 403)
        self.client.force_login(self.actor)
        page = self.client.get(self.url)
        self.assertEqual(page.context["available"], [(self.entitlement, 0)])
        earned = f"Earned {date_format(self.entitlement.earned_at, 'SHORT_DATETIME_FORMAT')}"
        self.assertContains(page, earned)
        adjust_stock(self.entitlement.item, 5, self.actor, "Delivery")
        response = self.client.post(self.url, {"entitlement": self.entitlement.pk}, follow=True)
        self.assertContains(response, "Successfully recorded handout.")
        record = Handout.objects.get()
        self.assertEqual(record.handed_out_by, self.actor)
        self.assertContains(response, earned)
        handed_out = date_format(record.handed_out_at, "SHORT_DATETIME_FORMAT")
        self.assertContains(response, f"Handed out {handed_out}", html=True)

    def test_rejects_invalid_selection(self):
        other = baker.make(UserProfile)
        baker.make(RewardPointGranting, user_profile=other, value=10)
        adjust_stock(self.entitlement.item, 1, self.actor, "Delivery")
        self.client.force_login(self.actor)
        for selection in ([], ["invalid"], [self.entitlement.pk, Entitlement.objects.get(user=other).pk]):
            with self.subTest(selection=selection):
                response = self.client.post(self.url, {"entitlement": selection})
                self.assertIn("entitlement", response.context["form"].errors)
                self.assertFalse(Handout.objects.exists())

    def test_confirm_several_handouts(self):
        baker.make(RewardPointGranting, user_profile=self.student, value=15)
        entitlements = list(Entitlement.objects.filter(user=self.student))
        for entitlement in entitlements:
            adjust_stock(entitlement.item, 1, self.actor, "Delivery")
        form = self.app.get(self.url, user=self.actor).forms["handout-form"]
        for index in range(len(entitlements)):
            form.get("entitlement", index=index).checked = True
        response = form.submit().follow()
        self.assertContains(response, "No outstanding entitlements.")
        self.assertEqual(Handout.objects.count(), 2)
