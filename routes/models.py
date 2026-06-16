from django.db import models


class FuelStation(models.Model):
    external_key = models.CharField(max_length=64, unique=True)
    opis_id = models.CharField(max_length=32)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=120)
    state = models.CharField(max_length=2)
    rack_id = models.CharField(max_length=32)
    retail_price = models.DecimalField(max_digits=9, decimal_places=5)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    geocode_provider = models.CharField(max_length=40, blank=True)
    geocode_quality = models.CharField(max_length=80, blank=True)
    geocoded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["state"]),
            models.Index(fields=["latitude", "longitude"]),
            models.Index(fields=["retail_price"]),
        ]
        ordering = ["state", "city", "name"]

    def __str__(self) -> str:
        return f"{self.name} - {self.city}, {self.state}"

    @property
    def full_address(self) -> str:
        parts = [self.address, self.city, self.state]
        return ", ".join(part for part in parts if part)


class GeocodeCache(models.Model):
    query = models.CharField(max_length=500, unique=True)
    latitude = models.FloatField()
    longitude = models.FloatField()
    display_name = models.CharField(max_length=500, blank=True)
    provider = models.CharField(max_length=40)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["query"])]

    def __str__(self) -> str:
        return f"{self.query} ({self.provider})"


class RouteCache(models.Model):
    cache_key = models.CharField(max_length=160, unique=True)
    start_latitude = models.FloatField()
    start_longitude = models.FloatField()
    finish_latitude = models.FloatField()
    finish_longitude = models.FloatField()
    distance_miles = models.FloatField()
    duration_seconds = models.FloatField()
    geometry = models.JSONField()
    provider = models.CharField(max_length=40, default="OSRM")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["cache_key"])]

    def __str__(self) -> str:
        return self.cache_key
