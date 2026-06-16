"""WSGI config for the fuel price route optimizer."""
import os

from django.core.wsgi import get_wsgi_application


os.environ.setdefault("DJANGO_SETTINGS_MODULE", "fuel_prices_api.settings")

application = get_wsgi_application()
