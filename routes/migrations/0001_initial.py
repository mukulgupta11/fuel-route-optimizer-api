# Generated for the fuel price route optimizer assessment.
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="FuelStation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("external_key", models.CharField(max_length=64, unique=True)),
                ("opis_id", models.CharField(max_length=32)),
                ("name", models.CharField(max_length=255)),
                ("address", models.CharField(max_length=255)),
                ("city", models.CharField(max_length=120)),
                ("state", models.CharField(max_length=2)),
                ("rack_id", models.CharField(max_length=32)),
                ("retail_price", models.DecimalField(decimal_places=5, max_digits=9)),
                ("latitude", models.FloatField(blank=True, null=True)),
                ("longitude", models.FloatField(blank=True, null=True)),
                ("geocode_provider", models.CharField(blank=True, max_length=40)),
                ("geocode_quality", models.CharField(blank=True, max_length=80)),
                ("geocoded_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "ordering": ["state", "city", "name"],
            },
        ),
        migrations.CreateModel(
            name="GeocodeCache",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("query", models.CharField(max_length=500, unique=True)),
                ("latitude", models.FloatField()),
                ("longitude", models.FloatField()),
                ("display_name", models.CharField(blank=True, max_length=500)),
                ("provider", models.CharField(max_length=40)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.AddIndex(
            model_name="fuelstation",
            index=models.Index(fields=["state"], name="routes_fuel_state_742e5c_idx"),
        ),
        migrations.AddIndex(
            model_name="fuelstation",
            index=models.Index(fields=["latitude", "longitude"], name="routes_fuel_latitud_5b33f9_idx"),
        ),
        migrations.AddIndex(
            model_name="fuelstation",
            index=models.Index(fields=["retail_price"], name="routes_fuel_retail__fdb79f_idx"),
        ),
        migrations.AddIndex(
            model_name="geocodecache",
            index=models.Index(fields=["query"], name="routes_geoc_query_879c18_idx"),
        ),
    ]
