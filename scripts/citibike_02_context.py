"""Context data for the Citi Bike dashboard: geography and live station status.

1. NYC Open Data (Department of City Planning), via the Socrata API:
   - Borough Boundaries               https://data.cityofnewyork.us/d/gthc-hcne
   - 2020 Neighborhood Tabulation Areas https://data.cityofnewyork.us/d/9nt8-h7nd
   Used to tag every station with its borough and neighbourhood, and to draw a
   simplified neighbourhood map.
2. Citi Bike's public GBFS feed (https://gbfs.citibikenyc.com/gbfs/2.3/gbfs.json):
   station capacity plus a snapshot of bikes/docks available when this script runs. This
   is the same feed the NYC Comptroller sampled for its 2023 "Riding Forward" report.

Run after citibike_01_build.py:   python scripts/citibike_02_context.py
"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "processed" / "citibike"
NTA_URL = "https://data.cityofnewyork.us/resource/9nt8-h7nd.geojson?$limit=500"
GBFS = "https://gbfs.lyft.com/gbfs/2.3/bkn/en/"


def get_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "citibike-dashboard/1.0"})
    return json.load(urllib.request.urlopen(req, timeout=60))


# ---------- geometry helpers (no shapely dependency) ----------
def rdp(pts: np.ndarray, eps: float) -> np.ndarray:
    """Ramer-Douglas-Peucker line simplification."""
    if len(pts) < 4:
        return pts
    a, b = pts[0], pts[-1]
    ab = b - a
    n = np.hypot(*ab)
    v = pts - a
    d = (np.abs(ab[0] * v[:, 1] - ab[1] * v[:, 0]) / n) if n else np.hypot(v[:, 0], v[:, 1])
    i = int(np.argmax(d))
    if d[i] > eps:
        return np.vstack([rdp(pts[: i + 1], eps)[:-1], rdp(pts[i:], eps)])
    return np.vstack([a, b])


def in_ring(x: np.ndarray, y: np.ndarray, ring: np.ndarray) -> np.ndarray:
    """Vectorised even-odd point-in-polygon test for many points against one ring."""
    inside = np.zeros(len(x), bool)
    xr, yr = ring[:, 0], ring[:, 1]
    xj, yj = np.roll(xr, 1), np.roll(yr, 1)
    for x1, y1, x2, y2 in zip(xr, yr, xj, yj):
        cond = ((y1 > y) != (y2 > y)) & (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-15) + x1)
        inside ^= cond
    return inside


def polygons(geom) -> list[list[np.ndarray]]:
    cs = geom["coordinates"]
    if geom["type"] == "Polygon":
        cs = [cs]
    return [[np.asarray(r, float) for r in poly] for poly in cs]


def tag_points(df: pd.DataFrame, feats) -> pd.DataFrame:
    """Add boro / nta / nta_code columns for points in df[lat, lng]."""
    out = df.copy()
    out[["boro", "nta", "nta_code"]] = None
    x, y = out["lng"].to_numpy(), out["lat"].to_numpy()
    ok = ~(np.isnan(x) | np.isnan(y))
    for f in feats:
        p = f["properties"]
        for poly in polygons(f["geometry"]):
            outer = poly[0]
            box = ok & (x >= outer[:, 0].min()) & (x <= outer[:, 0].max()) & \
                  (y >= outer[:, 1].min()) & (y <= outer[:, 1].max()) & out["nta"].isna().to_numpy()
            if not box.any():
                continue
            idx = np.where(box)[0]
            hit = in_ring(x[idx], y[idx], outer)
            for hole in poly[1:]:
                hit &= ~in_ring(x[idx], y[idx], hole)
            sel = idx[hit]
            out.iloc[sel, out.columns.get_loc("boro")] = p["boroname"]
            out.iloc[sel, out.columns.get_loc("nta")] = p["ntaname"]
            out.iloc[sel, out.columns.get_loc("nta_code")] = p["nta2020"]
    # Citi Bike also runs in Jersey City and Hoboken; those stations fall outside NYC
    nj = ok & out["boro"].isna().to_numpy() & (x < -74.02)
    out.loc[nj, "boro"] = "New Jersey"
    out["boro"] = out["boro"].fillna("Unknown")
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    nta = get_json(NTA_URL)["features"]
    print(f"NTAs: {len(nta)}")

    # simplified neighbourhood shapes for a choropleth (outer rings only, ~0.0002 deg ≈ 20 m)
    simple = []
    for f in nta:
        p = f["properties"]
        rings = [np.round(rdp(poly[0], 2e-4), 5).tolist() for poly in polygons(f["geometry"])]
        rings = [r for r in rings if len(r) >= 4]
        simple.append({"type": "Feature", "id": p["nta2020"],
                       "properties": {"nta": p["ntaname"], "boro": p["boroname"],
                                      "ntatype": p["ntatype"]},
                       "geometry": {"type": "MultiPolygon", "coordinates": [[r] for r in rings]}})
    (OUT / "nta_simple.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": simple},
                                                       separators=(",", ":")))

    # stations seen in trip data, tagged with borough & neighbourhood
    st = pd.read_parquet(OUT / "stations.parquet")
    loc = (st.dropna(subset=["lat", "lng"]).sort_values("year")
             .groupby("station", as_index=False).agg(lat=("lat", "last"), lng=("lng", "last")))
    tagged = tag_points(loc, nta)
    tagged.to_parquet(OUT / "station_geo.parquet", index=False)
    print(tagged["boro"].value_counts().to_string())

    # live GBFS snapshot
    info = pd.DataFrame(get_json(GBFS + "station_information.json")["data"]["stations"])
    stat_json = get_json(GBFS + "station_status.json")
    stat = pd.DataFrame(stat_json["data"]["stations"])
    g = info[["station_id", "name", "lat", "lon", "capacity"]].rename(columns={"lon": "lng"}).merge(
        stat[["station_id", "num_bikes_available", "num_ebikes_available", "num_bikes_disabled",
              "num_docks_available", "num_docks_disabled", "is_installed", "is_renting", "is_returning"]],
        on="station_id", how="left")
    g = tag_points(g, nta)
    g["snapshot_utc"] = datetime.fromtimestamp(stat_json["last_updated"], timezone.utc).replace(tzinfo=None)
    g.to_parquet(OUT / "gbfs_snapshot.parquet", index=False)
    print(f"GBFS: {len(g)} stations, snapshot {g['snapshot_utc'].iloc[0]} UTC")


if __name__ == "__main__":
    main()
