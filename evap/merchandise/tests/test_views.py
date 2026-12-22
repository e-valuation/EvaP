from datetime import timedelta
from unittest.mock import patch

import segno
import xlrd
from django.contrib.auth.models import Group
from django.forms import model_to_dict
from django.test import override_settings
from django.urls import reverse
from django.utils.formats import date_format
from model_bakery import baker

from evap.evaluation.models import Evaluation, UserProfile
from evap.evaluation.tests.tools import WebTest, WebTestWith200Check, make_manager
from evap.merchandise.models import Entitlement, Handout, HandoutCode, Item, Status
from evap.merchandise.tests.utils import make_statuses
from evap.merchandise.tools import adjust_stock, hand_out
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
        self.assertContains(page, reverse("merchandise:edit_status", args=[self.entitlement.status_id]))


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


class TestAddStatusView(RewardsManagerMixin, WebTestWith200Check):
    url = reverse("merchandise:add_status")

    def test_create_initial_status(self):
        self.client.force_login(self.actor)
        item = baker.make(Item)
        data = {"threshold": 0, "name_en": "Sky", "name_de": "Sky", "color1": "#008855", "color2": "#008866"}
        self.assertIn("item", self.client.post(self.url, data | {"item": item.pk}).context["form"].errors)
        self.assertRedirects(self.client.post(self.url, data), reverse("merchandise:index"))
        self.assertIsNone(Status.objects.get(threshold=0).item)

    def test_add_status_without_item(self):
        self.client.force_login(self.actor)
        student = baker.make(UserProfile, email="recipient@institution.example.com")
        baker.make(Evaluation, participants=[student])
        data = {"threshold": 11, "name_en": "Jade", "name_de": "Jade", "color1": "#008855", "color2": "#008866"}
        self.assertIn("color1", self.client.post(self.url, data | {"color1": "invalid"}).context["form"].errors)
        self.assertContains(self.client.post(self.url, data, follow=True), "Successfully created status.")
        self.assertIn("threshold", self.client.post(self.url, data).context["form"].errors)
        baker.make(RewardPointGranting, user_profile=student, value=11)
        self.assertFalse(Entitlement.objects.filter(user=student).exists())
        self.client.force_login(student)
        self.assertContains(self.client.get(reverse("rewards:index")), "Your status: Jade")


class TestEditStatusView(MerchandiseViewMixin, WebTestWith200Check):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        baker.make(Evaluation, participants=[cls.student])
        cls.url = reverse("merchandise:edit_status", args=[cls.entitlement.status_id])

    def test_edit_status(self):
        self.client.force_login(self.actor)
        status = self.entitlement.status
        item = Item.objects.get(sku="STATUS-25")
        data = model_to_dict(status) | {"item": item.pk, "threshold": 12, "name_en": "Jade", "color1": "#008855"}
        self.assertContains(self.client.post(self.url, data, follow=True), "Successfully updated status.")
        self.entitlement.refresh_from_db()
        self.assertEqual(self.entitlement.status.name_en, "Jade")
        self.assertEqual(self.entitlement.threshold_at_granting, 10)
        self.assertNotEqual(self.entitlement.item, item)
        baker.make(RewardPointGranting, user_profile=self.student, value=2)
        self.assertEqual(Entitlement.objects.get(user=self.student), self.entitlement)

        user = baker.make(UserProfile)
        baker.make(RewardPointGranting, user_profile=user, value=12)
        self.assertEqual(Entitlement.objects.get(user=user).item, item)
        self.client.force_login(self.student)
        page = self.client.get(reverse("rewards:index"))
        self.assertContains(page, "Your status: Jade")
        self.assertContains(page, "#008855")
        self.assertContains(page, self.entitlement.item.name)

    def test_initial_status_stays_at_zero_without_an_item(self):
        self.client.force_login(self.actor)
        status = Status.objects.get(threshold=0)
        url = reverse("merchandise:edit_status", args=[status.pk])
        data = model_to_dict(status) | {"threshold": 1, "item": self.entitlement.item_id, "name_en": "Sky"}
        self.assertRedirects(self.client.post(url, data), reverse("merchandise:index"))
        status.refresh_from_db()
        self.assertEqual(status.name_en, "Sky")
        self.assertEqual(status.threshold, 0)
        self.assertIsNone(status.item)


class TestDeleteStatusView(MerchandiseViewMixin, WebTest):
    def test_delete_status(self):
        status = Status.objects.get(threshold=25)
        url = reverse("merchandise:delete_status", args=[status.pk])
        self.client.force_login(self.student)
        self.assertEqual(self.client.post(url).status_code, 403)

        self.client.force_login(self.actor)
        self.assertNotContains(self.client.get(reverse("merchandise:add_status")), "Delete status")
        page = self.client.get(reverse("merchandise:edit_status", args=[status.pk]))
        self.assertContains(page, f'action="{url}"')
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertContains(self.client.post(url, follow=True), "Successfully deleted status.")
        self.assertFalse(Status.objects.filter(pk=status.pk).exists())
        self.assertTrue(Item.objects.filter(pk=status.item_id).exists())

    def test_cannot_delete_initial_status_or_status_with_entitlements(self):
        self.client.force_login(self.actor)
        for status, reason in (
            (Status.objects.get(threshold=0), "The initial status cannot be deleted"),
            (self.entitlement.status, "existing entitlements"),
        ):
            with self.subTest(status=status):
                page = self.app.get(reverse("merchandise:edit_status", args=[status.pk]), user=self.actor)
                self.assertContains(page, reason)
                self.assertIsNotNone(page.html.find("button", string="Delete status", disabled=True))
                url = reverse("merchandise:delete_status", args=[status.pk])
                self.assertNotContains(page, f'action="{url}"')
                self.assertEqual(self.client.post(url).status_code, 400)
                self.assertTrue(Status.objects.filter(pk=status.pk).exists())


class TestHandoutLogView(MerchandiseViewMixin, WebTestWith200Check):
    url = reverse("merchandise:handout_log")

    def test_handout_log(self):
        self.client.force_login(self.actor)
        self.entitlement.earned_at -= timedelta(days=1)
        self.entitlement.save(update_fields=["earned_at"])
        adjust_stock(self.entitlement.item, 5, self.actor, "Delivery")
        hand_out(self.student, {self.entitlement.pk}, self.actor)
        record = Handout.objects.get()
        Status.objects.filter(pk=self.entitlement.status_id).update(threshold=15)
        date = record.handed_out_at.date()
        filters = {"start_date": date, "end_date": date, "item": self.entitlement.item_id, "actor": self.actor.pk}
        response = self.client.get(self.url, filters)
        self.assertContains(response, str(self.entitlement.item))
        self.assertContains(response, date_format(self.entitlement.earned_at, "SHORT_DATETIME_FORMAT"))
        self.assertContains(response, date_format(record.handed_out_at, "SHORT_DATETIME_FORMAT"))
        self.assertEqual(response.context["totals"][0].units, 1)
        self.assertContains(self.client.get(self.url, {"start_date": date + timedelta(days=1)}), "No matching handouts")
        response = self.client.get(self.url, filters | {"export": 1})
        sheet = xlrd.open_workbook(file_contents=response.content).sheet_by_index(0)
        self.assertEqual(sheet.row_values(0)[2:4], ["Item name", "SKU"])
        row = sheet.row_values(1)
        self.assertEqual(row[2:4], [self.entitlement.item.name, self.entitlement.item.sku])
        self.assertEqual(row[4], 10)
        self.assertEqual(row[6], self.student.email)

    @override_settings(MERCHANDISE_PAGE_SIZE=1)
    def test_filter_and_export_multiple_items_and_actors(self):
        self.client.force_login(self.actor)
        baker.make(RewardPointGranting, user_profile=self.student, value=25)
        first, second, third = Entitlement.objects.order_by("threshold_at_granting")
        other_actor = baker.make(UserProfile)
        included = [
            Handout.objects.create(entitlement=first, handed_out_by=self.actor),
            Handout.objects.create(entitlement=second, handed_out_by=other_actor),
        ]
        Handout.objects.create(entitlement=third, handed_out_by=self.actor)
        baker.make(RewardPointGranting, user_profile=baker.make(UserProfile), value=10)
        Handout.objects.create(
            entitlement=Entitlement.objects.exclude(user=self.student).get(), handed_out_by=baker.make(UserProfile)
        )

        filters = {"item": [first.item_id, second.item_id], "actor": [self.actor.pk, other_actor.pk]}
        response = self.client.get(self.url, filters)
        self.assertEqual(list(response.context["page"]), [included[1]])
        second_page = self.client.get(self.url, filters | {"page": 2})
        self.assertEqual(list(second_page.context["page"]), [included[0]])
        self.assertCountEqual(
            [(total.pk, total.units, total.last_handout_at) for total in response.context["totals"]],
            [(record.entitlement.item_id, 1, record.handed_out_at) for record in included],
        )
        response = self.client.get(self.url, filters | {"export": 1})
        sheet = xlrd.open_workbook(file_contents=response.content).sheet_by_index(0)
        self.assertCountEqual(sheet.col_values(0, start_rowx=1), [record.pk for record in included])

    def test_totals_group_by_item_across_label_changes(self):
        self.client.force_login(self.actor)
        item = self.entitlement.item
        adjust_stock(item, 2, self.actor, "Delivery")
        hand_out(self.student, {self.entitlement.pk}, self.actor)
        item.name_en = "Updated label"
        item.save()
        user = baker.make(UserProfile)
        baker.make(RewardPointGranting, user_profile=user, value=10)
        hand_out(user, {Entitlement.objects.get(user=user).pk}, self.actor)
        response = self.client.get(self.url)
        (total,) = response.context["totals"]
        self.assertEqual(total.units, 2)
        self.assertEqual(total.last_handout_at, Handout.objects.get(entitlement__user=user).handed_out_at)
