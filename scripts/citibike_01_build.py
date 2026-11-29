"""Download Citi Bike trip data and reduce it to small aggregate tables.

Source: https://citibikenyc.com/system-data  (files live in the public S3 bucket
https://s3.amazonaws.com/tripdata/). NYC files only; Jersey City (JC-) files are skipped.

The raw data is ~35 GB of zipped CSV (hundreds of millions of rides), far too big for a
static website. This script streams one zip at a time: it extracts each CSV, normalises
the two schemas Citi Bike has used, adds the rides to running aggregates in a DuckDB
file, and deletes the raw files. It can be stopped and re-run; finished files are skipped.

    python scripts/citibike_01_build.py                 # all years
    python scripts/citibike_01_build.py --years 2023 2024
    python scripts/citibike_01_build.py --export-only   # just rewrite data/processed/citibike

Output (small, committed to git): data/processed/citibike/*.parquet
"""
from __future__ import annotations

import argparse
import re
import shutil
import urllib.request
import zipfile
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "citibike"
OUT = ROOT / "data" / "processed" / "citibike"
DB = RAW / "citibike_agg.duckdb"
BUCKET = "https://s3.amazonaws.com/tripdata/"

# NYC bounding box, used to drop bad coordinates (old files contain 0,0 and test stations)
LAT, LNG = (40.45, 40.95), (-74.30, -73.65)
MIN_SEC, MAX_SEC = 60, 24 * 3600  # Citi Bike's own convention: drop < 1 min trips; drop > 24 h


def list_keys() -> list[str]:
    xml = urllib.request.urlopen(BUCKET).read().decode()
    return [k for k in re.findall(r"<Key>(.*?)</Key>", xml)
            if k.endswith(".zip") and not k.startswith("JC-")]


def keys_for_year(keys: list[str], year: int) -> list[str]:
    return sorted(k for k in keys if k.startswith(f"{year}-") or re.match(rf"{year}\d\d-", k))


def setup(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
    CREATE TABLE IF NOT EXISTS done   (src VARCHAR, csv VARCHAR, rows_read BIGINT, rows_kept BIGINT);
    CREATE TABLE IF NOT EXISTS daily  (day DATE, hour TINYINT, member VARCHAR, bike VARCHAR,
                                       rides BIGINT, dur_min DOUBLE, round_trips BIGINT);
    CREATE TABLE IF NOT EXISTS dur    (year SMALLINT, member VARCHAR, bike VARCHAR, minute SMALLINT, rides BIGINT);
    CREATE TABLE IF NOT EXISTS st     (year SMALLINT, station VARCHAR, hour_grp VARCHAR, rides BIGINT, members BIGINT,
                                       ebikes BIGINT, lat_sum DOUBLE, lng_sum DOUBLE, n_ll BIGINT);
    CREATE TABLE IF NOT EXISTS en     (year SMALLINT, station VARCHAR, hour_grp VARCHAR, rides BIGINT,
                                       lat_sum DOUBLE, lng_sum DOUBLE, n_ll BIGINT);
    CREATE TABLE IF NOT EXISTS route  (year SMALLINT, s VARCHAR, e VARCHAR, rides BIGINT, dur_min DOUBLE);
    """)


def pick(cols: set[str], *names: str) -> str | None:
    return next((n for n in names if n in cols), None)


def ts(col: str) -> str:
    # Formats seen across years: ISO with/without fractions, "9/1/2014 00:00:25", "1/1/2015 0:01"
    return (f"coalesce(try_cast({col} AS TIMESTAMP), try_strptime({col}, '%m/%d/%Y %H:%M:%S'),"
            f" try_strptime({col}, '%m/%d/%Y %H:%M'))")


def process_csv(con, path: Path, src: str) -> None:
    name = path.name
    if con.execute("SELECT 1 FROM done WHERE src=? AND csv=?", [src, name]).fetchone():
        return
    reader = (f"read_csv('{path}', all_varchar=true, header=true, normalize_names=true,"
              f" ignore_errors=true, strict_mode=false)")
    cols = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {reader}").fetchall()}
    c_st = pick(cols, "started_at", "starttime", "start_time")
    c_et = pick(cols, "ended_at", "stoptime", "stop_time")
    c_slat = pick(cols, "start_lat", "start_station_latitude")
    c_slng = pick(cols, "start_lng", "start_station_longitude")
    c_elat = pick(cols, "end_lat", "end_station_latitude")
    c_elng = pick(cols, "end_lng", "end_station_longitude")
    c_mem = pick(cols, "member_casual", "usertype", "user_type")
    if not (c_st and c_et and c_mem and "start_station_name" in cols):
        print(f"   ! unrecognised columns in {name}: {sorted(cols)}")
        return
    bike = ("CASE WHEN rideable_type ILIKE 'electric%' THEN 'E-bike' ELSE 'Classic' END"
            if "rideable_type" in cols else "'Classic'")
    con.execute(f"""
    CREATE OR REPLACE TEMP TABLE r AS
    WITH raw AS (
      SELECT {ts(c_st)} AS st, {ts(c_et)} AS et,
             nullif(trim(start_station_name), '') AS ss, nullif(trim(end_station_name), '') AS es,
             try_cast({c_slat} AS DOUBLE) AS slat, try_cast({c_slng} AS DOUBLE) AS slng,
             try_cast({c_elat} AS DOUBLE) AS elat, try_cast({c_elng} AS DOUBLE) AS elng,
             CASE WHEN lower({c_mem}) IN ('member', 'subscriber') THEN 'Member'
                  WHEN lower({c_mem}) IN ('casual', 'customer') THEN 'Casual' END AS member,
             {bike} AS bike
      FROM {reader})
    SELECT *, date_diff('second', st, et) AS sec, year(st)::SMALLINT AS year,
           CASE WHEN hour(st) BETWEEN 6 AND 9 THEN 'AM peak (6-10)'
                WHEN hour(st) BETWEEN 16 AND 19 THEN 'PM peak (16-20)' ELSE 'Other' END AS hour_grp,
           slat BETWEEN {LAT[0]} AND {LAT[1]} AND slng BETWEEN {LNG[0]} AND {LNG[1]} AS s_ok,
           elat BETWEEN {LAT[0]} AND {LAT[1]} AND elng BETWEEN {LNG[0]} AND {LNG[1]} AS e_ok
    FROM raw;
    """)
    n_read = con.execute("SELECT count(*) FROM r").fetchone()[0]
    con.execute(f"DELETE FROM r WHERE st IS NULL OR sec IS NULL OR sec < {MIN_SEC} OR sec > {MAX_SEC}"
                " OR member IS NULL")
    n_kept = con.execute("SELECT count(*) FROM r").fetchone()[0]
    con.execute("""
    INSERT INTO daily SELECT st::DATE, hour(st), member, bike, count(*), sum(sec)/60.0,
                             count(*) FILTER (WHERE ss = es) FROM r GROUP BY ALL;
    INSERT INTO dur SELECT year, member, bike, least(sec // 60, 180), count(*) FROM r GROUP BY ALL;
    INSERT INTO st SELECT year, ss, hour_grp, count(*), count(*) FILTER (WHERE member='Member'),
                          count(*) FILTER (WHERE bike='E-bike'),
                          sum(slat) FILTER (WHERE s_ok), sum(slng) FILTER (WHERE s_ok), count(*) FILTER (WHERE s_ok)
                   FROM r WHERE ss IS NOT NULL GROUP BY ALL;
    INSERT INTO en SELECT year, es, hour_grp, count(*),
                          sum(elat) FILTER (WHERE e_ok), sum(elng) FILTER (WHERE e_ok), count(*) FILTER (WHERE e_ok)
                   FROM r WHERE es IS NOT NULL GROUP BY ALL;
    INSERT INTO route SELECT year, ss, es, count(*), sum(sec)/60.0 FROM r
                      WHERE ss IS NOT NULL AND es IS NOT NULL GROUP BY ALL;
    """)
    con.execute("INSERT INTO done VALUES (?, ?, ?, ?)", [src, name, n_read, n_kept])
    print(f"   {name}: {n_read:,} rows, kept {n_kept:,}")


def walk_zip(con, zpath: Path, src: str, tmp: Path) -> None:
    """Process every CSV in a zip, descending into nested zips (2019-2023 yearly files).

    Some yearly archives (2013, 2018) hold each month twice: a whole-month file
    (201804-citibike-tripdata.csv) AND the same month split into parts
    (4_April/201804-citibike-tripdata_1.csv, _2.csv), sometimes with the parts repeated
    at the top level too. Keep the whole-month file when there is one, else the parts,
    each part once (by file name).
    """
    with zipfile.ZipFile(zpath) as z:
        infos = [i for i in z.infolist()
                 if not (i.filename.startswith("__MACOSX") or "/." in i.filename or i.is_dir())]
        whole = {m.group(1) for i in infos
                 if (m := re.fullmatch(r"(\d{6})-citibike-tripdata\.csv", Path(i.filename).name))}
        for info in infos:
            fn = info.filename
            m = re.match(r"(\d{6})", Path(fn).name)
            if (fn.lower().endswith(".csv") and m and m.group(1) in whole
                    and Path(fn).name != f"{m.group(1)}-citibike-tripdata.csv"):
                continue  # a part of a month that also has a whole-month file
            if fn.lower().endswith(".csv"):
                if con.execute("SELECT 1 FROM done WHERE src=? AND csv=?", [src, Path(fn).name]).fetchone():
                    continue
                out = tmp / Path(fn).name
                with z.open(info) as fi, open(out, "wb") as fo:
                    shutil.copyfileobj(fi, fo, 1 << 22)
                process_csv(con, out, src)
                out.unlink()
            elif fn.lower().endswith(".zip"):
                inner = tmp / Path(fn).name
                with z.open(info) as fi, open(inner, "wb") as fo:
                    shutil.copyfileobj(fi, fo, 1 << 22)
                sub = tmp / inner.stem
                sub.mkdir(exist_ok=True)
                walk_zip(con, inner, src, sub)
                inner.unlink()
                shutil.rmtree(sub, ignore_errors=True)


def compact(con) -> None:
    """Collapse partial aggregates so the working database stays small."""
    for t, keys, vals in [
        ("daily", "day, hour, member, bike", "sum(rides), sum(dur_min), sum(round_trips)"),
        ("dur", "year, member, bike, minute", "sum(rides)"),
        ("st", "year, station, hour_grp", "sum(rides), sum(members), sum(ebikes), sum(lat_sum), sum(lng_sum), sum(n_ll)"),
        ("en", "year, station, hour_grp", "sum(rides), sum(lat_sum), sum(lng_sum), sum(n_ll)"),
        ("route", "year, s, e", "sum(rides), sum(dur_min)"),
    ]:
        con.execute(f"CREATE OR REPLACE TABLE {t}_c AS SELECT {keys}, {vals} FROM {t} GROUP BY ALL")
        con.execute(f"DELETE FROM {t}; INSERT INTO {t} SELECT * FROM {t}_c; DROP TABLE {t}_c;")
    con.execute("CHECKPOINT")


def export(con) -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    def w(sql: str, name: str) -> None:
        con.execute(f"COPY ({sql}) TO '{OUT / name}' (FORMAT parquet, COMPRESSION zstd)")
        print(f"   wrote {name}: {con.execute(f'SELECT count(*) FROM ({sql})').fetchone()[0]:,} rows")

    w("SELECT day, member, bike, sum(rides) rides, sum(dur_min) dur_min, sum(round_trips) round_trips "
      "FROM daily GROUP BY ALL ORDER BY ALL", "daily.parquet")
    w("SELECT year(day)::SMALLINT AS year, isodow(day)::TINYINT AS dow, hour, member, sum(rides) rides "
      "FROM daily GROUP BY ALL ORDER BY ALL", "hourly.parquet")
    w("SELECT * FROM dur ORDER BY ALL", "duration.parquet")
    # one row per station-year with starts/ends overall and by peak period
    w("""
    WITH s AS (SELECT year, station, sum(rides) starts, sum(members) members, sum(ebikes) ebikes,
                      sum(rides) FILTER (WHERE hour_grp LIKE 'AM%') starts_am,
                      sum(rides) FILTER (WHERE hour_grp LIKE 'PM%') starts_pm,
                      sum(lat_sum) la, sum(lng_sum) lo, sum(n_ll) n FROM st GROUP BY ALL),
         e AS (SELECT year, station, sum(rides) ends,
                      sum(rides) FILTER (WHERE hour_grp LIKE 'AM%') ends_am,
                      sum(rides) FILTER (WHERE hour_grp LIKE 'PM%') ends_pm,
                      sum(lat_sum) la, sum(lng_sum) lo, sum(n_ll) n FROM en GROUP BY ALL)
    SELECT year, station,
           (coalesce(s.la,0)+coalesce(e.la,0)) / nullif(coalesce(s.n,0)+coalesce(e.n,0),0) lat,
           (coalesce(s.lo,0)+coalesce(e.lo,0)) / nullif(coalesce(s.n,0)+coalesce(e.n,0),0) lng,
           coalesce(starts,0) starts, coalesce(ends,0) ends, coalesce(members,0) members,
           coalesce(ebikes,0) ebikes, coalesce(starts_am,0) starts_am, coalesce(starts_pm,0) starts_pm,
           coalesce(ends_am,0) ends_am, coalesce(ends_pm,0) ends_pm
    FROM s FULL JOIN e USING (year, station)
    WHERE coalesce(starts,0) + coalesce(ends,0) >= 50
    ORDER BY year, station
    """, "stations.parquet")
    # top 250 routes per year, plus top 250 over all years (year = 0)
    w("""
    WITH a AS (SELECT year, s, e, rides, dur_min FROM route
               UNION ALL SELECT 0, s, e, sum(rides), sum(dur_min) FROM route GROUP BY ALL),
         r AS (SELECT *, row_number() OVER (PARTITION BY year ORDER BY rides DESC) rk FROM a)
    SELECT year, s AS start_station, e AS end_station, rides, dur_min / rides AS avg_min, rk
    FROM r WHERE rk <= 250 ORDER BY year, rk
    """, "routes.parquet")
    w("SELECT src, count(*) files, sum(rows_read) rows_read, sum(rows_kept) rows_kept FROM done "
      "WHERE csv <> '__complete__' GROUP BY ALL ORDER BY src", "qa_files.parquet")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=int, nargs="*")
    ap.add_argument("--export-only", action="store_true")
    a = ap.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(DB))
    con.execute("SET preserve_insertion_order=false; SET threads=8")
    setup(con)
    if not a.export_only:
        keys = list_keys()
        years = a.years or sorted({int(k[:4]) for k in keys})
        for y in years:
            for key in keys_for_year(keys, y):
                if con.execute("SELECT 1 FROM done WHERE src=? AND csv='__complete__'", [key]).fetchone():
                    continue
                n_done = con.execute("SELECT count(*) FROM done WHERE src=?", [key]).fetchone()[0]
                zpath, tmp = RAW / key, RAW / ("tmp_" + key[:-4])
                print(f"== {key} (already processed {n_done} csv files)")
                if not zpath.exists():
                    urllib.request.urlretrieve(BUCKET + key, zpath)
                tmp.mkdir(exist_ok=True)
                walk_zip(con, zpath, key, tmp)
                shutil.rmtree(tmp, ignore_errors=True)
                zpath.unlink()
                con.execute("INSERT INTO done VALUES (?, '__complete__', 0, 0)", [key])
                compact(con)
    export(con)


if __name__ == "__main__":
    main()
