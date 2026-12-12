-- Station metadata and NOAA's raw readings for Indian temperature stations.
CREATE TABLE IF NOT EXISTS heat.stations
(
    station_id LowCardinality(String),
    country    LowCardinality(String),
    lat        Float64,
    lon        Float64,
    elevation  Float32,
    state      LowCardinality(String),
    name       String,
    wmo_id     String
)
ENGINE = MergeTree
ORDER BY station_id;

CREATE TABLE IF NOT EXISTS heat.countries
(
    country LowCardinality(String),
    name    String
)
ENGINE = MergeTree
ORDER BY country;

-- Long format with NOAA's flags kept: a reading that was never taken is simply absent here,
-- which is how these rows settle what the zeros in heat.noaa mean.
CREATE TABLE IF NOT EXISTS heat.india_raw
(
    station_id LowCardinality(String),
    date       Date32,
    element    LowCardinality(String),
    value      Int32,
    mflag      LowCardinality(String),
    qflag      LowCardinality(String),
    sflag      LowCardinality(String)
)
ENGINE = MergeTree
PARTITION BY intDiv(toYear(date), 10)
ORDER BY (station_id, element, date);

-- pipeline/load_new_days.py is the only writer of india_raw. Each run stages the station files that changed here,
-- then inserts only the rows whose station, element and date india_raw does not hold yet.
CREATE TABLE IF NOT EXISTS heat.india_raw_stage AS heat.india_raw
ENGINE = MergeTree
ORDER BY (station_id, element, date);

-- One row per load. A revised row is one NOAA changed after it was loaded: counted here, not applied.
CREATE TABLE IF NOT EXISTS heat.india_raw_loads
(
    run_id           UUID,
    started          DateTime64(3, 'UTC'),
    finished         DateTime64(3, 'UTC'),
    status           LowCardinality(String) COMMENT 'ok or failed',
    files_checked    UInt32,
    files_changed    UInt32,
    rows_staged      UInt64,
    rows_inserted    UInt64,
    rows_revised     UInt64,
    last_date_before Nullable(Date32),
    last_date_after  Nullable(Date32),
    message          String
)
ENGINE = MergeTree
ORDER BY started;

-- Readings per station, element and month, kept current by a materialized view as each load inserts. Inserting the
-- same rows twice would count them twice here, so the loader checks after every run that this adds up to india_raw.
CREATE TABLE IF NOT EXISTS heat.india_raw_month
(
    station_id LowCardinality(String),
    element    LowCardinality(String),
    year       UInt16,
    month      UInt8,
    readings   UInt32,
    passed_qc  UInt32 COMMENT 'readings with no NOAA quality flag',
    sum_value  Int64
)
ENGINE = SummingMergeTree
ORDER BY (station_id, element, year, month);

CREATE MATERIALIZED VIEW IF NOT EXISTS heat.mv_india_raw_month TO heat.india_raw_month AS
SELECT
    station_id,
    element,
    toUInt16(toYear(date))         AS year,
    toUInt8(toMonth(date))         AS month,
    toUInt32(count())              AS readings,
    toUInt32(countIf(qflag = ''))  AS passed_qc,
    toInt64(sum(value))            AS sum_value
FROM heat.india_raw
GROUP BY station_id, element, year, month;

-- A warehouse loaded before this view existed: fill the rollup once from what india_raw already holds.
INSERT INTO heat.india_raw_month
SELECT
    station_id,
    element,
    toUInt16(toYear(date))         AS year,
    toUInt8(toMonth(date))         AS month,
    toUInt32(count())              AS readings,
    toUInt32(countIf(qflag = ''))  AS passed_qc,
    toInt64(sum(value))            AS sum_value
FROM heat.india_raw
WHERE (SELECT count() FROM heat.india_raw_month) = 0
GROUP BY station_id, element, year, month;
