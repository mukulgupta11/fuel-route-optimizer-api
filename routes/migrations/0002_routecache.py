from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("routes", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="RouteCache",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("cache_key", models.CharField(max_length=160, unique=True)),
                ("start_latitude", models.FloatField()),
                ("start_longitude", models.FloatField()),
                ("finish_latitude", models.FloatField()),
                ("finish_longitude", models.FloatField()),
                ("distance_miles", models.FloatField()),
                ("duration_seconds", models.FloatField()),
                ("geometry", models.JSONField()),
                ("provider", models.CharField(default="OSRM", max_length=40)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.AddIndex(
            model_name="routecache",
            index=models.Index(fields=["cache_key"], name="routes_rout_cache_k_6dd517_idx"),
        ),
    ]
