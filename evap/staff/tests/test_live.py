from datetime import date, datetime

from model_bakery import baker
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.expected_conditions import (
    element_to_be_clickable,
    invisibility_of_element_located,
    visibility_of_element_located,
)

from evap.evaluation.models import (
    Contribution,
    Course,
    Evaluation,
    Program,
    Question,
    QuestionAssignment,
    Questionnaire,
    QuestionType,
    Semester,
    TextAnswer,
    UserProfile,
)
from evap.evaluation.tests.tools import LiveServerTest, classes_of_element, get_open_modals


class EvaluationEditLiveTest(LiveServerTest):
    def test_submit_changes_form_data(self):
        """Regression test for #1769"""

        responsible = baker.make(UserProfile)
        evaluation = baker.make(
            Evaluation,
            course=baker.make(Course, programs=[baker.make(Program)], responsibles=[responsible]),
            vote_start_datetime=datetime(2099, 1, 1, 0, 0),
            vote_end_date=date(2099, 12, 31),
            main_language="en",
        )

        general_questionnaire = baker.make(
            Questionnaire,
            question_assignments=[baker.make(QuestionAssignment, question__type=QuestionType.POSITIVE_LIKERT)],
        )
        evaluation.general_contribution.questionnaires.set([general_questionnaire])

        contribution1 = baker.make(
            Contribution,
            evaluation=evaluation,
            contributor=responsible,
            order=0,
            role=Contribution.Role.CONTRIBUTOR,
            textanswer_visibility=Contribution.TextAnswerVisibility.OWN_TEXTANSWERS,
        )
        baker.make(
            Contribution,
            evaluation=evaluation,
            contributor=baker.make(UserProfile),
            order=1,
            role=Contribution.Role.EDITOR,
        )

        with self.enter_staff_mode():
            self.selenium.get(self.reverse("staff:evaluation_edit", args=[evaluation.pk]))

        row = self.wait.until(visibility_of_element_located((By.CSS_SELECTOR, "#id_contributions-0-contributor")))
        tomselect_options = row.get_property("tomselect")["options"]
        manager_text = "manager (manager@institution.example.com)"
        manager_options = [key for key, value in tomselect_options.items() if value["text"] == manager_text]
        self.assertEqual(len(manager_options), 1)
        self.selenium.execute_script(
            f"""let tomselect = document.querySelector("#id_contributions-0-contributor").tomselect;
            tomselect.setValue("{manager_options[0]}");"""
        )

        submit_btn = self.wait.until(
            element_to_be_clickable((By.XPATH, "//button[@name='operation' and @value='save']"))
        )

        editor_labels = self.selenium.find_elements(By.XPATH, "//label[contains(text(), 'Editor')]")
        own_and_general_labels = self.selenium.find_elements(By.XPATH, "//label[contains(text(), 'Own and general')]")
        editor_labels[0].click()
        own_and_general_labels[0].click()

        with self.enter_staff_mode():
            submit_btn.click()

        contribution1.refresh_from_db()

        self.assertEqual(contribution1.contributor_id, self.manager.id)
        self.assertEqual(contribution1.order, 0)
        self.assertEqual(contribution1.role, Contribution.Role.EDITOR)
        self.assertEqual(contribution1.textanswer_visibility, Contribution.TextAnswerVisibility.GENERAL_TEXTANSWERS)

    def test_staff_semester_view_columns_not_searchable(self):
        """Regression test for #2461"""

        semester = baker.make(Semester)
        course = baker.make(Course, semester=semester, name_en="course name")
        baker.make(Evaluation, course=course, name_en="evaluation name")

        with self.enter_staff_mode():
            self.selenium.get(self.reverse("staff:semester_view", args=[semester.pk]))

        search_input = self.wait.until(
            visibility_of_element_located((By.CSS_SELECTOR, "input[type='search'][name='search-evaluation']"))
        )
        search_input.clear()
        search_input.send_keys("course name")

        self.assertIsNotNone(
            self.selenium.find_element(
                By.XPATH, "//confirmation-modal/button[@slot='show-button' and contains(.,'Create exam evaluation')]"
            )
        )

        search_input.clear()
        search_input.send_keys("exam")

        self.wait.until(invisibility_of_element_located((By.XPATH, "//td//a[contains(text(),'course name')]")))


class ParticipantCollapseTests(LiveServerTest):
    def test_collapse_with_editor_approved(self) -> None:
        participants = baker.make(UserProfile, _quantity=20, _bulk_create=True)
        baker.make(UserProfile, last_name="participant")

        responsible = baker.make(UserProfile)
        evaluation = baker.make(
            Evaluation,
            course=baker.make(Course, programs=[baker.make(Program)], responsibles=[responsible]),
            participants=participants,
            vote_start_datetime=datetime(2099, 1, 1, 0, 0),
            vote_end_date=date(2099, 12, 31),
            state=Evaluation.State.EDITOR_APPROVED,
        )

        with self.enter_staff_mode():
            self.selenium.get(self.reverse("staff:evaluation_edit", args=[evaluation.id]))

        card_header = self.selenium.find_element(By.CSS_SELECTOR, ".card:has(#id_participants) .card-header")
        self.assertIn("collapsed", classes_of_element(card_header))

        card_header.click()
        self.assertNotIn("collapsed", classes_of_element(card_header))

        counter = card_header.find_element(By.CSS_SELECTOR, ".rounded-pill")
        self.assertEqual(counter.text, "20")

        tomselect_input = self.wait.until(
            visibility_of_element_located((By.CSS_SELECTOR, "input#id_participants-ts-control"))
        )
        tomselect_input.click()
        tomselect_input.send_keys("participant")
        self.selenium.find_element(By.CSS_SELECTOR, ".option.active").click()
        self.assertEqual(counter.text, "21")

        random_participant_remove_button = self.selenium.find_element(
            By.CSS_SELECTOR, ".card:has(#id_participants) a.remove"
        )
        random_participant_remove_button.click()
        self.assertEqual(counter.text, "20")

    def test_collapse_without_editor_approved(self) -> None:
        responsible = baker.make(UserProfile, last_name="responsible")
        evaluation = baker.make(
            Evaluation,
            course=baker.make(Course, programs=[baker.make(Program)], responsibles=[responsible]),
            vote_start_datetime=datetime(2099, 1, 1, 0, 0),
            vote_end_date=date(2099, 12, 31),
            state=Evaluation.State.NEW,
        )

        with self.enter_staff_mode():
            self.selenium.get(self.reverse("staff:evaluation_edit", args=[evaluation.id]))

        card_header = self.selenium.find_element(By.CSS_SELECTOR, ".card:has(#id_participants) .card-header")
        self.assertNotIn("collapsed", classes_of_element(card_header))
        card_header.click()
        self.assertIn("collapsed", classes_of_element(card_header))

        counter = card_header.find_element(By.CSS_SELECTOR, ".rounded-pill")
        self.assertEqual(counter.text, "0")


class EvaluationGridLiveTest(LiveServerTest):
    def test_evaluation_grid_sorting(self):
        semester = baker.make(Semester)

        baker.make(
            Evaluation,
            _quantity=7,
            name_en=baker.seq("Evaluation"),
            name_de=baker.seq("Evaluation"),
            course__name_en=iter(("AA", "ÄB", "AC", "AE", "UB", "ÜC", "Z")),
            course__name_de=iter(("AA", "ÄB", "AC", "AE", "UB", "ÜC", "Z")),
            course__semester=semester,
        )

        expected_ascending = [
            "AA – Evaluation1",
            "ÄB – Evaluation2",
            "AC – Evaluation3",
            "AE – Evaluation4",
            "UB – Evaluation5",
            "ÜC – Evaluation6",
            "Z – Evaluation7",
        ]
        expected_descending = expected_ascending[::-1]

        def make_order_is_as_expected(expected: list[str]):
            def predicate(driver):
                table_entries = driver.find_elements(By.CSS_SELECTOR, "#evaluation-table td[data-col=name]")
                return expected == [entry.get_attribute("data-order") for entry in table_entries]

            return predicate

        with self.enter_staff_mode():
            self.selenium.get(self.reverse("staff:semester_view", args=[semester.id]))

            self.set_page_language("de")
            self.wait.until(make_order_is_as_expected(expected_ascending))
            self.selenium.find_element(By.CSS_SELECTOR, "#evaluation-table th[data-col=name]").click()
            self.wait.until(make_order_is_as_expected(expected_descending))

            self.set_page_language("en")
            # The table remembers and restores the last ordering, which is "name descending" now
            self.wait.until(make_order_is_as_expected(expected_descending))
            self.selenium.find_element(By.CSS_SELECTOR, "#evaluation-table th[data-col=name]").click()
            self.wait.until(make_order_is_as_expected(expected_ascending))


class QuestionnaireIndexLiveTest(LiveServerTest):
    def test_questionnaire_selection(self):
        top_questionnaire = baker.make(Questionnaire, type=Questionnaire.Type.TOP)
        bottom_questionnaire = baker.make(Questionnaire, type=Questionnaire.Type.BOTTOM)
        with self.enter_staff_mode():
            self.selenium.get(self.reverse("staff:questionnaire_index"))

        top_element = self.selenium.find_element(By.XPATH, "//*[contains(text(),'" + top_questionnaire.name + "')]")
        bottom_element = self.selenium.find_element(
            By.XPATH, "//*[contains(text(),'" + bottom_questionnaire.name + "')]"
        )

        self.assertTrue(top_element.is_displayed())
        self.assertFalse(bottom_element.is_displayed())

        self.selenium.find_element(By.ID, "bottomTab").click()

        self.assertFalse(top_element.is_displayed())
        self.assertTrue(bottom_element.is_displayed())


class QuestionnaireFormLiveTest(LiveServerTest):
    def test_question_type_disabling_logic(self):
        def assert_type_allows(row, type_select, question_type, additional_textanswers, counts_for_grade):
            self.set_tomselect_value(type_select, str(question_type))
            self.assertEqual(
                row.find_element(By.CSS_SELECTOR, "input[id$='-allows_additional_textanswers']").is_enabled(),
                additional_textanswers,
            )
            self.assertEqual(
                row.find_element(By.CSS_SELECTOR, "input[id$='-counts_for_grade']").is_enabled(),
                counts_for_grade,
            )

        questionnaire = baker.make(Questionnaire, type=Questionnaire.Type.TOP)
        baker.make(QuestionAssignment, questionnaire=questionnaire, question__type=QuestionType.POSITIVE_LIKERT)

        with self.enter_staff_mode():
            self.selenium.get(self.reverse("staff:questionnaire_edit", args=[questionnaire.pk]))

        # Part 1: Edit Existing Question
        row = self.wait.until(visibility_of_element_located((By.CSS_SELECTOR, "#question_table tbody tr")))
        type_select = row.find_element(By.CSS_SELECTOR, "select[id$='-type']")

        assert_type_allows(row, type_select, QuestionType.TEXT, additional_textanswers=False, counts_for_grade=False)
        assert_type_allows(
            row, type_select, QuestionType.POSITIVE_LIKERT, additional_textanswers=True, counts_for_grade=True
        )
        assert_type_allows(row, type_select, QuestionType.HEADING, additional_textanswers=False, counts_for_grade=False)

        # Part 2: Add New Question
        self.selenium.find_element(By.CLASS_NAME, "add-row").click()

        # Wait until there are at least 3 rows (2 existing (since there is the default new row) + 1 new)
        self.wait.until(lambda driver: len(driver.find_elements(By.CSS_SELECTOR, "#question_table tbody tr")) >= 3)

        new_row = self.selenium.find_elements(By.CSS_SELECTOR, "#question_table tbody tr")[1]
        new_type_select = new_row.find_element(By.CSS_SELECTOR, "select[id$='-type']")

        assert_type_allows(
            new_row, new_type_select, QuestionType.TEXT, additional_textanswers=False, counts_for_grade=False
        )
        assert_type_allows(
            new_row, new_type_select, QuestionType.POSITIVE_LIKERT, additional_textanswers=True, counts_for_grade=True
        )
        assert_type_allows(
            new_row, new_type_select, QuestionType.HEADING, additional_textanswers=False, counts_for_grade=False
        )

    def test_questionnaire_type_disabling_logic(self):
        questionnaire = baker.make(Questionnaire, type=Questionnaire.Type.TOP)
        baker.make(
            QuestionAssignment,
            questionnaire=questionnaire,
            question__type=QuestionType.POSITIVE_LIKERT,
            question__allows_additional_textanswers=True,
            counts_for_grade=True,
        )

        with self.enter_staff_mode():
            self.selenium.get(self.reverse("staff:questionnaire_edit", args=[questionnaire.pk]))

        row = self.wait.until(visibility_of_element_located((By.CSS_SELECTOR, "#question_table tbody tr")))
        questionnaire_type_select = self.selenium.find_element(By.ID, "id_type")

        self.assertTrue(row.find_element(By.CSS_SELECTOR, "input[id$='-counts_for_grade']").is_selected())

        # Change to Dropout
        self.set_tomselect_value(questionnaire_type_select, str(Questionnaire.Type.DROPOUT))
        self.assertFalse(row.find_element(By.CSS_SELECTOR, "input[id$='-counts_for_grade']").is_enabled())
        self.assertFalse(row.find_element(By.CSS_SELECTOR, "input[id$='-counts_for_grade']").is_selected())
        self.assertTrue(row.find_element(By.CSS_SELECTOR, "input[id$='-allows_additional_textanswers']").is_enabled())
        self.assertTrue(row.find_element(By.CSS_SELECTOR, "input[id$='-allows_additional_textanswers']").is_selected())

        # Change back to Top
        self.set_tomselect_value(questionnaire_type_select, str(Questionnaire.Type.TOP))
        self.assertTrue(row.find_element(By.CSS_SELECTOR, "input[id$='-counts_for_grade']").is_enabled())
        self.assertTrue(row.find_element(By.CSS_SELECTOR, "input[id$='-counts_for_grade']").is_selected())
        self.assertTrue(row.find_element(By.CSS_SELECTOR, "input[id$='-allows_additional_textanswers']").is_enabled())
        self.assertTrue(row.find_element(By.CSS_SELECTOR, "input[id$='-allows_additional_textanswers']").is_selected())

    def test_empty_extra_question_is_not_touched_for_dropout_questionnaire(self):
        questionnaire = baker.make(Questionnaire, type=Questionnaire.Type.DROPOUT)
        baker.make(
            QuestionAssignment,
            questionnaire=questionnaire,
            question__type=QuestionType.POSITIVE_LIKERT,
            counts_for_grade=False,
        )

        with self.enter_staff_mode():
            self.selenium.get(self.reverse("staff:questionnaire_edit", args=[questionnaire.pk]))

        existing_row_checkbox = "#question_table tbody tr.sortable input[id$='-counts_for_grade']"
        self.wait.until(lambda driver: not driver.find_element(By.CSS_SELECTOR, existing_row_checkbox).is_enabled())

        rows = [
            row
            for row in self.selenium.find_elements(By.CSS_SELECTOR, "#question_table tbody tr.sortable")
            if row.is_displayed()
        ]
        extra_row = rows[-1]

        type_select = extra_row.find_element(By.CSS_SELECTOR, "select[id$='-type']")
        counts_for_grade_checkbox = extra_row.find_element(By.CSS_SELECTOR, "input[id$='-counts_for_grade']")
        textanswers_checkbox = extra_row.find_element(By.CSS_SELECTOR, "input[id$='-allows_additional_textanswers']")

        self.assertEqual(type_select.get_attribute("value"), "")
        self.assertTrue(counts_for_grade_checkbox.is_enabled())
        self.assertTrue(counts_for_grade_checkbox.is_selected())
        self.assertTrue(textanswers_checkbox.is_enabled())
        self.assertTrue(textanswers_checkbox.is_selected())


class QuestionnaireEditLiveTest(LiveServerTest):
    def setUp(self):
        super().setUp()
        self.questionnaire = baker.make(Questionnaire)
        self.url = self.reverse("staff:questionnaire_edit", args=[self.questionnaire.id])
        self.assignments = baker.make(
            QuestionAssignment,
            questionnaire=self.questionnaire,
            question__text_en=(f"Q{i}" for i in range(5)),
            question__type=QuestionType.POSITIVE_LIKERT,
            order=iter(range(5)),
            _bulk_create=True,
            _quantity=5,
        )

    def test_add_multiple(self):
        with self.enter_staff_mode():
            self.selenium.get(self.url)
            add_another = self.selenium.find_element(By.CLASS_NAME, "add-row")
            add_another.click()
            add_another.click()
            add_another.click()

            self.selenium.find_element(By.ID, "id_question_assignments-5-text_en").send_keys("Q5")
            self.selenium.find_element(By.ID, "id_question_assignments-5-text_de").send_keys("Q5")
            self.selenium.find_element(By.ID, "id_question_assignments-5-type").send_keys("text question", Keys.ENTER)

            self.selenium.find_element(By.ID, "id_question_assignments-7-text_en").send_keys("Q6")
            self.selenium.find_element(By.ID, "id_question_assignments-7-text_de").send_keys("Q6")
            self.selenium.find_element(By.ID, "id_question_assignments-7-type").send_keys("positive yes-no", Keys.ENTER)

            self.selenium.find_element(By.ID, "questionnaire-save-btn").click()

        self.assertEqual(
            list(self.questionnaire.question_assignments.values_list("question__text_en", flat=True)),
            [f"Q{i}" for i in range(7)],
        )
        self.assertEqual(Question.objects.get(text_en="Q5").type, QuestionType.TEXT)
        self.assertEqual(Question.objects.get(text_en="Q6").type, QuestionType.POSITIVE_YES_NO)

    def test_question_ordering(self):
        num_questions = len(self.assignments)

        with self.enter_staff_mode():
            self.selenium.get(self.url)
            moving_arrows = self.selenium.find_elements(By.CLASS_NAME, "movable-icon")
            # one extra for "add another" row, one for hidden template row
            self.assertEqual(len(moving_arrows), num_questions + 2)
            source = self.wait.until(element_to_be_clickable(moving_arrows[3]))
            target = self.wait.until(element_to_be_clickable(moving_arrows[1]))
            ActionChains(self.selenium).drag_and_drop(source, target).perform()
            self.wait.until(
                lambda driver: (
                    [
                        el.get_attribute("value")
                        for el in driver.find_elements(By.CSS_SELECTOR, "#question_table tr.sortable [id$=-text_en]")
                    ][:num_questions]
                    == ["Q0", "Q3", "Q1", "Q2", "Q4"]
                )
            )
            self.selenium.find_element(By.ID, "questionnaire-save-btn").click()

        expected_order = [0, 2, 3, 1, 4]  # yields order Q0, Q3, Q1, Q2, Q4
        for a in self.assignments:
            a.refresh_from_db()
        database_order = [a.order for a in self.assignments]
        self.assertEqual(database_order, expected_order)

    def test_reuse_question_dialog_focus_and_enter(self):
        other_question = baker.make(
            Question,
            text_de="Wiederverwendbar",
            text_en="Reusable",
            type=QuestionType.POSITIVE_YES_NO,
            allows_additional_textanswers=False,
        )

        with self.enter_staff_mode():
            self.selenium.get(self.url)
            self.selenium.execute_script("""
                window.reuseQuestionConfirmed = null;
                document.getElementById("reuse-question-modal").addEventListener("confirmed", () => {
                    window.reuseQuestionConfirmed = document.getElementById("reuse-question-select").value;
                });
            """)
            self.selenium.find_element(By.CSS_SELECTOR, "#reuse-question-modal [slot=show-button]").click()

            search_input = self.selenium.find_element(By.ID, "reuse-question-select-ts-control")
            self.wait.until(lambda driver: driver.switch_to.active_element == search_input)

            search_input.send_keys("wiederverwend")
            self.wait.until(
                visibility_of_element_located(
                    (By.CSS_SELECTOR, f"#reuse-question-select-ts-dropdown [data-value='{other_question.pk}']")
                )
            )
            search_input.send_keys(Keys.ENTER)

            self.wait.until(
                lambda driver: driver.execute_script("return window.reuseQuestionConfirmed") == str(other_question.pk)
            )
            # the questionnaire form must not have been submitted
            self.assertEqual(self.selenium.current_url, self.url)

            # the question has been added as a new row in front of the formset's empty extra row
            text_en_fields = self.selenium.find_elements(By.CSS_SELECTOR, "#question_table tr.sortable [id$=-text_en]")
            self.assertEqual(
                [field.get_attribute("value") for field in text_en_fields],
                ["Q0", "Q1", "Q2", "Q3", "Q4", "Reusable", ""],
            )
            prefix = text_en_fields[5].get_attribute("id").removesuffix("-text_en")
            self.assertEqual(
                self.selenium.find_element(By.ID, f"{prefix}-text_de").get_attribute("value"), "Wiederverwendbar"
            )
            self.assertEqual(
                self.selenium.find_element(By.ID, f"{prefix}-question").get_attribute("value"), str(other_question.pk)
            )
            self.assertEqual(
                self.selenium.find_element(By.ID, f"{prefix}-type").get_attribute("value"),
                str(QuestionType.POSITIVE_YES_NO),
            )
            self.assertFalse(self.selenium.find_element(By.ID, f"{prefix}-allows_additional_textanswers").is_selected())

            # the dialog blocks the page until its closing animation has finished
            self.wait.until(lambda driver: not get_open_modals(driver, By.ID, "reuse-question-modal"))
            self.selenium.find_element(By.ID, "questionnaire-save-btn").click()
            self.wait.until(lambda driver: driver.current_url != self.url)

        self.assertEqual(
            list(self.questionnaire.question_assignments.values_list("question__text_en", flat=True)),
            ["Q0", "Q1", "Q2", "Q3", "Q4", "Reusable"],
        )
        # the existing question has been linked instead of being copied
        self.assertEqual(self.questionnaire.question_assignments.last().question, other_question)
        self.assertEqual(Question.objects.filter(text_en="Reusable").count(), 1)


class TextAnswerEditLiveTest(LiveServerTest):
    def test_edit_textanswer_redirect(self):
        """Regression test for #1696"""

        responsible = baker.make(UserProfile)
        evaluation = baker.make(
            Evaluation,
            course=baker.make(Course, programs=[baker.make(Program)], responsibles=[responsible]),
            vote_start_datetime=datetime(2099, 1, 1, 0, 0),
            vote_end_date=date(2099, 12, 31),
            state=Evaluation.State.EVALUATED,
            can_publish_text_results=True,
        )

        question1 = baker.make(Question, type=QuestionType.TEXT)

        general_questionnaire = baker.make(Questionnaire)
        assignment = baker.make(
            QuestionAssignment,
            questionnaire=general_questionnaire,
            question=question1,
            counts_for_grade=False,
        )
        evaluation.general_contribution.questionnaires.set([general_questionnaire])

        contribution1 = baker.make(
            Contribution, evaluation=evaluation, contributor=None, questionnaires=[general_questionnaire]
        )

        baker.make(
            TextAnswer,
            assignment=assignment,
            contribution=contribution1,
            answer=iter(f"this is a dummy answer {i}" for i in range(3)),
            original_answer=None,
            review_decision=TextAnswer.ReviewDecision.UNDECIDED,
            _quantity=3,
            _bulk_create=True,
        )

        textanswer1 = baker.make(
            TextAnswer,
            assignment=assignment,
            contribution=contribution1,
            answer="this answer will be edited",
            original_answer=None,
            review_decision=TextAnswer.ReviewDecision.UNDECIDED,
        )

        baker.make(
            TextAnswer,
            assignment=assignment,
            contribution=contribution1,
            answer=iter(f"this is a dummy answer {i}" for i in range(3, 6)),
            original_answer=None,
            review_decision=TextAnswer.ReviewDecision.UNDECIDED,
            _quantity=3,
            _bulk_create=True,
        )

        with self.enter_staff_mode():
            self.selenium.get(
                self.reverse("staff:evaluation_textanswers", query={"view": "quick"}, args=[evaluation.pk])
            )

            next_textanswer_btn = self.wait.until(
                visibility_of_element_located((By.CSS_SELECTOR, "span[data-slide=right]"))
            )
            edit_btn = self.selenium.find_element(By.ID, "textanswer-edit-btn")

            while True:
                textanswer_element_visible = self.wait.until(
                    visibility_of_element_located((By.CSS_SELECTOR, ".slider-item.card-body.active[id^=textanswer-]"))
                )
                if textanswer_element_visible.get_attribute("id") != f"textanswer-{str(textanswer1.pk)}":
                    next_textanswer_btn.click()
                    continue
                break

            edit_btn.click()

            textanswer_field = self.selenium.find_element(By.XPATH, "//textarea[@name='answer']")
            submit_btn = self.selenium.find_element(By.ID, "textanswer-edit-submit-button")

            textanswer_field.clear()
            textanswer_field.send_keys("edited answer")

            submit_btn.click()

            self.wait.until(visibility_of_element_located((By.XPATH, "//div[contains(text(), 'edited answer')]")))
            self.wait.until(
                invisibility_of_element_located((By.XPATH, "//div[contains(text(), 'this is a dummy answer')]"))
            )
