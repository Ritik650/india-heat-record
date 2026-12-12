"""The new-days loader, run against a real ClickHouse server in a database of its own, never heat itself.

Skips when no server is reachable. CI starts a ClickHouse service container, so these run on every push.
"""
import os
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DB = "heat_feed_test"
HEADER = "ID,DATE,ELEMENT,DATA_VALUE,M_FLAG,Q_FLAG,S_FLAG,OBS_TIME\n"
START = date(2026, 11, 1)


def day(n: int) -> date:
    return START + timedelta(days=n - 1)


def write_station(folder: Path, station: str, days: list[int], revised: dict[int, int] | None = None) -> None:
    """A station file in NOAA's by_station format: maximum, minimum and rain each day, plus elements the loader skips."""
    revised = revised or {}
    lines = []
    for n in days:
        stamp = day(n).strftime("%Y%m%d")
        lines += [
            f"{station},{stamp},TMAX,{revised.get(n, 300 + n)},,,S,",
            f"{station},{stamp},TMIN,{200 + n},,,S,",
            f"{station},{stamp},PRCP,{n % 3 * 10},,,S,",
            f"{station},{stamp},TAVG,{250 + n},H,,S,",
            f"{station},{stamp},SNWD,0,,,S,",
        ]
    (folder / f"{station}.csv").write_text(HEADER + "\n".join(lines) + "\n", encoding="ascii")


@pytest.fixture
def feed(tmp_path):
    from common import client

    try:
        admin = client("default")
        admin.command("SELECT 1")
    except Exception as error:  # noqa: BLE001
        pytest.skip(f"no ClickHouse server: {error}")
    admin.command(f"DROP DATABASE IF EXISTS {DB} SYNC")
    admin.command(f"CREATE DATABASE {DB}")
    files = tmp_path / "by_station"
    files.mkdir()
    yield client(DB), files, tmp_path / "load.lock"
    admin.command(f"DROP DATABASE IF EXISTS {DB} SYNC")


def load(files: Path, lock: Path) -> dict:
    import load_new_days

    return load_new_days.run(database=DB, source=files, lock=lock)


def count(ch, sql: str) -> int:
    return int(ch.command(sql))


def rollup_matches_raw(ch) -> bool:
    raw = ch.query(f"""
        SELECT station_id, element, toYear(date) AS year, toMonth(date) AS month, count(), countIf(qflag = ''), sum(value)
        FROM {DB}.india_raw GROUP BY station_id, element, year, month ORDER BY station_id, element, year, month""").result_rows
    rollup = ch.query(f"""
        SELECT station_id, element, year, month, sum(readings), sum(passed_qc), sum(sum_value)
        FROM {DB}.india_raw_month GROUP BY station_id, element, year, month ORDER BY station_id, element, year, month""").result_rows
    return [tuple(r) for r in raw] == [tuple(r) for r in rollup]


def test_a_second_run_over_the_same_files_inserts_nothing(feed):
    ch, files, lock = feed
    write_station(files, "IN000000001", list(range(1, 11)))
    write_station(files, "IN000000002", list(range(1, 11)))

    first = load(files, lock)
    assert first["rows_staged"] == first["rows_inserted"] == 60  # TAVG and SNWD are not loaded
    assert first["last_date_before"] is None and first["last_date_after"] == day(10)

    second = load(files, lock)
    assert second["rows_staged"] == 60 and second["rows_inserted"] == 0 and second["rows_revised"] == 0
    assert count(ch, f"SELECT count() FROM {DB}.india_raw") == 60
    assert rollup_matches_raw(ch)
    log = ch.query(f"SELECT status, rows_inserted FROM {DB}.india_raw_loads ORDER BY started").result_rows
    assert log == [("ok", 60), ("ok", 0)]


def test_new_and_late_days_load_and_revisions_are_logged_not_applied(feed):
    ch, files, lock = feed
    write_station(files, "IN000000001", [n for n in range(1, 11) if n != 5])
    load(files, lock)

    # NOAA's next copy: day 5 arrives late, days 11 and 12 are new, and day 3's maximum has been revised.
    write_station(files, "IN000000001", list(range(1, 13)), revised={3: 999})
    second = load(files, lock)
    assert second["rows_inserted"] == 9  # three elements on each of days 5, 11 and 12
    assert second["rows_revised"] == 1
    assert second["last_date_before"] == day(10) and second["last_date_after"] == day(12)
    kept = count(ch, f"SELECT value FROM {DB}.india_raw WHERE element = 'TMAX' AND date = '{day(3)}'")
    assert kept == 303, "a revised reading must not replace the loaded one"
    assert count(ch, f"SELECT count() - uniqExact(station_id, element, date) FROM {DB}.india_raw") == 0
    assert rollup_matches_raw(ch)


def test_a_failed_run_is_logged_and_the_next_one_completes_it(feed):
    ch, files, lock = feed
    write_station(files, "IN000000001", list(range(1, 6)))
    broken = files / "IN000000002.csv"
    broken.write_text(HEADER + "IN000000002,20261101,TMAX,not-a-number,,,S,\n", encoding="ascii")
    with pytest.raises(ValueError):
        load(files, lock)
    status, message = ch.query(f"SELECT status, message FROM {DB}.india_raw_loads").result_rows[0]
    assert status == "failed" and "ValueError" in message
    assert count(ch, f"SELECT count() FROM {DB}.india_raw") == 0
    assert not lock.exists(), "a failed run must release the lock"

    write_station(files, "IN000000002", list(range(1, 6)))
    assert load(files, lock)["rows_inserted"] == 30
    assert rollup_matches_raw(ch)


def test_only_one_load_runs_at_a_time(feed):
    _, files, lock = feed
    write_station(files, "IN000000001", [1])
    lock.write_text("1234 another run\n")
    with pytest.raises(SystemExit, match="another load is running"):
        load(files, lock)
    assert lock.exists(), "the other run's lock must be left alone"

    hours_ago = time.time() - 7 * 3600
    os.utime(lock, (hours_ago, hours_ago))
    assert load(files, lock)["rows_inserted"] == 3, "a lock older than six hours is stale"


def test_ncei_gzipped_files_read_the_same_as_the_mirror_files(tmp_path):
    """NCEI's station files are gzipped and have no header line; the mirror's have one. The rows must not differ."""
    import gzip

    import load_new_days

    write_station(tmp_path, "IN000000001", [1, 2, 31])
    plain = tmp_path / "IN000000001.csv"
    lines = plain.read_text(encoding="ascii").splitlines(keepends=True)[1:]
    gzipped = tmp_path / "ncei" / "IN000000001.csv.gz"
    gzipped.parent.mkdir()
    with gzip.open(gzipped, "wt", encoding="ascii", newline="") as handle:
        handle.writelines(lines)
    rows = list(load_new_days.raw_rows(plain))
    assert len(rows) == 9 and {r[2] for r in rows} == {"TMAX", "TMIN", "PRCP"}
    assert rows[-1][:4] == ["IN000000001", date(2026, 12, 1), "PRCP", 10]
    assert list(load_new_days.raw_rows(gzipped)) == rows
    assert load_new_days.station_files(gzipped.parent) == [gzipped]


def test_the_analysis_reads_the_raw_feed_only_up_to_2024():
    """New days must never move a published result: the only analysis read of india_raw stops at 2024."""
    base = (ROOT / "sql" / "03_india_base.sql").read_text(encoding="utf8")
    feed_read = base[base.index("FROM heat.india_raw"):]
    assert "WHERE date BETWEEN '2022-09-08' AND '2024-12-31'" in feed_read.split(";")[0]
