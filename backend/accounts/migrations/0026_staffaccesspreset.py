import uuid

from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0025_journalentry_commission_settlement"),
    ]

    operations = [
        migrations.CreateModel(
            name="StaffAccessPreset",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("tenant_id", models.CharField(max_length=50)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("deleted_at", models.DateTimeField(blank=True, null=True)),
                ("name", models.CharField(max_length=120)),
                ("ui_permissions", models.JSONField(blank=True, default=list)),
                ("data_access", models.JSONField(blank=True, default=dict)),
            ],
            options={
                "ordering": ["name"],
            },
        ),
        migrations.AddConstraint(
            model_name="staffaccesspreset",
            constraint=models.UniqueConstraint(
                condition=Q(deleted_at__isnull=True),
                fields=("tenant_id", "name"),
                name="unique_active_staff_access_preset_name",
            ),
        ),
    ]
