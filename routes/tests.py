from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from .models import FuelStation
from .services import CandidateStation, find_candidate_stations, plan_fuel_purchases


class FuelPlanningTests(TestCase):
    def test_planner_uses_cheaper_station_and_calculates_total_cost(self):
        candidates = [
            CandidateStation(1, "1", "Near Start", "A", "Alpha", "TX", 3.50, 35.0, -99.0, 10.0, 1.0),
            CandidateStation(2, "2", "Cheap Middle", "B", "Beta", "TX", 2.50, 35.0, -94.0, 300.0, 1.0),
            CandidateStation(3, "3", "Expensive Later", "C", "Gamma", "TX", 4.50, 35.0, -90.0, 560.0, 1.0),
        ]

        plan = plan_fuel_purchases(
            candidates=candidates,
            total_route_miles=700,
            vehicle_range_miles=500,
            mpg=10,
            origin_price_window_miles=50,
        )

        self.assertAlmostEqual(plan["total_gallons"], 70.0)
        self.assertLess(plan["total_cost_usd"], 245.0)
        self.assertEqual(plan["fuel_stops"][0]["name"], "Cheap Middle")

    def test_candidate_search_projects_station_onto_route(self):
        FuelStation.objects.create(
            external_key="station-1",
            opis_id="1",
            name="Route Station",
            address="I-40",
            city="Amarillo",
            state="TX",
            rack_id="1",
            retail_price=Decimal("3.00000"),
            latitude=35.20,
            longitude=-99.00,
        )
        route = [[-100.0, 35.0], [-98.0, 35.0]]

        candidates = find_candidate_stations(route, total_route_miles=112, corridor_miles=25)

        self.assertEqual(len(candidates), 1)
        self.assertAlmostEqual(candidates[0].route_mile, 56, delta=5)


class OptimizeRouteViewTests(TestCase):
    @override_settings(ORIGIN_PRICE_WINDOW_MILES=80)
    @patch("routes.services.fetch_osrm_route")
    def test_optimize_route_accepts_coordinates_and_returns_map_geojson(self, route_mock):
        route_mock.return_value = {
            "distance_miles": 620.0,
            "duration_seconds": 36000,
            "geometry": {
                "type": "LineString",
                "coordinates": [[-100.0, 35.0], [-95.0, 35.0], [-90.0, 35.0]],
            },
            "provider": "OSRM",
        }
        FuelStation.objects.create(
            external_key="station-a",
            opis_id="1",
            name="Start Price",
            address="I-40",
            city="A",
            state="TX",
            rack_id="1",
            retail_price=Decimal("3.40000"),
            latitude=35.0,
            longitude=-99.5,
        )
        FuelStation.objects.create(
            external_key="station-b",
            opis_id="2",
            name="Cheap Stop",
            address="I-40",
            city="B",
            state="OK",
            rack_id="1",
            retail_price=Decimal("2.70000"),
            latitude=35.0,
            longitude=-94.5,
        )

        response = self.client.post(
            reverse("optimize-route"),
            data={
                "start": {"lat": 35.0, "lon": -100.0},
                "finish": {"lat": 35.0, "lon": -90.0},
                "corridor_miles": 30,
            },
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["external_api_calls"]["routing"], 1)
        self.assertEqual(payload["external_api_calls"]["geocoding"], 0)
        self.assertEqual(payload["map"]["type"], "FeatureCollection")
        self.assertGreater(payload["fuel"]["total_cost_usd"], 0)
