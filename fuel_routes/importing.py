"""CSV parsing and normalization for supplied station prices."""

import csv
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import median

from fuel_routes.models import US_STATE_CODES

EXPECTED_COLUMNS = (
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Rack ID",
    "Retail Price",
)


class StationDataError(ValueError):
    """Report an invalid station CSV structure."""


@dataclass(frozen=True)
class StationRecord:
    """Represent one normalized station import record."""

    opis_id: int
    rack_id: int
    name: str
    address: str
    city: str
    state: str
    retail_price: Decimal
    source_row_count: int

    @property
    def address_key(self) -> str:
        """Return a normalized key for shared geocoding."""
        return "|".join((self.address.casefold(), self.city.casefold(), self.state.casefold()))

    @property
    def geocode_query(self) -> str:
        """Return the provider query for this station."""
        return f"{self.name}, {self.address}, {self.city}, {self.state}, USA"


@dataclass(frozen=True)
class ImportProfile:
    """Summarize normalized records and rejected source rows."""

    records: tuple[StationRecord, ...]
    source_rows: int
    exact_duplicates: int
    non_us_rows: int
    malformed_rows: int


def profile_station_csv(path: Path) -> ImportProfile:
    """Parse, validate, deduplicate, and aggregate a station CSV."""
    with path.open(newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        if tuple(reader.fieldnames or ()) != EXPECTED_COLUMNS:
            raise StationDataError("CSV columns do not match the required schema.")
        raw_rows = [{key: (value or "").strip() for key, value in row.items()} for row in reader]

    rows_by_value = {tuple(row[column] for column in EXPECTED_COLUMNS): row for row in raw_rows}
    unique_rows = list(rows_by_value.values())
    exact_duplicates = len(raw_rows) - len(unique_rows)
    grouped: dict[int, list[dict[str, str]]] = defaultdict(list)
    non_us_rows = 0
    malformed_rows = 0

    for row in unique_rows:
        try:
            opis_id = int(row["OPIS Truckstop ID"])
            int(row["Rack ID"])
            price = Decimal(row["Retail Price"])
            if opis_id <= 0 or price <= 0 or any(not row[column] for column in EXPECTED_COLUMNS):
                raise ValueError
        except (InvalidOperation, TypeError, ValueError):
            malformed_rows += 1
            continue
        if row["State"] not in US_STATE_CODES:
            non_us_rows += 1
            continue
        grouped[opis_id].append(row)

    records: list[StationRecord] = []
    for opis_id, rows in grouped.items():
        identities = {
            (row["Address"].casefold(), row["City"].casefold(), row["State"], row["Rack ID"])
            for row in rows
        }
        if len(identities) != 1:
            malformed_rows += len(rows)
            continue
        canonical = min(rows, key=lambda row: (len(row["Truckstop Name"]), row["Truckstop Name"]))
        records.append(
            StationRecord(
                opis_id=opis_id,
                rack_id=int(canonical["Rack ID"]),
                name=canonical["Truckstop Name"],
                address=canonical["Address"],
                city=canonical["City"],
                state=canonical["State"],
                retail_price=median(Decimal(row["Retail Price"]) for row in rows),
                source_row_count=len(rows),
            )
        )
    return ImportProfile(
        records=tuple(sorted(records, key=lambda record: record.opis_id)),
        source_rows=len(raw_rows),
        exact_duplicates=exact_duplicates,
        non_us_rows=non_us_rows,
        malformed_rows=malformed_rows,
    )
