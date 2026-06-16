from django.urls import path

from .views import optimize_route_view


urlpatterns = [
    path("optimize/", optimize_route_view, name="optimize-route"),
]
