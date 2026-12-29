from datetime import date, timedelta

from django.test import override_settings
from django.urls import reverse
from django.utils.formats import date_format
from model_bakery import baker

from evap.evaluation.models import Course, Evaluation, Semester, UserProfile
from evap.evaluation.tests.tools import WebTest, make_manager
from evap.merchandise.models import Entitlement, Handout
from evap.merchandise.tests.utils import make_statuses
from evap.rewards.models import (
    RewardPointGranting,
    RewardPointRedemption,
    RewardPointRedemptionEvent,
    SemesterActivation,
)
from evap.rewards.tools import is_semester_activated, reward_points_of_user
from evap.staff.tests.utils import WebTestStaffMode, WebTestStaffModeWith200Check


class TestEventDeleteView(WebTestStaffMode):
    url = reverse("rewards:reward_point_redemption_event_delete")
    csrf_checks = False

    @classmethod
    def setUpTestData(cls):
        cls.manager = make_manager()

    def test_deletion_success(self):
        event = baker.make(RewardPointRedemptionEvent)
        self.app.post(self.url, params={"event_id": event.pk}, user=self.manager, status=200)
        self.assertFalse(RewardPointRedemptionEvent.objects.filter(pk=event.pk).exists())

    def test_deletion_failure(self):
        """try to delete event that can not be deleted, because people already redeemed points"""
        event = baker.make(RewardPointRedemptionEvent)
        baker.make(RewardPointRedemption, value=1, event=event)

        self.app.post(self.url, params={"event_id": event.pk}, user=self.manager, status=400)
        self.assertTrue(RewardPointRedemptionEvent.objects.filter(pk=event.pk).exists())


class TestIndexView(WebTest):
    csrf_checks = False
    url = reverse("rewards:index")

    @classmethod
    def setUpTestData(cls):
        cls.student = baker.make(UserProfile, email="student@institution.example.com")
        baker.make(Evaluation, participants=[cls.student])
        make_statuses()
        baker.make(RewardPointGranting, user_profile=cls.student, value=10)
        cls.event1 = baker.make(RewardPointRedemptionEvent, redeem_end_date=date.today() + timedelta(days=1))
        cls.event2 = baker.make(RewardPointRedemptionEvent, redeem_end_date=date.today() + timedelta(days=1))
        cls.event_with_step = baker.make(
            RewardPointRedemptionEvent, redeem_end_date=date.today() + timedelta(days=1), step=5
        )
        baker.make(RewardPointRedemption, user_profile=cls.student, event=cls.event1, value=5)

    def test_redeem_all_points(self):
        response = self.app.get(self.url, user=self.student)
        form = response.forms["reward-redemption-form"]
        form.set("form-0-points", 2)
        form.set("form-1-points", 3)
        response = form.submit().follow()
        self.assertContains(response, "You successfully redeemed your points.")
        self.assertEqual(0, reward_points_of_user(self.student))

    def test_redeem_too_many_points(self):
        response = self.app.get(self.url, user=self.student)
        form = response.forms["reward-redemption-form"]
        form.set("form-0-points", 3)
        form.set("form-1-points", 3)
        response = form.submit()
        self.assertContains(response, "have enough reward points.")
        self.assertEqual(5, reward_points_of_user(self.student))

    def test_redeem_zero_points(self):
        response = self.app.get(self.url, user=self.student)
        form = response.forms["reward-redemption-form"]
        response = form.submit()
        self.assertContains(response, "cannot redeem 0 points.")
        self.assertEqual(5, reward_points_of_user(self.student))

    def test_redeem_step(self):
        response = self.app.get(self.url, user=self.student)
        form = response.forms["reward-redemption-form"]
        form.set("form-2-points", 5)
        response = form.submit().follow()
        self.assertContains(response, "You successfully redeemed your points.")
        self.assertEqual(0, reward_points_of_user(self.student))

    def test_redeem_wrong_step(self):
        response = self.app.get(self.url, user=self.student)
        form = response.forms["reward-redemption-form"]
        form.set("form-2-points", 3)
        response = form.submit()
        self.assertContains(response, "this value is a multiple of step size 5")
        self.assertEqual(5, reward_points_of_user(self.student))

    def test_redeem_points_for_expired_event(self):
        """Regression test for #846"""
        response = self.app.get(self.url, user=self.student)
        form = response.forms["reward-redemption-form"]
        form.set("form-1-points", 1)
        RewardPointRedemptionEvent.objects.update(redeem_end_date=date.today() - timedelta(days=1))
        response = form.submit()
        self.assertEqual(5, reward_points_of_user(self.student))

    def test_inconsistent_previous_redemption_counts(self):
        self.assertEqual(1, RewardPointRedemption.objects.filter(user_profile=self.student).count())
        response1 = self.app.get(self.url, user=self.student)
        form1 = response1.forms["reward-redemption-form"]
        form1.set("form-1-points", 2)
        response2 = self.app.get(self.url, user=self.student)
        form2 = response2.forms["reward-redemption-form"]
        form2.set("form-1-points", 2)
        form1.submit()
        form2.submit(status=409)
        self.assertEqual(2, RewardPointRedemption.objects.filter(user_profile=self.student).count())

    @override_settings(MAX_REDEEMED_POINTS_PER_YEAR=8)
    def test_redeem_more_than_allowed(self):
        response = self.app.get(self.url, user=self.student)
        form = response.forms["reward-redemption-form"]
        form.set("form-0-points", 2)
        form.set("form-1-points", 3)
        response = form.submit()
        self.assertContains(response, "can redeem a maximum of")
        self.assertEqual(5, reward_points_of_user(self.student))

        form = response.forms["reward-redemption-form"]
        form.set("form-0-points", 2)
        form.set("form-1-points", 0)
        response = form.submit().follow()
        self.assertContains(response, "You successfully redeemed your points.")
        self.assertEqual(3, reward_points_of_user(self.student))

    def test_reward_collection(self):
        page = self.app.get(self.url, user=self.student)
        self.assertContains(page, "Show this QR code when collecting your rewards.")
        self.assertContains(page, "fa-lock-open text-primary", count=1)

        record = Handout.objects.create(entitlement=Entitlement.objects.get(user=self.student))
        page = self.app.get(self.url, user=self.student)
        self.assertContains(page, "fa-check text-success")
        self.assertContains(page, f"Collected on {date_format(record.handed_out_at, 'SHORT_DATE_FORMAT')}")
        self.assertNotContains(page, "Collect rewards")

    def test_max_status_points(self):
        baker.make(RewardPointGranting, user_profile=self.student, value=99)
        response = self.app.get(self.url, user=self.student)
        self.assertContains(response, "Your status points: 109")
        self.assertContains(response, "Your status: Gold")
        self.assertContains(response, "progress-bar width-percent-100")


class TestEventsView(WebTestStaffModeWith200Check):
    url = reverse("rewards:reward_point_redemption_events")

    @classmethod
    def setUpTestData(cls) -> None:
        cls.manager = make_manager()
        cls.test_users = [cls.manager]

        cls.redemption_event1 = baker.make(RewardPointRedemptionEvent, redeem_end_date=date.today() + timedelta(days=1))
        baker.make(RewardPointRedemptionEvent, redeem_end_date=date.today() + timedelta(days=1))

    def test_redemption_event_list(self) -> None:
        quantity = 2
        baker.make(
            RewardPointRedemption,
            event=self.redemption_event1,
            value=1,
            _quantity=quantity,
            _bulk_create=True,
        )
        response = self.app.get(self.url, user=self.test_users[0])

        self.assertInHTML(
            f'<td>{self.redemption_event1.name}</td><td><span class="fas fa-user"></span>{quantity}</td>', response.text
        )
        self.assertContains(response, str(self.redemption_event1.redeem_end_date))
        self.assertContains(response, str(self.redemption_event1.date))

        self.assertInHTML('<td><span class="fas fa-user"></span>0</td>', response.text)


class TestEventCreateView(WebTestStaffMode):
    url = reverse("rewards:reward_point_redemption_event_create")

    @classmethod
    def setUpTestData(cls):
        cls.manager = make_manager()

    def test_create_redemption_event(self):
        """submits a newly created redemption event and checks that the event has been created"""
        self.assertEqual(RewardPointRedemptionEvent.objects.count(), 0)
        response = self.app.get(self.url, user=self.manager)

        form = response.forms["reward-point-redemption-event-form"]
        form.set("name_de", "Test3Event_de")
        form.set("name_en", "Test3Event_en")
        form.set("date", "2014-12-10")
        form.set("redeem_end_date", "2014-11-20")

        response = form.submit()
        self.assertRedirects(response, reverse("rewards:reward_point_redemption_events"))
        self.assertEqual(RewardPointRedemptionEvent.objects.count(), 1)


class TestEventEditView(WebTestStaffMode):
    @classmethod
    def setUpTestData(cls):
        cls.manager = make_manager()
        cls.event = baker.make(RewardPointRedemptionEvent, name_en="old name", name_de="alter Name")
        cls.url = reverse("rewards:reward_point_redemption_event_edit", args=[cls.event.pk])

    def test_edit_redemption_event(self):
        """submits a newly created redemption event and checks that the event has been created"""
        response = self.app.get(self.url, user=self.manager)

        form = response.forms["reward-point-redemption-event-form"]
        form.set("name_en", "new name")
        form.set("name_de", "neuer Name")

        response = form.submit()
        self.assertRedirects(response, reverse("rewards:reward_point_redemption_events"))
        self.assertEqual(RewardPointRedemptionEvent.objects.get(pk=self.event.pk).name_en, "new name")
        self.assertEqual(RewardPointRedemptionEvent.objects.get(pk=self.event.pk).name_de, "neuer Name")


class TestEventExportView(WebTestStaffModeWith200Check):
    @classmethod
    def setUpTestData(cls):
        cls.test_users = [make_manager()]
        event = baker.make(RewardPointRedemptionEvent, redeem_end_date=date.today() + timedelta(days=1))
        baker.make(RewardPointRedemption, value=1, event=event)
        cls.url = f"/rewards/reward_point_redemption_event/{event.pk}/export"


class TestPointsExportView(WebTestStaffModeWith200Check):
    @classmethod
    def setUpTestData(cls):
        cls.test_users = [make_manager()]
        cls.url = reverse("rewards:reward_points_export")

        cls.student = baker.make(UserProfile, email="student@institution.example.com")
        cls.event = baker.make(RewardPointRedemptionEvent, redeem_end_date=date.today() + timedelta(days=1))

    # This need to be multiple grantings and redemptions, to test for
    # the following problem: https://github.com/e-valuation/EvaP/issues/2478
    def test_positive_points(self):
        baker.make(RewardPointGranting, user_profile=self.student, value=5)
        baker.make(RewardPointGranting, user_profile=self.student, value=7)
        baker.make(RewardPointRedemption, user_profile=self.student, event=self.event, value=3)
        baker.make(RewardPointRedemption, user_profile=self.student, event=self.event, value=4)

        response = self.app.get(self.url, user=self.test_users[0], status=200)
        self.assertIn("student@institution.example.com;5", response)

    def test_zero_points(self):
        baker.make(RewardPointGranting, user_profile=self.student, value=5)
        baker.make(RewardPointGranting, user_profile=self.student, value=10)
        baker.make(RewardPointRedemption, user_profile=self.student, event=self.event, value=5)
        baker.make(RewardPointRedemption, user_profile=self.student, event=self.event, value=2)
        baker.make(RewardPointRedemption, user_profile=self.student, event=self.event, value=8)

        response = self.app.get(self.url, user=self.test_users[0], status=200)
        self.assertNotIn("student@institution.example.com", response)


@override_settings(
    REWARD_POINTS=[
        (1 / 3, 1),
        (2 / 3, 2),
        (3 / 3, 3),
    ]
)
class TestSemesterActivationView(WebTestStaffMode):
    csrf_checks = False

    @classmethod
    def setUpTestData(cls):
        cls.manager = make_manager()
        cls.semester = baker.make(Semester)
        cls.student = baker.make(UserProfile, email="student@institution.example.com")
        course = baker.make(Course, semester=cls.semester)
        cls.evaluation = baker.make(
            Evaluation,
            state=Evaluation.State.IN_EVALUATION,
            participants=[cls.student],
            voters=[cls.student],
            course=course,
        )

        cls.url = reverse("rewards:semester_activation_edit", args=[cls.semester.pk])

    def test_invalid(self):
        baker.make(SemesterActivation, semester=self.semester, is_active=False)
        self.app.post(self.url, user=self.manager, params={"activation_status": "invalid"}, status=400)
        self.assertFalse(is_semester_activated(self.semester))
        self.app.post(self.url, user=self.manager, status=400)
        self.assertFalse(is_semester_activated(self.semester))

    def test_activate(self):
        baker.make(SemesterActivation, semester=self.semester, is_active=False)
        self.app.post(self.url, user=self.manager, params={"activation_status": "on"})
        self.assertTrue(is_semester_activated(self.semester))

    def test_deactivate(self):
        baker.make(SemesterActivation, semester=self.semester, is_active=True)
        self.app.post(self.url, user=self.manager, params={"activation_status": "off"})
        self.assertFalse(is_semester_activated(self.semester))

    def test_activate_after_voting(self):
        baker.make(SemesterActivation, semester=self.semester, is_active=False)
        self.assertEqual(0, reward_points_of_user(self.student))
        response = self.app.post(self.url, user=self.manager, params={"activation_status": "on"}).follow()
        self.assertContains(response, "3 reward points were granted")
        self.assertEqual(3, reward_points_of_user(self.student))
