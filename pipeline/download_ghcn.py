"""Download NOAA's station metadata and the coastline used to classify stations.

NOAA's raw per-station files for Indian stations are fetched by pipeline/load_new_days.py, which downloads a file
only when NOAA's copy has changed and loads only the days not already in heat.india_raw. Those files keep NOAA's
flags, which the ClickHouse Parquet dropped, so they settle which zeros are real and which source each value came from.

Usage: python pipeline/download_ghcn.py
"""
from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import GHCN, GHCN_BASE, RAW  # noqa: E402

METADATA = ["ghcnd-stations.txt", "ghcnd-inventory.txt", "ghcnd-version.txt", "readme.txt"]
COASTLINE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_coastline.geojson"


def fetch_url(url: str, target: Path) -> None:
    if target.exists() and target.stat().st_size > 0:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=300) as response:
        target.write_bytes(response.read())


def main() -> None:
    for name in METADATA:
        fetch_url(f"{GHCN_BASE}/{name}", GHCN / name)
    fetch_url(COASTLINE, RAW / "geo" / "ne_50m_coastline.geojson")
    print(f"NOAA metadata and the coastline are in {GHCN} and {RAW / 'geo'}; next, pipeline/load_reference.py")


if __name__ == "__main__":
    main()
