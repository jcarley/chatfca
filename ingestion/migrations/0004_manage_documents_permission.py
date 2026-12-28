from django.db import migrations


def create_group(apps, schema_editor):
    # Django adds permissions only after all migrations, so create this one here.
    content_type, _ = apps.get_model("contenttypes", "ContentType").objects.get_or_create(
        app_label="ingestion", model="document"
    )
    permission, _ = apps.get_model("auth", "Permission").objects.get_or_create(
        content_type=content_type,
        codename="manage_documents",
        defaults={"name": "Can view, upload and delete documents"},
    )
    group, _ = apps.get_model("auth", "Group").objects.get_or_create(
        name="Document managers"
    )
    group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("ingestion", "0003_document_content"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="document",
            options={
                "permissions": [
                    ("manage_documents", "Can view, upload and delete documents")
                ]
            },
        ),
        migrations.RunPython(create_group, migrations.RunPython.noop),
    ]
