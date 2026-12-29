from django.db import migrations


def add_group(apps, _schema_editor):
    Group = apps.get_model("auth", "Group")
    Group.objects.create(name="Rewards manager", pk=4)


def delete_group(apps, _schema_editor):
    Group = apps.get_model("auth", "Group")
    Group.objects.get(name="Rewards manager", pk=4).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("merchandise", "0001_initial"),
        ("auth", "0001_initial"),
    ]
    operations = [migrations.RunPython(add_group, reverse_code=delete_group)]
