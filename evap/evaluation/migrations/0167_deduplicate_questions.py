from collections import defaultdict

from django.db import migrations


def deduplicate_questions(apps, _schema_editor):
    """
    Merge questions with identical attributes into one question per group.

    Assignments (and thus answers, orders and counts_for_grade) are kept as they are and only re-pointed to the
    remaining question. As a question may be assigned to each questionnaire only once, a questionnaire that contains
    the same question multiple times keeps as many copies of it as it needs.
    """
    Question = apps.get_model("evaluation", "Question")
    QuestionAssignment = apps.get_model("evaluation", "QuestionAssignment")

    groups = defaultdict(list)
    for question in Question.objects.order_by("pk"):
        key = (question.text_de, question.text_en, question.type, question.allows_additional_textanswers)
        groups[key].append(question.pk)

    question_ids_to_delete = []
    for question_ids in groups.values():
        if len(question_ids) == 1:
            continue

        used_question_ids_per_questionnaire = defaultdict(set)
        # Processing in order of question id and always picking the lowest free question id means that every
        # assignment only moves to a lower question id that no unprocessed assignment of the questionnaire uses,
        # so the unique constraint on (question, questionnaire) holds after each single update.
        assignments = QuestionAssignment.objects.filter(question_id__in=question_ids).order_by("question_id", "pk")
        for assignment in assignments:
            used_question_ids = used_question_ids_per_questionnaire[assignment.questionnaire_id]
            target_id = next(question_id for question_id in question_ids if question_id not in used_question_ids)
            used_question_ids.add(target_id)
            if assignment.question_id != target_id:
                QuestionAssignment.objects.filter(pk=assignment.pk).update(question_id=target_id)

        kept_question_ids = set().union(*used_question_ids_per_questionnaire.values())
        question_ids_to_delete.extend(
            question_id for question_id in question_ids if question_id not in kept_question_ids
        )

    assert not QuestionAssignment.objects.filter(question_id__in=question_ids_to_delete).exists()
    Question.objects.filter(pk__in=question_ids_to_delete).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("evaluation", "0166_update_infotext_page_choices"),
    ]

    operations = [
        migrations.RunPython(deduplicate_questions, reverse_code=migrations.RunPython.noop),
    ]
