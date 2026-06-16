from __future__ import annotations

import csv
import io
import json
import re
import time
import uuid
import zipfile
from pathlib import Path
from string import punctuation
from urllib import error, parse, request

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from routes.models import FuelStation, GeocodeCache


COORDINATE_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)")


class Command(BaseCommand):
    help = "Geocode fuel stations that are missing coordinates."

    def add_arguments(self, parser):
        parser.add_argument(
            "--provider",
            choices=["census", "census_places", "nominatim"],
            default="census_places",
            help="Geocoding provider. Census exact-address supports one batch up to 10,000 records; census_places uses city centroids.",
        )
        parser.add_argument("--limit", type=int, help="Maximum number of stations to geocode.")
        parser.add_argument(
            "--sleep",
            type=float,
            default=1.1,
            help="Delay between Nominatim requests. Ignored for Census batch.",
        )

    def handle(self, *args, **options):
        queryset = FuelStation.objects.filter(latitude__isnull=True, longitude__isnull=True).order_by("id")
        if options["limit"]:
            queryset = queryset[: options["limit"]]
        stations = list(queryset)
        if not stations:
            self.stdout.write(self.style.SUCCESS("No stations need geocoding."))
            return

        if options["provider"] == "census":
            self._geocode_with_census(stations)
        elif options["provider"] == "census_places":
            self._geocode_with_census_places(stations)
        else:
            self._geocode_with_nominatim(stations, options["sleep"])

    def _geocode_with_census(self, stations: list[FuelStation]):
        if len(stations) > 10000:
            raise CommandError("Census batch geocoding supports at most 10,000 records per request.")

        csv_payload = io.StringIO()
        writer = csv.writer(csv_payload)
        for station in stations:
            writer.writerow([station.id, station.address, station.city, station.state, ""])

        boundary = f"----codexBoundary{uuid.uuid4().hex}"
        body = _multipart_body(
            boundary,
            fields={"benchmark": "Public_AR_Current"},
            files={
                "addressFile": (
                    "fuel_stations.csv",
                    "text/csv",
                    csv_payload.getvalue().encode("utf-8"),
                )
            },
        )
        url = f"{settings.CENSUS_GEOCODER_BASE_URL.rstrip('/')}/locations/addressbatch"
        req = request.Request(
            url,
            data=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": settings.GEOCODER_USER_AGENT,
            },
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=60) as response:
                result_text = response.read().decode("utf-8", errors="replace")
        except error.URLError as exc:
            raise CommandError(f"Census geocoding failed: {exc}") from exc

        matched = 0
        station_by_id = {str(station.id): station for station in stations}
        for row in csv.reader(io.StringIO(result_text)):
            if not row:
                continue
            station = station_by_id.get(row[0])
            coords = _extract_coordinates(row)
            if station is None or coords is None:
                continue
            longitude, latitude = coords
            _update_station(station, latitude, longitude, "census", _quality_from_row(row))
            matched += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Census geocoding complete: {matched} matched, {len(stations) - matched} unmatched."
            )
        )

    def _geocode_with_census_places(self, stations: list[FuelStation]):
        places = _load_census_places()
        matched = 0
        for station in stations:
            place = places.get((station.state.upper(), _normalize_place_name(station.city)))
            if not place:
                continue
            _update_station(
                station,
                place["latitude"],
                place["longitude"],
                "census_places",
                f"city centroid: {place['name']}",
            )
            matched += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Census Gazetteer place fallback complete: {matched} matched, {len(stations) - matched} unmatched."
            )
        )

    def _geocode_with_nominatim(self, stations: list[FuelStation], sleep_seconds: float):
        matched = 0
        for index, station in enumerate(stations, start=1):
            query = f"{station.name}, {station.address}, {station.city}, {station.state}, USA"
            cache_key = " ".join(query.lower().split())
            cached = GeocodeCache.objects.filter(query=cache_key).first()
            if cached:
                _update_station(station, cached.latitude, cached.longitude, "nominatim:cache", "cached")
                matched += 1
                continue

            params = parse.urlencode(
                {
                    "format": "jsonv2",
                    "q": query,
                    "countrycodes": "us",
                    "limit": "1",
                    "addressdetails": "1",
                }
            )
            req = request.Request(
                f"{settings.NOMINATIM_BASE_URL.rstrip('/')}/search?{params}",
                headers={"User-Agent": settings.GEOCODER_USER_AGENT},
            )
            try:
                with request.urlopen(req, timeout=15) as response:
                    result = json.loads(response.read().decode("utf-8"))
            except (error.URLError, json.JSONDecodeError) as exc:
                self.stderr.write(f"[{index}/{len(stations)}] {station}: {exc}")
                time.sleep(sleep_seconds)
                continue

            if result:
                first = result[0]
                latitude = float(first["lat"])
                longitude = float(first["lon"])
                GeocodeCache.objects.update_or_create(
                    query=cache_key,
                    defaults={
                        "latitude": latitude,
                        "longitude": longitude,
                        "display_name": first.get("display_name", query)[:500],
                        "provider": "nominatim",
                    },
                )
                _update_station(station, latitude, longitude, "nominatim", first.get("type", "match"))
                matched += 1

            time.sleep(sleep_seconds)

        self.stdout.write(
            self.style.SUCCESS(
                f"Nominatim geocoding complete: {matched} matched, {len(stations) - matched} unmatched."
            )
        )


def _multipart_body(boundary: str, fields: dict[str, str], files: dict[str, tuple[str, str, bytes]]) -> bytes:
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                value.encode(),
                b"\r\n",
            ]
        )
    for name, (filename, content_type, content) in files.items():
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode(),
                f"Content-Type: {content_type}\r\n\r\n".encode(),
                content,
                b"\r\n",
            ]
        )
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks)


def _extract_coordinates(row: list[str]) -> tuple[float, float] | None:
    for value in row:
        match = COORDINATE_RE.search(value)
        if match:
            return float(match.group(1)), float(match.group(2))
    return None


def _quality_from_row(row: list[str]) -> str:
    for value in row:
        lowered = value.lower()
        if "match" in lowered or "tie" in lowered:
            return value[:80]
    return "batch"


def _update_station(
    station: FuelStation,
    latitude: float,
    longitude: float,
    provider: str,
    quality: str,
) -> None:
    station.latitude = latitude
    station.longitude = longitude
    station.geocode_provider = provider
    station.geocode_quality = quality[:80]
    station.geocoded_at = timezone.now()
    station.save(update_fields=["latitude", "longitude", "geocode_provider", "geocode_quality", "geocoded_at", "updated_at"])


STATE_FIPS_TO_ABBR = {
    "01": "AL",
    "02": "AK",
    "04": "AZ",
    "05": "AR",
    "06": "CA",
    "08": "CO",
    "09": "CT",
    "10": "DE",
    "11": "DC",
    "12": "FL",
    "13": "GA",
    "15": "HI",
    "16": "ID",
    "17": "IL",
    "18": "IN",
    "19": "IA",
    "20": "KS",
    "21": "KY",
    "22": "LA",
    "23": "ME",
    "24": "MD",
    "25": "MA",
    "26": "MI",
    "27": "MN",
    "28": "MS",
    "29": "MO",
    "30": "MT",
    "31": "NE",
    "32": "NV",
    "33": "NH",
    "34": "NJ",
    "35": "NM",
    "36": "NY",
    "37": "NC",
    "38": "ND",
    "39": "OH",
    "40": "OK",
    "41": "OR",
    "42": "PA",
    "44": "RI",
    "45": "SC",
    "46": "SD",
    "47": "TN",
    "48": "TX",
    "49": "UT",
    "50": "VT",
    "51": "VA",
    "53": "WA",
    "54": "WV",
    "55": "WI",
    "56": "WY",
    "72": "PR",
}

PLACE_SUFFIXES = (
    " city",
    " town",
    " village",
    " borough",
    " municipality",
    " county",
    " cdp",
    " urbana",
    " zona urbana",
)


def _load_census_places() -> dict[tuple[str, str], dict[str, object]]:
    source = settings.CENSUS_GAZETTEER_PLACES_URL
    zip_bytes = _read_or_download_gazetteer(source)
    places: dict[tuple[str, str], dict[str, object]] = {}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        text_name = next((name for name in archive.namelist() if name.endswith(".txt")), None)
        if text_name is None:
            raise CommandError("Census Gazetteer archive did not contain a .txt file.")
        with archive.open(text_name) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8")
            header = text.readline()
            delimiter = "|" if "|" in header else "\t"
            text = io.StringIO(header + text.read())
            reader = csv.DictReader(text, delimiter=delimiter)
            for row in reader:
                geoid = (row.get("GEOID") or "").strip()
                state = (row.get("USPS") or "").strip() or STATE_FIPS_TO_ABBR.get(geoid[:2])
                name = (row.get("NAME") or "").strip()
                latitude = row.get("INTPTLAT")
                longitude = row.get("INTPTLONG")
                if not state or not name or not latitude or not longitude:
                    continue
                key = (state, _normalize_place_name(name))
                places.setdefault(
                    key,
                    {
                        "name": name,
                        "latitude": float(latitude),
                        "longitude": float(longitude),
                    },
                )
    return places


def _read_or_download_gazetteer(source: str) -> bytes:
    parsed = parse.urlparse(source)
    if parsed.scheme in {"http", "https"}:
        cache_path = Path(settings.BASE_DIR) / "data" / Path(parsed.path).name
        if cache_path.exists():
            return cache_path.read_bytes()
        req = request.Request(source, headers={"User-Agent": settings.GEOCODER_USER_AGENT})
        try:
            with request.urlopen(req, timeout=60) as response:
                data = response.read()
        except error.URLError as exc:
            raise CommandError(f"Could not download Census Gazetteer places file: {exc}") from exc
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(data)
        return data
    return Path(source).read_bytes()


def _normalize_place_name(value: str) -> str:
    normalized = value.strip().lower().replace("st.", "saint")
    translator = str.maketrans({char: " " for char in punctuation if char not in {"'"}})
    normalized = normalized.translate(translator)
    normalized = " ".join(normalized.split())
    for suffix in PLACE_SUFFIXES:
        if normalized.endswith(suffix):
            normalized = normalized[: -len(suffix)].strip()
            break
    return normalized
