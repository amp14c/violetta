# Data Projects Portfolio

A [Quarto](https://quarto.org) website of data projects. Each project has an interactive [Plotly](https://plotly.com/python/) dashboard, a slide deck, and a methodology page.

**Live site:** _add your GitHub Pages URL here after publishing_

## Projects

### PATH ridership, 2012–present
The Port Authority publishes PATH train ridership only as PDF reports. This project:

1. downloads every available monthly and hourly report (`scripts/01_download.py`)
2. extracts and validates the tables (`scripts/02_parse_monthly.py`, `scripts/03_parse_hourly.py`)
3. presents it as a dashboard (`path/dashboard.qmd`), slides (`path/slides.qmd`) and a methodology page (`path/methodology.qmd`); all charts live in `pathviz.py`

Clean datasets are in `data/processed/`. Feel free to reuse them, with credit to the
Port Authority of NY & NJ as the original source:

| File | Grain | Coverage |
|---|---|---|
| `path_monthly_by_station.csv` | station × month | Jan 2012 – latest |
| `path_monthly_system.csv` | month (system total) | Jan 2012 – latest |
| `path_hourly.csv` | station × hour × day type × entry/exit, per month and per year | Jul 2014; Nov 2016; Jan 2017 – latest |
| `crosscheck_system_totals.csv` | month | PDF totals vs NY Open Data and the National Transit Database |

Full sources, definitions, validation checks and limitations are on the
**Methodology & data** page (`path/methodology.qmd`).

### Citi Bike trips, 2013–present
Every NYC Citi Bike trip from [Citi Bike System Data](https://citibikenyc.com/system-data),
joined to NYC Open Data borough and neighbourhood boundaries and the live GBFS station feed.

1. `scripts/citibike_01_build.py` streams the ~35 GB of zipped trip files through DuckDB, one
   file at a time, into small aggregates in `data/processed/citibike/` (raw files are deleted as it goes;
   it is resumable, and `--years 2025 2026` limits it to some years)
2. `scripts/citibike_02_context.py` adds boroughs/neighbourhoods and a live station-status snapshot
3. `citibike/dashboard.qmd` (charts in `citibikeviz.py`) has a sidebar **year filter**. Each
   year-dependent chart is pre-built per year and switched in the browser
   (`styles/citibike-year-filter.html`), so it works on static GitHub Pages hosting.

To add new months: re-run both scripts, then `rm -rf _freeze/citibike && quarto render`.

## Run it locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/01_download.py
python scripts/02_parse_monthly.py
python scripts/03_parse_hourly.py
python scripts/citibike_01_build.py      # ~35 GB download, streamed; needs ~4 GB free disk
python scripts/citibike_02_context.py
QUARTO_PYTHON=.venv/bin/python quarto render   # site is written to _site/
```

> **Note:** Quarto caches executed pages in `_freeze/` and only re-runs a page when that
> page changes. If you edit `pathviz.py` (the shared chart code), delete `_freeze/` before
> `quarto render` so every page picks up the change.

## Publishing to GitHub Pages
`.github/workflows/publish.yml` publishes the site to the `gh-pages` branch on every push to
`portfolio`. CI runs Quarto only (no Python): chart output comes from `_freeze/`, so after changing
code or data, re-render locally (`rm -rf _freeze/<project> && quarto render`) and commit `_freeze/`.
The processed data in `data/processed/` is committed; the raw downloads (`data/raw/citibike/`) are git-ignored.

## Updating with new months
PANYNJ updates the current-year PDFs each month. Re-run the three scripts with
`python scripts/01_download.py --force` to fetch the latest versions, then `quarto render`.
