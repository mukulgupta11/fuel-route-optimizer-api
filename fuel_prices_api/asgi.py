"""ASGI config for the fuel price route optimizer."""
import os

from django.core.asgi import get_asgi_application


os.environ.setdefault("DJANGO_SETTINGS_MODULE", "fuel_prices_api.settings")

application = get_asgi_application()
