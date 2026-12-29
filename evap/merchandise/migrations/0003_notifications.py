from django.db import migrations

TEMPLATE_NAME = "Status Rewards"
TEMPLATE_SUBJECT = "[EvaP] Neue Statusbelohnungen / New status rewards"


def insert_emailtemplate(apps, _schema_editor):
    EmailTemplate = apps.get_model("evaluation", "EmailTemplate")
    EmailTemplate.objects.get_or_create(
        name=TEMPLATE_NAME, defaults={"subject": TEMPLATE_SUBJECT, "plain_content": "", "html_content": ""}
    )


def remove_emailtemplate(apps, _schema_editor):
    EmailTemplate = apps.get_model("evaluation", "EmailTemplate")
    EmailTemplate.objects.filter(name=TEMPLATE_NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("merchandise", "0002_rewards_manager"),
        ("evaluation", "0166_update_infotext_page_choices"),
    ]

    operations = [
        migrations.RunPython(insert_emailtemplate, reverse_code=remove_emailtemplate),
    ]
