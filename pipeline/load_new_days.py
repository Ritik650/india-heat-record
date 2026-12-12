"""Load new days of NOAA's raw Indian station files into heat.india_raw, and nothing else.

    python pipeline/load_new_days.py                  fetch the station files that changed, then load them
    python pipeline/load_new_days.py --no-download    load the files already in data/raw/ghcn/by_station
    python pipeline/load_new_days.py --source DIR     load station files from DIR instead (the tests use this)

The station files come from NCEI, which rebuilds them every night. The copies on NOAA's AWS mirror, which the first
load used, are rebuilt less often: on 12 December 2026 NCEI's files ran to 7 December and the mirror's, last rebuilt
on 18 November, stopped at 10 November. Both have the same rows; NCEI's are gzipped and have no header line.

The first run is the backfill: the table is empty, so every row is new. After that, NOAA's ETag says which of the
station files changed since the last download, and only those are fetched and staged. A staged row goes into
heat.india_raw only if its station, element and date are not there yet. That makes a re-run harmless (it finds
nothing new), and it also picks up a day a station reported late, which a "load everything after the last date"
rule would skip for good.

A row NOAA has since revised (same station, element and date, new value or flag) is counted and logged, not applied:
the monthly rollup that a materialized view keeps would count it twice, and every published result reads a window
that ends in 2024. A full rebuild takes revisions in. Each run is logged in heat.india_raw_loads, and a run that
leaves the rollup out of step with the raw table fails.

Schedule it with infra/new_days.sh (cron, in Linux or WSL) or infra/schedule_new_days.ps1 (Windows).
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import BY_STATION, CH_DATABASE, GHCN, GHCN_BASE, ROOT, SQL, client, run_sql_file  # noqa: E402

STATION_URL = "https://www.ncei.noaa.gov/pub/data/ghcn/daily/by_station/{station}.csv.gz"
ELEMENTS = {"TMAX", "TMIN", "PRCP"}
TEMPERATURE = {"TMAX", "TMIN", "TAVG"}
RAW_COLUMNS = ["station_id", "date", "element", "value", "mflag", "qflag", "sflag"]
BATCH = 500_000
ETAGS = GHCN / "etags.json"
LOCK = ROOT / "data" / "tmp" / "load_new_days.lock"
STALE_LOCK_SECONDS = 6 * 3600

# Rows in the staged files that are not in india_raw yet. LIMIT 1 BY guards against a file listing a key twice.
NEW_ROWS = """
SELECT s.station_id, s.date, s.element, s.value, s.mflag, s.qflag, s.sflag
FROM (SELECT * FROM {db}.india_raw_stage LIMIT 1 BY station_id, element, date) AS s
LEFT ANTI JOIN
(
    SELECT station_id, element, date
    FROM {db}.india_raw
    WHERE station_id IN (SELECT DISTINCT station_id FROM {db}.india_raw_stage)
) AS r USING (station_id, element, date)
"""

# Keys already loaded whose value or flags NOAA has changed since.
REVISED_ROWS = """
SELECT count()
FROM {db}.india_raw_stage AS s
INNER JOIN
(
    SELECT station_id, element, date, value, mflag, qflag, sflag
    FROM {db}.india_raw
    WHERE station_id IN (SELECT DISTINCT station_id FROM {db}.india_raw_stage)
) AS r USING (station_id, element, date)
WHERE (s.value, s.mflag, s.qflag, s.sflag) != (r.value, r.mflag, r.qflag, r.sflag)
"""


def temperature_stations(inventory: Path = GHCN / "ghcnd-inventory.txt") -> list[str]:
    """Every Indian station that ever reported a temperature, from NOAA's inventory."""
    stations = set()
    with open(inventory, encoding="ascii") as handle:
        for line in handle:
            if line.startswith("IN") and line[31:35] in TEMPERATURE:
                stations.add(line[:11])
    return sorted(stations)


def fetch_if_changed(url: str, target: Path, etags: dict[str, str]) -> bool:
    """Download url to target unless NOAA's ETag says the copy on disk is current. True when the file changed."""
    request = urllib.request.Request(url)
    if target.exists() and url in etags:
        request.add_header("If-None-Match", etags[url])
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                body = response.read()
                etag = response.headers.get("ETag")
            break
        except urllib.error.HTTPError as error:
            if error.code == 304:
                return False
            if attempt == 3 or error.code < 500:
                raise
        except OSError:
            if attempt == 3:
                raise
        time.sleep(5 * (attempt + 1))
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    part.write_bytes(body)
    part.replace(target)
    if etag:
        etags[url] = etag
    return True


def download() -> tuple[list[Path], int, dict[str, str]]:
    """Refresh the inventory and every Indian temperature station's file.

    Returns the changed files, how many were checked, and the new ETags. The caller saves the ETags only after the
    rows are loaded: a file fetched by a run that then failed must count as changed next time, or its rows would be
    skipped for good.
    """
    etags = json.loads(ETAGS.read_text()) if ETAGS.exists() else {}
    fetch_if_changed(f"{GHCN_BASE}/ghcnd-inventory.txt", GHCN / "ghcnd-inventory.txt", etags)
    stations = temperature_stations()

    def one(station: str) -> Path | None:
        target = BY_STATION / f"{station}.csv.gz"
        return target if fetch_if_changed(STATION_URL.format(station=station), target, etags) else None

    with ThreadPoolExecutor(max_workers=6) as pool:
        changed = [path for path in pool.map(one, stations) if path is not None]
    return changed, len(stations), etags


def station_files(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.csv")) + sorted(folder.glob("*.csv.gz"))


def raw_rows(path: Path):
    """The maximum, minimum and rain rows of one station file: NCEI's (gzipped, no header) or the mirror's (a header)."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", newline="", encoding="ascii") as handle:
        for station, day, element, value, mflag, qflag, sflag, *_ in csv.reader(handle):
            if element in ELEMENTS:
                yield [station, date(int(day[:4]), int(day[4:6]), int(day[6:8])), element, int(value), mflag, qflag, sflag]


def stage(ch, db: str, files: list[Path]) -> int:
    ch.command(f"TRUNCATE TABLE {db}.india_raw_stage")
    batch: list[list] = []
    total = 0
    for path in files:
        batch.extend(raw_rows(path))
        if len(batch) >= BATCH:
            ch.insert(f"{db}.india_raw_stage", batch, column_names=RAW_COLUMNS)
            total += len(batch)
            batch = []
    if batch:
        ch.insert(f"{db}.india_raw_stage", batch, column_names=RAW_COLUMNS)
        total += len(batch)
    return total


def merge(ch, db: str) -> dict:
    """Insert the staged rows that are new. Re-running this with the same stage inserts nothing."""
    before = int(ch.command(f"SELECT count() FROM {db}.india_raw"))
    last_before = last_date(ch, db)
    expected = int(ch.command(f"SELECT count() FROM ({NEW_ROWS.format(db=db)})"))
    revised = int(ch.command(REVISED_ROWS.format(db=db)))
    if expected:
        ch.command(f"INSERT INTO {db}.india_raw {NEW_ROWS.format(db=db)}")
    after = int(ch.command(f"SELECT count() FROM {db}.india_raw"))
    if after - before != expected:
        raise RuntimeError(f"expected to insert {expected:,} rows, but india_raw grew by {after - before:,}")
    rollup = int(ch.command(f"SELECT sum(readings) FROM {db}.india_raw_month"))
    if rollup != after:
        raise RuntimeError(f"india_raw_month counts {rollup:,} readings, india_raw holds {after:,}: rows were counted twice or lost")
    return {"rows_inserted": expected, "rows_revised": revised, "last_date_before": last_before,
            "last_date_after": last_date(ch, db)}


def last_date(ch, db: str) -> date | None:
    return ch.query(f"SELECT if(count() = 0, NULL, max(date)) FROM {db}.india_raw").result_rows[0][0]


@contextmanager
def single_run(lock: Path):
    """Only one loader at a time: two runs would share the stage table. A lock older than six hours is stale."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    if lock.exists() and time.time() - lock.stat().st_mtime > STALE_LOCK_SECONDS:
        lock.unlink(missing_ok=True)
    try:
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise SystemExit(f"another load is running ({lock} exists); not starting a second one") from None
    os.write(handle, f"{os.getpid()} {datetime.now(UTC).isoformat()}\n".encode())
    os.close(handle)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


LOG_COLUMNS = ["run_id", "started", "finished", "status", "files_checked", "files_changed", "rows_staged", "rows_inserted",
               "rows_revised", "last_date_before", "last_date_after", "message"]


def log_run(ch, db: str, run: dict) -> None:
    ch.insert(f"{db}.india_raw_loads", [[run[c] for c in LOG_COLUMNS]], column_names=LOG_COLUMNS)


def run(database: str = CH_DATABASE, source: Path | None = None, fetch: bool = True, lock: Path = LOCK) -> dict:
    """One load: refresh files, stage the changed ones, insert what is new, check the rollup, log the run."""
    with single_run(lock):
        ch = client(database)
        run_sql_file(ch, SQL / "02_reference.sql", database=database)
        result: dict = {"run_id": uuid.uuid4(), "started": datetime.now(UTC), "status": "failed", "message": "",
                        "files_checked": 0, "files_changed": 0, "rows_staged": 0, "rows_inserted": 0, "rows_revised": 0,
                        "last_date_before": None, "last_date_after": None}
        etags = None
        try:
            if source is not None:
                files = station_files(Path(source))
                result["files_checked"] = len(files)
            elif fetch:
                files, result["files_checked"], etags = download()
            else:
                files = station_files(BY_STATION)
                result["files_checked"] = len(files)
            result["files_changed"] = len(files)
            result["rows_staged"] = stage(ch, database, files)
            result |= merge(ch, database)
            result["status"] = "ok"
            if etags is not None:
                ETAGS.parent.mkdir(parents=True, exist_ok=True)
                ETAGS.write_text(json.dumps(etags, indent=1, sort_keys=True))
        except Exception as error:
            result["message"] = f"{type(error).__name__}: {error}"[:1000]
            raise
        finally:
            result["finished"] = datetime.now(UTC)
            log_run(ch, database, result)
        return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", type=Path, help="load the station CSVs in this folder instead of NOAA's")
    ap.add_argument("--no-download", action="store_true", help="load the files already downloaded")
    a = ap.parse_args()
    started = time.time()
    r = run(source=a.source, fetch=not a.no_download)
    print(f"{r['files_changed']} of {r['files_checked']} station files changed; staged {r['rows_staged']:,} rows; "
          f"inserted {r['rows_inserted']:,} new; {r['rows_revised']:,} already-loaded rows revised by NOAA, not applied; "
          f"last date {r['last_date_before']} -> {r['last_date_after']}; {time.time() - started:.0f}s", flush=True)


if __name__ == "__main__":
    main()
