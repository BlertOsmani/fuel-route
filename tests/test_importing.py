from pathlib import Path

import pytest

from fuel_routes.importing import StationDataError, profile_station_csv

HEADER = "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"


def test_profile_deduplicates_aggregates_and_excludes_non_us(tmp_path: Path) -> None:
    path = tmp_path / "stations.csv"
    path.write_text(
        HEADER
        + "1,Alpha,I-80 Exit 1,Omaha,NE,10,3.100\n"
        + "1,Alpha,I-80 Exit 1,Omaha,NE,10,3.100\n"
        + "1,Alpha,I-80 Exit 1,Omaha,NE,10,3.500\n"
        + "2,Beta,I-90 Exit 2,Toronto,ON,20,4.000\n"
        + "bad,Broken,I-5 Exit 3,Portland,OR,30,nope\n",
        encoding="utf-8",
    )

    profile = profile_station_csv(path)

    assert profile.source_rows == 5
    assert profile.exact_duplicates == 1
    assert profile.non_us_rows == 1
    assert profile.malformed_rows == 1
    assert len(profile.records) == 1
    assert profile.records[0].opis_id == 1
    assert str(profile.records[0].retail_price) == "3.300"
    assert profile.records[0].source_row_count == 2


def test_profile_rejects_wrong_schema(tmp_path: Path) -> None:
    path = tmp_path / "stations.csv"
    path.write_text("id,name\n1,Alpha\n", encoding="utf-8")

    with pytest.raises(StationDataError, match="columns"):
        profile_station_csv(path)
