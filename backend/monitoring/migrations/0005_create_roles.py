from django.db import migrations


def create_roles(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for name in ("Admin", "Manager", "Employee"):
        Group.objects.get_or_create(name=name)


class Migration(migrations.Migration):
    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("monitoring", "0004_ml_contract_v2"),
    ]
    operations = [migrations.RunPython(create_roles, migrations.RunPython.noop)]