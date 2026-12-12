# Data incident: repeated daily maximums

| | |
|---|---|
| **Status** | Contained in the analysis. The cause is inferred, not confirmed |
| **Severity** | High. It moves the headline heatwave result ([issue log](issue_log.csv), DQ10) |
| **Affected data** | Daily maximum temperatures at 37 of the 79 Indian stations that could be compared: 23 from December 2010 to early 2016, and 14 in the north-west from around 1990 |
| **Not affected** | Daily minimums at the same stations and dates |
| **Source** | NOAA GHCN-Daily, source S (Global Summary of the Day), as distributed in ClickHouse's Parquet and in NOAA's per-station files |

## Summary

A daily maximum identical to the previous day's, to a tenth of a degree, normally covers about 4% of days. At 23 stations it jumped from 14% to 31% of days within one month, at the end of 2010, held for five years, and fell back in early 2016. A second group of 14 stations in the north-west stepped up around 1990. Minimums at the same stations never moved.

Left alone, the artefact overstates the rise in heatwave days, and it makes days look as if they warm faster than nights. The analysis now sorts stations by when the artefact reached them and reports every heat result three ways. No document found so far describes the change, so the cause is inferred from the data.

## Impact

| Result | Effect |
|---|---|
| Rise in heatwave days, 1982-89 to the 2010s, 28 stations | +64% as recorded (95% interval 15% to 110%), +31% with every repeat removed (-6% to 70%). The truth is probably in between: removing every repeat also removes genuine hot days |
| The same, at the 14 panel stations that stepped at 2011 | +46% as recorded, +6% with repeats removed |
| The same, at the 10 stations repeats never touched | +55% as recorded (1% to 107%), +59% with repeats removed. Removing repeats barely moves them, as it should. IMD's own count at 103 stations rose 45% |
| Days against nights, 31 stations | Days +0.28°C a decade, nights +0.21°C. At the 13 never-affected stations the two are level, at +0.28 and +0.27°C. Nights warmed faster at only 2 of 12 stations that stepped at 2011 |
| Mean temperature | From 2006-10 to 2011-15 the day-night gap at 20 stations that stepped widened by 0.3°C more than at 32 clean stations (interval 0.04 to 0.56). A copied peak lifts the mean, not just counts above a threshold |

## How it was found

Not by a rule. The plan had no check for repeated readings, and [plan_corrections.md](plan_corrections.md) lists the artefact among the findings the plan did not anticipate.

It surfaced during the check of the hottest readings against published records. Churu's 50.8°C on 1 June 2019 and 50.5°C on 28 May 2024 are both documented by IMD, and the data matched both exactly. But in both cases the next day held the identical value. Two identical record highs on consecutive days prompted the question of how common that is.

## When it happened, in the data

| When | Share of days repeating the previous maximum |
|---|---|
| 1988 to 1991 | North-western group: 2.2% in 1988, 17.9% in 1991, 27.4% by 2005 |
| 2001-10 | Stations that later stepped: median 5.2% |
| October 2010 | 9.8% across the 23 stations that stepped |
| November 2010 | 14.1% |
| December 2010 | 30.6% |
| January 2011 | 31.4% |
| 2011-15 | Median station 30.7%. Their minimums: 4.8%, against 4.7% in 2001-10 |
| December 2015 | 31.8% |
| January 2016 | 20.1% |
| February 2016 | 10.6% |
| March 2016 | 8.4% |
| 2016-19 | Median station 6.2% |

Stations that were never affected sat at a median of 3.7% in 2011-15.

## How it was investigated

In order, as the [notebook](../notebooks/how_the_problems_were_found.ipynb) walks through it:

1. **Year by year.** In the hot season, at the stations with normals, the share went from 8.5% in 2010 to 18.4% in 2011. Weather cannot double a statistic like that in a year.
2. **A first conclusion that was too strong.** Removing every repeat cuts the rise in heatwave days from 64% to 31%, with an interval that includes zero. That suggested about half the rise was artefact. It over-corrects, because natural repeats and genuine hot days go too.
3. **A prediction that failed.** If a day's peak were carried forward in time, the reading after a repeated pair should be lower more often than the reading before it. The two rates match, at 61.2% and 61.5% in 2011-24. That ruled out the simple version and prompted a look at individual stations.
4. **All or nothing.** Between 2001-10 and 2011-15, 23 stations rose by more than 15 points, and none by 5 to 15. Stations either have it or do not.
5. **Regional.** 22 of the 23 stations are in the area of IMD's Chennai centre, plus New Delhi; Port Blair is the one station in that area without it. None of Maharashtra's 7 stations have it. The early group falls in six north-western states. Weather does not follow administrative lines.
6. **Sudden, and only maximums.** It starts and stops within weeks, and minimums at the same stations and dates stay at their natural level throughout.
7. **On peaks.** A repeated pair is a local peak if the days either side are both lower. At stations that stepped, repeated maximums sit on peaks 5.7 times as often as on troughs. At clean stations the ratio is 1.3, and for minimums at the affected stations 1.2.

## Root cause, inferred

At these stations and in these periods, the daily maximum behaves as if it came from a window that can include the previous day's peak. Such a window repeats a hot day's maximum into the next day. It fits all of the evidence:

- Repeats pile up on local peaks, which a window that catches the previous day's peak produces, and natural repeats do not.
- Only the maximum is affected.
- A rolling window looks both ways in time, which fits the failed forward-carry prediction.
- It switches on and off by region within a month, which points to processing at a regional centre or at NOAA, not to instruments at each station.

NOAA's readme says source S values are derived from hourly synoptic reports and "may differ significantly" from true daily data. That is the general caution. No document from NOAA or IMD found so far describes a change for these stations in 2010 or 2016, so this remains an inference.

## Resolution

| Change | Where |
|---|---|
| Stations are sorted into groups by rule: stepped at 2011, stepped around 1990, never affected, other, and too little data | `pipeline/repeat_groups.py`, [methods](methods.md#repeated-readings) |
| Every heat result is reported as recorded, with every repeat removed, and at never-affected stations only | `sql/03_india_base.sql` marks each repeat, `sql/questions/q1_heatwave_seasons.sql` counts with and without them, `pipeline/findings.py` splits by group |
| The README, brief, site and dashboard show the three estimates, the map of groups and the monthly onset | [README](../README.md#the-artefact), `outputs/charts/repeats_by_group.png`, `outputs/charts/repeat_groups_map.png` |
| The check runs with every build | `sql/dq_checks.sql`, DQ10 |
| Tests fail if the grouping stops being a clean split, or if removing repeats moves the never-affected stations by more than 10 points | `tests/test_reports.py` |

The published conclusion is that heatwave days probably rose by about a third to a half from 1982-89 to the 2010s, and that the record overstates the rise where the artefact applies.

## What the response got wrong

- **The first conclusion overreached.** "About half the rise is artefact" rested on removing every repeat, which also removes real heat. Comparing groups of stations, and checking against IMD's own count, gave a more defensible range.
- **The first explanation was wrong.** It took a failed prediction to move from "the peak is carried forward" to a test that could tell the explanations apart.
- **Detection depended on someone noticing.** A check of two record highs found it, and no rule in the plan would have.

## Open items

- **The cause is unconfirmed.** A NOAA or IMD document on how source S computed the daily maximum for these stations between 2010 and 2016 would settle it.
- **The warming-rate ranking is not split by group.** Three of the four fastest-warming stations are in an affected group: Jaipur stepped around 1990, and Machilipatnam and Thiruvananthapuram stepped at 2011. The effect on each station's rate was not measured.
- **New days are not checked for repeats.** DQ10 reads `heat.india_days`, which stops at 2024. From 2025 NOAA's files carry Indian maximums from a different source (DQ13), and the [daily loader](../pipeline/load_new_days.py) now keeps them current. On 12 December 2026, maximums in NOAA's raw files repeated the previous day on 17.4% of consecutive days in 2024 (source S, 138 stations) and on 7.1% in both 2025 (source 2, 54 stations) and 2026 (source 2, 70 stations). The station sets differ, so these figures are a reason to watch, not a finding. This query measures it:

```sql
WITH t AS (
    SELECT station_id, date, value, sflag,
           lagInFrame(value) OVER w AS prev_value, lagInFrame(date) OVER w AS prev_date
    FROM heat.india_raw
    WHERE element = 'TMAX' AND qflag = '' AND date >= '2023-01-01'
    WINDOW w AS (PARTITION BY station_id ORDER BY date ROWS BETWEEN 1 PRECEDING AND CURRENT ROW)
)
SELECT toYear(date) AS year, sflag, uniqExact(station_id) AS stations,
       round(100 * countIf(prev_date = date - 1 AND value = prev_value) / countIf(prev_date = date - 1), 1) AS repeat_pct
FROM t
GROUP BY year, sflag
ORDER BY year, sflag;
```

## Evidence

All figures above come from the saved results, so they can be checked without ClickHouse.

| File | What it holds |
|---|---|
| `data/mart/findings.json`, key `repeats` | Group sizes, onset and offset months, peak ratios, the day-night gap test |
| `data/mart/repeats_by_year.csv`, `repeat_months_jumped.csv` | Shares by year, and by month at the stations that stepped |
| `data/mart/station_repeat_groups.csv`, `repeat_groups_by_state.csv` | Each station's group and window shares, and groups by state |
| `data/mart/repeat_peak_ratios.csv` | Peaks against troughs, by group and reading |
| [plan_corrections.md](plan_corrections.md) | Where it sits among the other findings the plan did not anticipate |
