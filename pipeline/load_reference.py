"""Load NOAA's station list and country list into ClickHouse.

NOAA's raw Indian station files go into heat.india_raw through pipeline/load_new_days.py, which loads only new days.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import GHCN, REFERENCE, SQL, client, run_sql_file  # noqa: E402


def stations() -> list[list]:
    """Fixed-width fields as documented in NOAA's readme, section IV."""
    rows = []
    with open(GHCN / "ghcnd-stations.txt", encoding="ascii") as handle:
        for line in handle:
            rows.append([
                line[0:11], line[0:2], float(line[12:20]), float(line[21:30]), float(line[31:37]),
                line[38:40].strip(), line[41:71].strip(), line[80:85].strip(),
            ])
    return rows


def countries() -> list[list]:
    with open(REFERENCE / "ghcnd-countries.txt", encoding="ascii") as handle:
        return [[line[0:2], line[3:].strip()] for line in handle]


def main() -> None:
    ch = client()
    run_sql_file(ch, SQL / "02_reference.sql")
    for table in ("stations", "countries"):
        ch.command(f"TRUNCATE TABLE heat.{table}")
    ch.insert("stations", stations(), column_names=["station_id", "country", "lat", "lon", "elevation", "state", "name", "wmo_id"])
    ch.insert("countries", countries(), column_names=["country", "name"])
    print(f"stations {ch.command('SELECT count() FROM heat.stations')}, countries {ch.command('SELECT count() FROM heat.countries')}")


if __name__ == "__main__":
    main()
