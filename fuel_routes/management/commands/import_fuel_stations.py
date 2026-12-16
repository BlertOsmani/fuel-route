"""Import and optionally geocode the supplied fuel-station CSV."""

import hashlib
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.utils import timezone

from fuel_routes.importing import StationRecord, profile_station_csv
from fuel_routes.models import FuelStation, GeocodeBatch

BATCH_URL = "https://api.geoapify.com/v1/batch/geocode/search"
ACCEPTED_RESULT_TYPES = {"amenity", "building", "street"}


class GeoapifyBatchClient:
    """Access Geoapify's asynchronous batch-geocoding endpoint."""

    def __init__(self, api_key: str) -> None:
        """Initialize the batch client with a free-plan API key."""
        self._api_key = api_key
        self._client = httpx.Client(timeout=30)

    def submit(self, queries: list[str]) -> str:
        """Submit a low-priority geocoding batch and return its job ID."""
        response = self._client.post(
            BATCH_URL,
            params={"apiKey": self._api_key, "priority": "0.5", "filter": "countrycode:us"},
            json=queries,
        )
        self._raise(response)
        return str(response.json()["id"])

    def result(self, job_id: str) -> list[dict[str, Any]] | None:
        """Return completed batch results or None while processing."""
        response = self._client.get(
            BATCH_URL,
            params={"apiKey": self._api_key, "id": job_id, "format": "json"},
        )
        if response.status_code == 202:
            return None
        self._raise(response)
        return response.json()

    @staticmethod
    def _raise(response: httpx.Response) -> None:
        """Convert unsuccessful HTTP responses to command errors."""
        try:
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise CommandError("Geoapify batch request failed.") from exc


class Command(BaseCommand):
    """Import stations and coordinate resumable batch geocoding."""

    help = "Idempotently import and optionally batch-geocode the supplied fuel station CSV."

    def add_arguments(self, parser: CommandParser) -> None:
        """Register CSV import and geocoding options."""
        parser.add_argument("csv_path", type=Path)
        parser.add_argument("--skip-geocoding", action="store_true")
        parser.add_argument("--resume", action="store_true")
        parser.add_argument("--wait", action="store_true")
        parser.add_argument("--max-addresses", type=int, default=5000)

    def handle(self, *args: object, **options: Any) -> None:
        """Import the file, then submit or resume geocoding when requested."""
        path: Path = options["csv_path"]
        if not path.is_file():
            raise CommandError(f"CSV file does not exist: {path}")
        profile = profile_station_csv(path)
        self._upsert(profile.records)
        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {len(profile.records)} US stations from {profile.source_rows} rows; "
                f"removed {profile.exact_duplicates} exact duplicates, excluded "
                f"{profile.non_us_rows} non-US rows, skipped "
                f"{profile.malformed_rows} malformed rows."
            )
        )
        if options["skip_geocoding"]:
            return
        if not settings.GEOAPIFY_API_KEY:
            raise CommandError("Set GEOAPIFY_API_KEY to a key on Geoapify's no-card Free plan.")
        client = GeoapifyBatchClient(settings.GEOAPIFY_API_KEY)
        if options["resume"]:
            self._resume(client, options["wait"])
            return
        self._submit(client, path, profile.records, max_addresses=options["max_addresses"])
        if options["wait"]:
            self._resume(client, wait=True)

    @staticmethod
    @transaction.atomic
    def _upsert(records: tuple[StationRecord, ...]) -> None:
        """Idempotently persist normalized station records."""
        for record in records:
            FuelStation.objects.update_or_create(
                opis_id=record.opis_id,
                defaults={
                    "rack_id": record.rack_id,
                    "name": record.name,
                    "address": record.address,
                    "city": record.city,
                    "state": record.state,
                    "retail_price": record.retail_price,
                    "source_row_count": record.source_row_count,
                },
            )

    def _submit(
        self,
        client: GeoapifyBatchClient,
        path: Path,
        records: tuple[StationRecord, ...],
        max_addresses: int,
    ) -> None:
        """Submit unprocessed station addresses within the free quota."""
        if not 1 <= max_addresses <= 5900:
            raise CommandError(
                "--max-addresses must be between 1 and 5900 for the free daily quota."
            )
        fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
        pending_ids = {
            station_id
            for batch in GeocodeBatch.objects.all()
            for item in batch.queries
            for station_id in item["station_ids"]
        }
        grouped: dict[str, list[StationRecord]] = defaultdict(list)
        for record in records:
            if record.opis_id not in pending_ids:
                grouped[record.address_key].append(record)
        items = [
            {
                "query": min(group, key=lambda record: record.opis_id).geocode_query,
                "station_ids": [record.opis_id for record in group],
            }
            for group in grouped.values()
        ][:max_addresses]
        for offset in range(0, len(items), 1000):
            chunk = items[offset : offset + 1000]
            job_id = client.submit([item["query"] for item in chunk])
            GeocodeBatch.objects.create(
                provider_job_id=job_id,
                source_fingerprint=fingerprint,
                queries=chunk,
            )
            self.stdout.write(f"Submitted free batch {job_id} with {len(chunk)} addresses.")

    def _resume(self, client: GeoapifyBatchClient, wait: bool) -> None:
        """Poll and apply outstanding geocoding batches."""
        pending = list(GeocodeBatch.objects.filter(status=GeocodeBatch.Status.PENDING))
        while pending:
            remaining: list[GeocodeBatch] = []
            for batch in pending:
                results = client.result(batch.provider_job_id)
                if results is None:
                    remaining.append(batch)
                    continue
                self._apply_results(batch, results)
                self.stdout.write(self.style.SUCCESS(f"Completed batch {batch.provider_job_id}."))
            if not wait or not remaining:
                if remaining:
                    self.stdout.write(
                        f"{len(remaining)} batches are still processing; rerun with --resume."
                    )
                return
            time.sleep(5)
            pending = remaining

    @staticmethod
    @transaction.atomic
    def _apply_results(batch: GeocodeBatch, results: list[dict[str, Any]]) -> None:
        """Apply validated provider results to associated stations."""
        if len(results) != len(batch.queries):
            raise CommandError("Batch result length does not match the submitted address count.")
        for item, result in zip(batch.queries, results, strict=True):
            rank = result.get("rank", {})
            confidence = Decimal(str(rank.get("confidence", result.get("confidence", 0))))
            result_type = str(result.get("result_type", ""))
            country_code = str(result.get("country_code", "")).lower()
            accepted = (
                country_code == "us"
                and result_type in ACCEPTED_RESULT_TYPES
                and confidence >= Decimal("0.70")
                and result.get("lat") is not None
                and result.get("lon") is not None
            )
            for station in FuelStation.objects.filter(opis_id__in=item["station_ids"]):
                station.geocode_confidence = confidence
                station.geocode_match_type = result_type
                station.geocoded_at = timezone.now()
                station.latitude = Decimal(str(result["lat"])) if accepted else None
                station.longitude = Decimal(str(result["lon"])) if accepted else None
                station.save(
                    update_fields=(
                        "geocode_confidence",
                        "geocode_match_type",
                        "geocoded_at",
                        "latitude",
                        "longitude",
                    )
                )
        batch.completed_at = timezone.now()
        batch.save(update_fields=("completed_at", "updated_at"))
