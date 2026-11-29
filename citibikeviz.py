"""Citi Bike: data loaders, KPIs and every chart used by citibike/dashboard.qmd.

Year filter
-----------
GitHub Pages serves static files, so there is no Python server to re-run queries. Instead,
every year-dependent chart contains one set of traces per year (plus "All years"). Each
trace carries `meta=<year label>`, and the select box in the dashboard sidebar shows only
the matching traces (see styles/citibike-year-filter.html). Charts without `meta` traces
always show every year. KPIs use <span class="yr" data-year=...> in the same way.

Fixed colour meanings (never reused for something else on this page)
  Member = blue, Casual = orange
  Trip starts = aqua, Trip ends = violet
  E-bike = amber, Classic bike = grey
  Magnitude = one blue ramp; net flow (diverging) = red (more departures) <-> blue (more arrivals)
"""
from __future__ import annotations

import html
import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" / "processed" / "citibike"
ALL = "All years"

MEMBER, CASUAL = "#2a78d6", "#eb6834"
START, END = "#1baf7a", "#6250d6"
EBIKE, CLASSIC = "#eda100", "#8a8984"
BORO_COLORS = {"Manhattan": "#2a78d6", "Brooklyn": "#eb6834", "Queens": "#1baf7a",
               "Bronx": "#eda100", "New Jersey": "#e87ba4", "Staten Island": "#6250d6",
               "Unknown": "#cfcec9"}
BORO_ORDER = ["Manhattan", "Brooklyn", "Queens", "Bronx", "New Jersey"]
SEQ_BLUE = ["#f4f8fd", "#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"]
DIVERGING = [[0, "#a3241f"], [0.25, "#e0897f"], [0.5, "#f0efec"], [0.75, "#87b3ea"], [1, "#184f95"]]
GRAY, TEXT, TEXT2, GRID = "#8a8984", "#0b0b0b", "#52514e", "#ebeae6"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
HOURS = [pd.Timestamp(2000, 1, 1, h).strftime("%-I %p").lower() for h in range(24)]
MAP_CENTER = dict(lat=40.735, lon=-73.965)
MAP_STYLE = "carto-positron"

pio.templates["citibike"] = go.layout.Template(
    layout=dict(
        font=dict(family="Inter, system-ui, -apple-system, 'Segoe UI', sans-serif", size=13, color=TEXT2),
        colorway=[MEMBER, CASUAL, START, EBIKE, "#e87ba4", END],
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=10, r=20, t=30, b=60),
        hoverlabel=dict(bgcolor="white", bordercolor=GRID, font=dict(color=TEXT)),
        xaxis=dict(showgrid=False, linecolor="#cfcec9", ticks="outside", tickcolor="#cfcec9",
                   zeroline=False, automargin=True),
        yaxis=dict(gridcolor=GRID, zeroline=False, rangemode="tozero", automargin=True),
        legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="left", x=0, title_text="",
                    entrywidth=150, entrywidthmode="pixels"),
        bargap=0.15,
    ),
    data=dict(scatter=[go.Scatter(line=dict(width=2))]),
)
pio.templates.default = "plotly_white+citibike"
CONFIG = {"displaylogo": False, "responsive": True, "modeBarButtonsToRemove": ["lasso2d", "select2d"]}


def show(fig: go.Figure) -> None:
    fig.show(config=CONFIG)


def fmt_n(x: float) -> str:
    if x >= 1e6:
        return f"{x / 1e6:.1f}M"
    if x >= 1e3:
        return f"{x / 1e3:.0f}K"
    return f"{x:,.0f}"


# ---------------------------------------------------------------- data
@lru_cache
def daily() -> pd.DataFrame:
    d = pd.read_parquet(DATA / "daily.parquet")
    d["day"] = pd.to_datetime(d["day"])
    d["year"] = d.day.dt.year
    return d


@lru_cache
def hourly() -> pd.DataFrame:
    return pd.read_parquet(DATA / "hourly.parquet")


@lru_cache
def duration() -> pd.DataFrame:
    return pd.read_parquet(DATA / "duration.parquet")


@lru_cache
def stations() -> pd.DataFrame:
    s = pd.read_parquet(DATA / "stations.parquet")
    geo = pd.read_parquet(DATA / "station_geo.parquet")[["station", "boro", "nta", "nta_code"]]
    return s.merge(geo, on="station", how="left")


@lru_cache
def routes() -> pd.DataFrame:
    return pd.read_parquet(DATA / "routes.parquet")


@lru_cache
def gbfs() -> pd.DataFrame:
    return pd.read_parquet(DATA / "gbfs_snapshot.parquet")


@lru_cache
def qa() -> pd.DataFrame:
    return pd.read_parquet(DATA / "qa_files.parquet")


@lru_cache
def coverage() -> pd.DataFrame:
    """Months with data per year, used to flag partial years."""
    d = daily()
    c = d.groupby("year").agg(first=("day", "min"), last=("day", "max"))
    c["months"] = d.assign(m=d.day.dt.month).groupby("year").m.nunique()
    c["partial"] = c.months < 12
    return c


def years() -> list[int]:
    return sorted(coverage().index.tolist())


def latest_full_year() -> int:
    c = coverage()
    return int(c[~c.partial].index.max())


def year_options() -> list[str]:
    return [str(y) for y in reversed(years())] + [ALL]


def default_year() -> str:
    return str(latest_full_year())


def year_label(y: str) -> str:
    """'2026 (Jan–Oct)' for partial years."""
    if y == ALL:
        c = coverage()
        return f"All years ({c['first'].min():%b %Y} – {c['last'].max():%b %Y})"
    c = coverage().loc[int(y)]
    return f"{y} ({c['first']:%b}–{c['last']:%b}, partial)" if c.partial else y


def subset(df: pd.DataFrame, y: str, col: str = "year") -> pd.DataFrame:
    return df if y == ALL else df[df[col] == int(y)]


def _add(fig: go.Figure, trace, y: str, legendonly: bool = False) -> None:
    """Add a trace belonging to year-filter option y. legendonly traces start hidden
    (click the legend to show them) whenever their year is selected."""
    trace.meta = [y, "legendonly"] if legendonly else y
    trace.visible = ("legendonly" if legendonly else True) if y == default_year() else False
    fig.add_trace(trace)


def year_select_html() -> str:
    opts = "".join(
        f'<option value="{html.escape(y)}"{" selected" if y == default_year() else ""}>'
        f"{html.escape(year_label(y))}</option>" for y in year_options())
    return (f'<label for="cb-year" class="form-label fw-semibold">Year</label>'
            f'<select id="cb-year" class="form-select">{opts}</select>')


# ---------------------------------------------------------------- KPIs
def _median_from_hist(h: pd.DataFrame) -> float:
    h = h.groupby("minute").rides.sum().sort_index()
    c = h.cumsum() / h.sum()
    return float(c[c >= 0.5].index[0]) + 0.5 if len(c) else float("nan")


@lru_cache
def kpis() -> pd.DataFrame:
    d, du, st = daily(), duration(), stations()
    rows = []
    for y in year_options():
        dd, dh, ss = subset(d, y), subset(du, y), subset(st, y)
        r = dd.rides.sum()
        n_days = dd.day.nunique()
        active = (ss.groupby("station").starts.sum() >= 50).sum()
        rows.append(dict(
            year=y, rides=r, per_day=r / n_days,
            median_min=_median_from_hist(dh),
            member=dd.loc[dd.member == "Member", "rides"].sum() / r * 100,
            ebike=dd.loc[dd.bike == "E-bike", "rides"].sum() / r * 100,
            round_trip=dd.round_trips.sum() / r * 100,
            stations=int(active),
        ))
    return pd.DataFrame(rows).set_index("year")


KPI_FORMATS = {"rides": "n", "per_day": "n", "median_min": "{:.1f} min", "member": "{:.0f}%",
               "ebike": "{:.0f}%", "round_trip": "{:.1f}%", "stations": "{:,}"}


def _fmt_kpi(col: str, v: float) -> str:
    f = KPI_FORMATS[col]
    return fmt_n(v) if f == "n" else f.format(v)


def kpi(col: str) -> str:
    """Value-box text for the default year. Use inside [..]{data-kpi=col} so the year
    filter can swap it (values for every year come from kpi_json())."""
    return _fmt_kpi(col, kpis().loc[default_year(), col])


def kpi_json() -> str:
    k = kpis()
    data = {y: {c: _fmt_kpi(c, k.loc[y, c]) for c in KPI_FORMATS} for y in year_options()}
    return f"<script>window.CB_KPI = {json.dumps(data)};</script>"


def _raw(h: str) -> str:
    """Mark inline-expression output as raw HTML so Quarto/Pandoc doesn't escape it."""
    return f"`{h}`{{=html}}"


def year_text(fmt=lambda y: year_label(y)) -> str:
    """A label that follows the year filter, e.g. for card text."""
    return _raw("".join(f'<span class="yr" data-year="{html.escape(y)}"'
                        f'{"" if y == default_year() else " style=display:none"}>{html.escape(fmt(y))}</span>'
                        for y in year_options()))


# ---------------------------------------------------------------- overview (all years)
def fig_annual(height=380) -> go.Figure:
    d = daily().groupby(["year", "member"]).rides.sum().unstack()
    c = coverage()
    ticks = [f"{y}*" if c.loc[y, "partial"] else str(y) for y in d.index]
    fig = go.Figure()
    for m, col in [("Member", MEMBER), ("Casual", CASUAL)]:
        fig.add_bar(x=ticks, y=d[m], name=m, marker_color=col,
                    marker_line=dict(color="white", width=1),
                    hovertemplate=f"%{{x}} · {m}: %{{y:,.0f}} rides<extra></extra>")
    tot = d.sum(axis=1)
    fig.add_scatter(x=ticks, y=tot, mode="text", text=[fmt_n(v) for v in tot], textposition="top center",
                    textfont=dict(color=TEXT2, size=11), showlegend=False, hoverinfo="skip")
    fig.update_layout(barmode="stack", height=height, yaxis_title="Rides per year",
                      margin=dict(b=40), xaxis=dict(tickangle=-45))
    fig.add_annotation(text="* partial year", xref="paper", yref="paper", x=1, y=1.0,
                       yanchor="bottom", showarrow=False, font=dict(size=11, color=TEXT2), xanchor="right")
    return fig


def fig_monthly_heat(height=420) -> go.Figure:
    d = daily()
    m = d.assign(month=d.day.dt.month).groupby(["year", "month"]).rides.sum().unstack()
    fig = go.Figure(go.Heatmap(
        z=m.values, x=MONTHS, y=[str(y) for y in m.index], colorscale=SEQ_BLUE, xgap=2, ygap=2,
        colorbar=dict(thickness=12, outlinewidth=0),
        hovertemplate="%{x} %{y}: %{z:,.0f} rides<extra></extra>"))
    fig.update_layout(height=height, yaxis=dict(autorange="reversed", type="category", gridcolor="rgba(0,0,0,0)"),
                      margin=dict(t=30, b=30))
    return fig


# ---------------------------------------------------------------- overview (filtered)
def fig_daily(height=380) -> go.Figure:
    d = daily().groupby(["year", "day"]).rides.sum().reset_index()
    fig = go.Figure()
    for y in year_options():
        s = subset(d, y).set_index("day").rides
        roll = s.rolling(7, center=True, min_periods=4).mean() if y != ALL else s.rolling(30, center=True, min_periods=10).mean()
        _add(fig, go.Scatter(x=s.index, y=s.values.astype(int), mode="lines", name="Daily rides",
                             line=dict(color="#cde2fb", width=1),
                             hovertemplate="%{x|%a %b %d, %Y}: %{y:,.0f} rides<extra></extra>"), y)
        _add(fig, go.Scatter(x=roll.index, y=roll.values.round(0), mode="lines",
                             name="30-day average" if y == ALL else "7-day average",
                             line=dict(color=MEMBER, width=2),
                             hovertemplate="%{x|%b %d, %Y} average: %{y:,.0f}<extra></extra>"), y)
    fig.update_layout(height=height, yaxis_title="Rides per day", hovermode="closest")
    return fig


# ---------------------------------------------------------------- events (all years)
# Dates: NYC "PAUSE" order took effect Mar 22 2020; Phase 1 reopening Jun 8 2020.
# Sandy landfall Oct 29 2012 (before trip data starts, Jun 2013; it flooded the Navy Yard
# depot holding the bikes and pushed the launch from 2012 to May 27 2013).
# World Cup 2026: tournament Jun 11 - Jul 19; MetLife (NY/NJ) matches listed below.
SANDY = pd.Timestamp("2012-10-29")
LAUNCH = pd.Timestamp("2013-05-27")
PAUSE = (pd.Timestamp("2020-03-22"), pd.Timestamp("2020-06-08"))
WORLD_CUP = (pd.Timestamp("2026-06-11"), pd.Timestamp("2026-07-19"))
WC_MATCHES = ["2026-06-13", "2026-06-16", "2026-06-22", "2026-06-25", "2026-06-27",
              "2026-06-30", "2026-07-05", "2026-07-19"]
SHADE = "rgba(138,137,132,0.16)"


def _vline(fig, x, text, yshift=0, xanchor="left", y=1, yanchor="bottom"):
    fig.add_vline(x=x, line=dict(color=TEXT2, width=1.5, dash="dot"))
    fig.add_annotation(x=x, y=y, yref="paper", yanchor=yanchor, text=text, showarrow=False,
                       xanchor=xanchor, xshift=4 if xanchor == "left" else -4, yshift=yshift,
                       font=dict(size=11, color=TEXT), align=xanchor)


def fig_events(height=440) -> go.Figure:
    """Weekly average rides per day, 2013 to now, with the three events marked."""
    d = daily().groupby("day").rides.sum()
    w = d.resample("W-SUN").mean()
    fig = go.Figure(go.Scatter(x=w.index, y=w.values.round(0), mode="lines", name="Rides per day (weekly average)",
                               line=dict(color=MEMBER, width=2), showlegend=False,
                               hovertemplate="Week ending %{x|%b %d, %Y}: %{y:,.0f} rides/day<extra></extra>"))
    fig.add_vrect(x0=PAUSE[0], x1=PAUSE[1], fillcolor=SHADE, line_width=0, layer="below")
    fig.add_vrect(x0=WORLD_CUP[0], x1=WORLD_CUP[1], fillcolor=SHADE, line_width=0, layer="below")
    fig.add_vrect(x0=SANDY, x1=LAUNCH, fillcolor=SHADE, line_width=0, layer="below")
    _vline(fig, SANDY, "<b>Hurricane Sandy</b><br>Oct 29, 2012<br>launch delayed<br>to May 27, 2013",
           y=0.62, yanchor="top")
    _vline(fig, PAUSE[0], "<b>COVID-19 PAUSE</b><br>Mar 22, 2020", xanchor="right")
    _vline(fig, WORLD_CUP[0], "<b>World Cup</b><br>Jun 11 – Jul 19, 2026", xanchor="right")
    fig.update_layout(height=height, yaxis_title="Rides per day (weekly average)", margin=dict(t=70),
                      xaxis=dict(range=[SANDY - pd.Timedelta(days=60), d.index.max() + pd.Timedelta(days=30)]))
    return fig


def _compare(year: int, start: str, end: str, height: int) -> go.Figure:
    """7-day average in `year` vs the year before, aligned by weekday (364 days back)."""
    d = daily().groupby("day").rides.sum()
    roll = d.rolling(7, center=True, min_periods=4).mean()
    a, b = pd.Timestamp(start), pd.Timestamp(end)
    cur = roll[a:b]
    prev = roll[a - pd.Timedelta(days=364):b - pd.Timedelta(days=364)]
    prev.index = prev.index + pd.Timedelta(days=364)
    fig = go.Figure()
    fig.add_scatter(x=prev.index, y=prev.values.round(0), name=f"{year - 1} (same weekdays)", mode="lines",
                    line=dict(color=GRAY, width=2),
                    customdata=(prev.index - pd.Timedelta(days=364)),
                    hovertemplate=f"{year - 1}: %{{customdata|%a %b %d}} · %{{y:,.0f}} rides/day<extra></extra>")
    fig.add_scatter(x=cur.index, y=cur.values.round(0), name=str(year), mode="lines",
                    line=dict(color=MEMBER, width=2.5),
                    hovertemplate=f"{year}: %{{x|%a %b %d}} · %{{y:,.0f}} rides/day<extra></extra>")
    fig.update_layout(height=height, yaxis_title="Rides per day (7-day average)", hovermode="x unified",
                      margin=dict(t=70), legend=dict(y=1.12))
    return fig


def fig_world_cup(height=420) -> go.Figure:
    fig = _compare(2026, "2026-05-01", "2026-08-31", height)
    fig.add_vrect(x0=WORLD_CUP[0], x1=WORLD_CUP[1], fillcolor=SHADE, line_width=0, layer="below")
    for m in WC_MATCHES:
        fig.add_vline(x=pd.Timestamp(m), line=dict(color=TEXT2, width=1, dash="dot"))
    fig.add_annotation(x=WORLD_CUP[0] + (WORLD_CUP[1] - WORLD_CUP[0]) / 2, y=0.02, yref="paper",
                       text="Tournament · dotted lines = MetLife matches", showarrow=False,
                       font=dict(size=11, color=TEXT), bgcolor="rgba(255,255,255,0.8)")
    return fig


def event_table() -> str:
    """Rides in each window vs the same weekdays a year earlier."""
    d = daily().groupby("day").rides.sum()

    def chg(a, b):
        a, b = pd.Timestamp(a), pd.Timestamp(b)
        cur, prev = d[a:b].sum(), d[a - pd.Timedelta(days=364):b - pd.Timedelta(days=364)].sum()
        return cur / ((b - a).days + 1), cur / prev * 100 - 100

    rows = [("Before the World Cup (May 1 – Jun 10, 2026)", *chg("2026-05-01", "2026-06-10")),
            ("World Cup (Jun 11 – Jul 19, 2026)", *chg("2026-06-11", "2026-07-19")),
            ("After the World Cup (Jul 20 – Aug 31, 2026)", *chg("2026-07-20", "2026-08-31"))]
    out = ['<table class="table table-sm"><thead><tr><th>Period</th><th class="text-end">Rides/day</th>'
           '<th class="text-end">vs a year earlier</th></tr></thead><tbody>']
    for name, per_day, pct in rows:
        out.append(f"<tr><td>{name}</td><td class='text-end'>{per_day:,.0f}</td>"
                   f"<td class='text-end'>{pct:+.0f}%</td></tr>")
    out.append("</tbody></table>")
    return "".join(out)


def fig_month_mix(height=380) -> go.Figure:
    """Rides per month in the selected year, members vs casual riders."""
    d = daily()
    d = d.assign(month=d.day.dt.month)
    fig = go.Figure()
    for y in year_options():
        s = subset(d, y)
        # for "All years" show the average month (sum / number of years that month appears)
        g = s.groupby(["month", "member"]).rides.sum().unstack().reindex(range(1, 13))
        if y == ALL:
            g = g.div(s.groupby("month").year.nunique().reindex(range(1, 13)), axis=0)
        for m, col in [("Member", MEMBER), ("Casual", CASUAL)]:
            _add(fig, go.Bar(x=MONTHS, y=g[m], name=m, marker_color=col, marker_line=dict(color="white", width=1),
                             hovertemplate=f"%{{x}} · {m}: %{{y:,.0f}}<extra></extra>"), y)
    fig.update_layout(barmode="stack", height=height,
                      yaxis_title="Rides per month (all years: average)")
    return fig


# ---------------------------------------------------------------- time of day
def fig_week_heat(height=400) -> go.Figure:
    h = hourly()
    fig = go.Figure()
    for y in year_options():
        g = subset(h, y).groupby(["dow", "hour"]).rides.sum().unstack().reindex(index=range(1, 8), columns=range(24))
        share = g / g.values.sum() * 100
        _add(fig, go.Heatmap(z=share.values, x=HOURS, y=DAYS, colorscale=SEQ_BLUE, xgap=2, ygap=2,
                             customdata=g.values,
                             colorbar=dict(thickness=12, outlinewidth=0, ticksuffix="%"),
                             hovertemplate="%{y} %{x}: %{z:.2f}% of the week's rides<br>%{customdata:,.0f} rides<extra></extra>"), y)
    fig.update_layout(height=height, yaxis=dict(autorange="reversed", gridcolor="rgba(0,0,0,0)"),
                      xaxis=dict(tickangle=0, dtick=3), margin=dict(t=30))
    return fig


def fig_hour_profile(height=400) -> go.Figure:
    h = hourly().assign(daytype=lambda x: np.where(x.dow >= 6, "Weekend", "Weekday"))
    fig = go.Figure()
    for y in year_options():
        s = subset(h, y)
        for m, col in [("Member", MEMBER), ("Casual", CASUAL)]:
            for dt, dash in [("Weekday", "solid"), ("Weekend", "dot")]:
                g = s[(s.member == m) & (s.daytype == dt)].groupby("hour").rides.sum().reindex(range(24))
                _add(fig, go.Scatter(x=HOURS, y=g / g.sum() * 100, name=f"{m} · {dt.lower()}",
                                     mode="lines", line=dict(color=col, dash=dash),
                                     hovertemplate=f"{m}, {dt.lower()} %{{x}}: %{{y:.1f}}% of the day's rides<extra></extra>"), y)
    fig.update_layout(height=height, yaxis_title="% of that group's daily rides",
                      xaxis=dict(dtick=3), hovermode="x unified")
    return fig


# ---------------------------------------------------------------- durations
def fig_duration_hist(height=400) -> go.Figure:
    du = duration()
    fig = go.Figure()
    for y in year_options():
        s = subset(du, y)
        for m, col in [("Member", MEMBER), ("Casual", CASUAL)]:
            g = s[s.member == m].groupby("minute").rides.sum().reindex(range(181), fill_value=0)
            pct = g / g.sum() * 100
            _add(fig, go.Scatter(x=pct.index[:61], y=pct.values[:61], name=m, mode="lines",
                                 line=dict(color=col, shape="hvh"),
                                 hovertemplate=f"{m}: %{{y:.1f}}% of rides last %{{x}} min<extra></extra>"), y)
    fig.update_layout(height=height, xaxis_title="Ride length (minutes, first hour shown)",
                      yaxis_title="% of rides", hovermode="x unified")
    return fig


def fig_duration_trend(height=400) -> go.Figure:
    du = duration()
    c = coverage()
    fig = go.Figure()
    for name, filt, col, dash in [
        ("Member", du.member == "Member", MEMBER, "solid"),
        ("Casual", du.member == "Casual", CASUAL, "solid"),
        ("E-bike (all riders)", du.bike == "E-bike", EBIKE, "dot"),
        ("Classic bike (all riders)", du.bike == "Classic", CLASSIC, "dot")]:
        s = du[filt]
        med = s.groupby("year").apply(_median_from_hist)
        if name.startswith("E-bike"):
            med = med[s.groupby("year").rides.sum() > 100_000]
        fig.add_scatter(x=med.index, y=med.values, name=name, mode="lines+markers",
                        line=dict(color=col, dash=dash), marker=dict(size=8),
                        hovertemplate=f"{name} %{{x}}: median %{{y:.1f}} min<extra></extra>")
    fig.update_layout(height=height, yaxis_title="Median ride length (minutes)",
                      xaxis=dict(dtick=1, tickformat="d"), hovermode="x unified")
    return fig


def fig_bike_mix(height=380) -> go.Figure:
    d = daily()
    g = d.groupby(["year", "bike"]).rides.sum().unstack().reindex(columns=["Classic", "E-bike"]).fillna(0)
    share = g.div(g.sum(axis=1), axis=0) * 100
    fig = go.Figure()
    for b, col in [("Classic", CLASSIC), ("E-bike", EBIKE)]:
        fig.add_bar(x=share.index, y=share[b], name=b, marker_color=col, customdata=g[b],
                    marker_line=dict(color="white", width=1),
                    hovertemplate=f"%{{x}} · {b}: %{{y:.1f}}% (%{{customdata:,.0f}} rides)<extra></extra>")
    fig.update_layout(barmode="stack", height=height, yaxis=dict(title="% of rides", range=[0, 100]),
                      xaxis=dict(dtick=1, tickformat="d"))
    return fig


# ---------------------------------------------------------------- stations
def _stations_for(y: str) -> pd.DataFrame:
    s = stations()
    if y != ALL:
        return s[s.year == int(y)].copy()
    num = ["starts", "ends", "members", "ebikes", "starts_am", "starts_pm", "ends_am", "ends_pm"]
    last = s.sort_values("year").groupby("station")[["lat", "lng", "boro", "nta", "nta_code"]].last()
    return s.groupby("station")[num].sum().join(last).reset_index()


def fig_station_map(height=620, min_rides=1000) -> go.Figure:
    """Where rides start and end: two marker layers, size ~ sqrt(rides)."""
    fig = go.Figure()
    for y in year_options():
        s = _stations_for(y).dropna(subset=["lat", "lng"])
        s = s[(s.starts + s.ends) >= min_rides]
        ref = max(s.starts.max(), s.ends.max())
        for col, name, color in [("starts", "Trip starts", START), ("ends", "Trip ends", END)]:
            _add(fig, go.Scattermap(
                lat=s.lat.round(4), lon=s.lng.round(4), mode="markers", name=name,
                marker=dict(size=(np.sqrt(s[col] / ref) * 22 + 3).round(1), color=color, opacity=0.55),
                text=s.station, customdata=s[col].astype(int),
                hovertemplate=f"<b>%{{text}}</b><br>{name}: %{{customdata:,.0f}}<extra></extra>"), y,
                legendonly=(col == "ends"))
    fig.update_layout(height=height, margin=dict(l=0, r=0, t=0, b=0),
                      map=dict(style=MAP_STYLE, center=MAP_CENTER, zoom=11.2),
                      legend=dict(orientation="h", x=0.01, y=0.99, yanchor="top", bgcolor="rgba(255,255,255,0.85)", entrywidth=110))
    return fig


def fig_netflow_map(height=620, period="am", min_rides=500) -> go.Figure:
    """Arrivals minus departures in a peak period: where bikes pile up vs drain away."""
    fig = go.Figure()
    for y in year_options():
        s = _stations_for(y).dropna(subset=["lat", "lng"])
        s = s[(s[f"starts_{period}"] + s[f"ends_{period}"]) >= min_rides].copy()
        s["net"] = s[f"ends_{period}"] - s[f"starts_{period}"]
        lim = float(np.nanpercentile(np.abs(s.net), 97)) or 1
        _add(fig, go.Scattermap(
            lat=s.lat.round(4), lon=s.lng.round(4), mode="markers", name="Net flow",
            marker=dict(size=np.clip(np.sqrt(np.abs(s.net) / lim) * 16 + 4, 4, 22).round(1), color=s.net.astype(int),
                        colorscale=DIVERGING, cmin=-lim, cmax=lim,
                        colorbar=dict(title=dict(text="Net bikes", side="top"), thickness=12, outlinewidth=0)),
            text=s.station, customdata=np.c_[s[f"ends_{period}"], s[f"starts_{period}"], s.net].astype(int),
            hovertemplate="<b>%{text}</b><br>Arrivals: %{customdata[0]:,.0f}<br>Departures: %{customdata[1]:,.0f}"
                          "<br>Net: %{customdata[2]:+,.0f}<extra></extra>"), y)
    fig.update_layout(height=height, margin=dict(l=0, r=0, t=0, b=0), showlegend=False,
                      map=dict(style=MAP_STYLE, center=MAP_CENTER, zoom=11.2))
    return fig


def fig_top_stations(kind="starts", n=15, height=520) -> go.Figure:
    color = START if kind == "starts" else END
    fig = go.Figure()
    for y in year_options():
        s = _stations_for(y).nlargest(n, kind).iloc[::-1]
        _add(fig, go.Bar(x=s[kind], y=s.station, orientation="h", marker_color=color, name=kind,
                         customdata=s.boro,
                         text=[fmt_n(v) for v in s[kind]], textposition="outside", cliponaxis=False,
                         textfont=dict(color=TEXT2, size=11),
                         hovertemplate="<b>%{y}</b> (%{customdata})<br>%{x:,.0f} rides<extra></extra>"), y)
    fig.update_layout(height=height, showlegend=False, margin=dict(t=10, r=50),
                      xaxis=dict(showticklabels=False, showgrid=False, linecolor="rgba(0,0,0,0)", ticks=""),
                      yaxis=dict(gridcolor="rgba(0,0,0,0)", tickfont=dict(size=11)))
    return fig


def fig_routes_map(height=620, n=60) -> go.Figure:
    """Top origin -> destination pairs drawn as lines; width tiers by ride count."""
    st, r = stations(), routes()
    loc = st.dropna(subset=["lat", "lng"]).sort_values("year").groupby("station")[["lat", "lng"]].last()
    fig = go.Figure()
    for y in year_options():
        rr = r[r.year == (0 if y == ALL else int(y))]
        rr = rr[rr.start_station != rr.end_station].head(n)
        rr = rr.join(loc, on="start_station").join(loc, on="end_station", rsuffix="_e").dropna()
        q = rr.rides.rank(pct=True)
        tiers = [(q > 0.8, 6, "Top 20%"), ((q > 0.4) & (q <= 0.8), 3.5, "Middle 40%"),
                 (q <= 0.4, 1.8, "Bottom 40%")]
        for mask, w, label in tiers:
            t = rr[mask]
            lat, lon = [], []
            for a in t.itertuples():
                lat += [a.lat, a.lat_e, None]; lon += [a.lng, a.lng_e, None]
            _add(fig, go.Scattermap(lat=lat, lon=lon, mode="lines", name=label,
                                    line=dict(width=w, color=MEMBER), opacity=0.7, hoverinfo="skip"), y)
        # endpoints with hover details (route listing)
        _add(fig, go.Scattermap(
            lat=(rr.lat + rr.lat_e) / 2, lon=(rr.lng + rr.lng_e) / 2, mode="markers", name="Route (hover)",
            marker=dict(size=9, color=MEMBER, opacity=0.01), showlegend=False,
            customdata=np.c_[rr.start_station, rr.end_station, rr.rides, rr.avg_min.round(1)],
            hovertemplate="<b>%{customdata[0]}</b> → <b>%{customdata[1]}</b><br>%{customdata[2]:,} rides · "
                          "avg %{customdata[3]} min<extra></extra>"), y)
        _add(fig, go.Scattermap(
            lat=pd.concat([rr.lat, rr.lat_e]), lon=pd.concat([rr.lng, rr.lng_e]), mode="markers",
            name="Station", showlegend=False, marker=dict(size=6, color=TEXT2),
            text=pd.concat([rr.start_station, rr.end_station]), hovertemplate="%{text}<extra></extra>"), y)
    fig.update_layout(height=height, margin=dict(l=0, r=0, t=0, b=0),
                      map=dict(style=MAP_STYLE, center=MAP_CENTER, zoom=11.6),
                      legend=dict(orientation="h", x=0.01, y=0.99, yanchor="top", bgcolor="rgba(255,255,255,0.85)",
                                  title_text="Line width = rides:", entrywidth=100))
    return fig


def routes_table(n=15) -> str:
    """HTML table of the top routes, one per year (shown by the year filter)."""
    r = routes()
    out = []
    for y in year_options():
        rr = r[r.year == (0 if y == ALL else int(y))].head(n)
        rows = "".join(
            f"<tr><td>{i}</td><td>{html.escape(a.start_station)}"
            f"{' <span class=text-muted>(round trip)</span>' if a.start_station == a.end_station else ' → ' + html.escape(a.end_station)}"
            f"</td><td class='text-end'>{int(a.rides):,}</td><td class='text-end'>{a.avg_min:.1f}</td></tr>"
            for i, a in enumerate(rr.itertuples(), 1))
        hidden = "" if y == default_year() else ' style="display:none"'
        out.append(f'<div class="yr" data-year="{html.escape(y)}"{hidden}><table class="table table-sm">'
                   f"<thead><tr><th>#</th><th>Route</th><th class='text-end'>Rides</th>"
                   f"<th class='text-end'>Avg min</th></tr></thead><tbody>{rows}</tbody></table></div>")
    return "".join(out)


# ---------------------------------------------------------------- neighbourhoods & boroughs
def fig_nta_map(height=620) -> go.Figure:
    """Choropleth: trip starts per neighbourhood. The GeoJSON is loaded once by URL."""
    fig = go.Figure()
    names = json.loads((DATA / "nta_simple.geojson").read_text())
    meta = pd.DataFrame([{"nta_code": f["id"], **f["properties"]} for f in names["features"]])
    for y in year_options():
        g = _stations_for(y).groupby("nta_code").agg(starts=("starts", "sum"), n=("station", "nunique"))
        m = meta.merge(g, on="nta_code", how="inner")
        m = m[m.starts > 0]
        _add(fig, go.Choroplethmap(
            geojson="nta_simple.geojson", locations=m.nta_code, z=np.log10(m.starts), featureidkey="id",
            colorscale=SEQ_BLUE[1:], marker=dict(line=dict(width=0.6, color="white"), opacity=0.85),
            customdata=np.c_[m.nta, m.boro, m.starts, m.n],
            colorbar=dict(thickness=12, outlinewidth=0,
                          tickvals=[2, 3, 4, 5, 6, 7], ticktext=["100", "1K", "10K", "100K", "1M", "10M"]),
            hovertemplate="<b>%{customdata[0]}</b> (%{customdata[1]})<br>%{customdata[2]:,} trip starts"
                          "<br>%{customdata[3]} stations<extra></extra>"), y)
    fig.update_layout(height=height, margin=dict(l=0, r=0, t=0, b=0),
                      map=dict(style=MAP_STYLE, center=dict(lat=40.74, lon=-73.94), zoom=10.4))
    return fig


def fig_boro_share(height=400) -> go.Figure:
    s = stations()
    s = s[s.boro.isin(BORO_ORDER)]
    g = s.groupby(["year", "boro"]).starts.sum().unstack().reindex(columns=BORO_ORDER).fillna(0)
    share = g.div(g.sum(axis=1), axis=0) * 100
    fig = go.Figure()
    for b in BORO_ORDER:
        fig.add_bar(x=share.index, y=share[b], name=b, marker_color=BORO_COLORS[b], customdata=g[b],
                    marker_line=dict(color="white", width=1),
                    hovertemplate=f"%{{x}} · {b}: %{{y:.1f}}% of trip starts (%{{customdata:,.0f}})<extra></extra>")
    fig.update_layout(barmode="stack", height=height, yaxis=dict(title="% of trip starts", range=[0, 100]),
                      xaxis=dict(dtick=1, tickformat="d"))
    return fig


def fig_boro_stations(height=400) -> go.Figure:
    s = stations()
    s = s[s.boro.isin(BORO_ORDER) & (s.starts >= 50)]
    g = s.groupby(["year", "boro"]).station.nunique().unstack().reindex(columns=BORO_ORDER).fillna(0)
    fig = go.Figure()
    for b in BORO_ORDER:
        fig.add_scatter(x=g.index, y=g[b], name=b, mode="lines+markers", marker=dict(size=8),
                        line=dict(color=BORO_COLORS[b]),
                        hovertemplate=f"{b} %{{x}}: %{{y:,.0f}} active stations<extra></extra>")
    fig.update_layout(height=height, yaxis_title="Active stations (≥ 50 trip starts)",
                      xaxis=dict(dtick=1, tickformat="d"), hovermode="x unified")
    return fig


def fig_rides_per_station(height=400) -> go.Figure:
    """Average trip starts per active station by borough, selected year."""
    fig = go.Figure()
    for y in year_options():
        s = _stations_for(y)
        s = s[s.boro.isin(BORO_ORDER) & (s.starts >= 50)]
        g = s.groupby("boro").agg(starts=("starts", "sum"), n=("station", "nunique")).reindex(BORO_ORDER).dropna()
        days = kpis().loc[y, "rides"] / kpis().loc[y, "per_day"]
        v = g.starts / g.n / days
        _add(fig, go.Bar(x=v.index, y=v.values, marker_color=[BORO_COLORS[b] for b in v.index],
                         customdata=g.n, text=[f"{x:.0f}" for x in v.values], textposition="outside",
                         cliponaxis=False, textfont=dict(color=TEXT2),
                         hovertemplate="%{x}: %{y:.1f} trip starts per station per day<br>%{customdata} stations<extra></extra>"), y)
    fig.update_layout(height=height, showlegend=False, yaxis_title="Trip starts per station per day")
    return fig


# ---------------------------------------------------------------- live GBFS snapshot
def gbfs_status() -> pd.DataFrame:
    g = gbfs().copy()
    usable = (g.is_installed == 1) & (g.is_renting == 1)
    g["status"] = np.select(
        [~usable, g.num_bikes_available == 0, g.num_docks_available == 0],
        ["Out of service", "Empty (no bikes)", "Full (no docks)"], "Bikes and docks available")
    return g


STATUS_COLORS = {"Bikes and docks available": "#cfcec9", "Empty (no bikes)": "#c0312f",
                 "Full (no docks)": "#6250d6", "Out of service": "#0b0b0b"}


def fig_gbfs_map(height=620) -> go.Figure:
    g = gbfs_status()
    fig = go.Figure()
    for status, col in STATUS_COLORS.items():
        t = g[g.status == status]
        fig.add_trace(go.Scattermap(
            lat=t.lat, lon=t.lng, mode="markers", name=f"{status} ({len(t):,})",
            marker=dict(size=6 if status.startswith("Bikes") else 9, color=col,
                        opacity=0.6 if status.startswith("Bikes") else 0.9),
            text=t.name, customdata=np.c_[t.num_bikes_available, t.num_ebikes_available,
                                          t.num_docks_available, t.capacity, t.boro],
            hovertemplate="<b>%{text}</b> (%{customdata[4]})<br>Bikes: %{customdata[0]} "
                          "(e-bikes %{customdata[1]})<br>Free docks: %{customdata[2]} of %{customdata[3]}<extra></extra>"))
    fig.update_layout(height=height, margin=dict(l=0, r=0, t=0, b=0),
                      map=dict(style=MAP_STYLE, center=dict(lat=40.74, lon=-73.95), zoom=10.6),
                      legend=dict(orientation="h", x=0.01, y=0.99, yanchor="top", bgcolor="rgba(255,255,255,0.88)", entrywidth=230))
    return fig


def fig_gbfs_boro(height=400) -> go.Figure:
    g = gbfs_status()
    g = g[g.boro.isin(BORO_ORDER)]
    t = pd.crosstab(g.boro, g.status, normalize="index").reindex(BORO_ORDER) * 100
    n = g.boro.value_counts()
    fig = go.Figure()
    for status in ["Empty (no bikes)", "Full (no docks)", "Out of service"]:
        if status in t:
            fig.add_bar(y=t.index, x=t[status], name=status, orientation="h",
                        marker_color=STATUS_COLORS[status], marker_line=dict(color="white", width=1),
                        customdata=n.reindex(t.index),
                        hovertemplate=f"%{{y}}: %{{x:.1f}}% of %{{customdata}} stations {status.lower()}<extra></extra>")
    fig.update_layout(barmode="stack", height=height, xaxis_title="% of stations at snapshot time",
                      yaxis=dict(autorange="reversed", gridcolor="rgba(0,0,0,0)"))
    return fig


def gbfs_summary() -> dict:
    g = gbfs_status()
    t = g.snapshot_utc.iloc[0]
    local = pd.Timestamp(t).tz_localize("UTC").tz_convert("America/New_York")
    return dict(
        when=f"{local:%a %b %-d, %Y, %-I:%M %p} ET",
        stations=len(g), docks=int(g.capacity.sum()),
        bikes=int(g.num_bikes_available.sum()), ebikes=int(g.num_ebikes_available.sum()),
        disabled=int(g.num_bikes_disabled.sum()),
        empty_full=(g.status.isin(["Empty (no bikes)", "Full (no docks)"])).mean() * 100,
    )


# ---------------------------------------------------------------- data tables
def annual_table() -> pd.DataFrame:
    k = kpis().drop(index=ALL)
    c = coverage()
    t = pd.DataFrame({
        "Months": c.months.reindex(k.index.astype(int)).values,
        "Rides": k.rides.map("{:,.0f}".format).values,
        "Rides/day": k.per_day.map("{:,.0f}".format).values,
        "Median min": k.median_min.map("{:.1f}".format).values,
        "Member %": k.member.map("{:.0f}%".format).values,
        "E-bike %": k.ebike.map("{:.0f}%".format).values,
        "Active stations": k.stations.map("{:,}".format).values,
    }, index=k.index.rename("Year"))
    return t.iloc[::-1]
