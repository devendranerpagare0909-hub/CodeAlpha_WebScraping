# Task 1 — Web scraping: country GDP dataset

A small, reproducible scraping project that builds a country-level economic
dataset from public web pages with Python, `requests` and BeautifulSoup.

| File | What it is |
| --- | --- |
| `scraper.py` | The scraper: list page → table rows → linked articles → CSV |
| `data/countries_gdp.csv` | The dataset: 221 countries and territories × 33 columns |
| `data/regional_groupings.csv` | Aggregates from the same page (World, G7, EU, …): 14 rows |
| `data/source/list_page_2026-12-03.html` | Snapshot of the page the table was scraped from |
| `validate.py` | Data-quality report (structure, ranges, ranks, consistency) |
| `crosscheck_sources.py` | Compares the scraped IMF and World Bank values with their official APIs |
| `app.py`, `dashboard/` | Flask web dashboard for exploring the data and running the three scripts |
| `requirements.txt` | Python dependencies |

## Source

* Page: <https://en.wikipedia.org/wiki/List_of_countries_by_GDP_(nominal)>
* The table cites the IMF *World Economic Outlook* (October 2025), the World
  Bank and the UN Statistics Division.
* Each row links to an article such as *Economy of Japan*; the scraper
  follows that link and reads selected fields from the article's infobox.
* Retrieved 2026-12-03 (table at 14:43 UTC, linked articles by 14:49 UTC).
* Text on Wikipedia is licensed CC BY-SA 4.0 — attribute the page if you
  redistribute the data.

## Run it

```bash
pip install -r requirements.txt

python scraper.py                 # first run: ~5 min (221 pages, 1 request/s)
python validate.py                # data-quality report
python crosscheck_sources.py      # compare against IMF and World Bank APIs
```

Useful options:

| Option | Effect |
| --- | --- |
| `--no-details` | Scrape only the list table (one request, a few seconds) |
| `--refresh` | Ignore the cached HTML and download again |
| `--delay 2` | Wait 2 s between requests |
| `--max-details 20` | Enrich only the first 20 rows (quick test) |
| `--user-agent "…"` | Identify yourself to the site (recommended) |

Downloaded pages are cached in `data/raw/`, so a second run takes about
40 s and sends no requests. Delete that folder to force a fresh download.

## Dashboard

```bash
python app.py                         # http://127.0.0.1:5000
python app.py --host 0.0.0.0 --port 8000   # reachable from another device
```

The dashboard reads the two CSV files and never changes them by itself; all
charts are drawn in the browser with inline SVG, so it works offline.

| Section | What you can do |
| --- | --- |
| **Overview** | Headline figures, the 15 largest economies by IMF / World Bank / UN, the share of world GDP, a GDP-per-capita vs population bubble chart and field coverage |
| **Countries** | Search, filter and sort all 221 rows; click a row for its detail panel with the three GDP sources and the infobox fields |
| **Compare** | Put up to five economies side by side, with a grouped bar chart and an indicator table |
| **Data quality** | Runs `validate.py` and then `crosscheck_sources.py` and shows their output |
| **Run scraper** | Starts `scraper.py` with a few safe options and shows its live log and progress |

Notes:

* A scrape started from the dashboard replaces `data/countries_gdp.csv`
  and `data/regional_groupings.csv`, and the pages reload the new data when
  it finishes.
* A **test run** — "Follow links" switched off, or a limit on linked
  articles — writes to `data/preview/` instead, so the full dataset is not
  replaced by a partial one.
* Only one job runs at a time. The server runs the three project scripts
  with fixed names and whitelisted options; it is meant for local use and
  should not be exposed to the public internet.
* The colour theme (dark or light) is remembered in the browser. On a phone
  the navigation becomes a tab bar at the bottom.

## How the scraper works

1. **Polite HTTP layer** (`Fetcher`). Checks `robots.txt` before every
   request, sends a descriptive User-Agent, waits `--delay` seconds between
   requests, retries on 429/5xx with back-off, and caches each page on disk.
2. **Find the table by its header**, not by position: the page has eight
   tables and their order can change. The scraper looks for a `wikitable`
   whose header row mentions "IMF" and "World Bank".
3. **Parse every cell.** Three shapes occur and all are handled:
   `32,642,373` (value; year comes from the column header),
   `37,076 (2025)` (value with its own year) and `— N/a` (missing, marked
   with the CSS class `table-na`). Footnote markers, flag icons and inline
   styles are stripped before reading text.
4. **Follow the links.** For each row the scraper fetches the linked article,
   flattens its infobox into label → value pairs and pulls out currency,
   population, GDP per capita, growth, inflation, HDI, Gini, exports and
   imports. Redirects, missing pages and infoboxes with no such field are
   handled; the parser never guesses (see *Accuracy* below).
5. **Clean and write.** Numbers are normalised (`"39, 047,321"` and decimal
   commas such as `"$33,8 billion"` are fixed), ranks are computed per
   source, and the result is written as UTF-8 CSV.

The "World" row is kept out of the country file and written to
`regional_groupings.csv` together with the page's regional groupings.

## Columns of `countries_gdp.csv`

| Column | Meaning |
| --- | --- |
| `country` | Name as shown in the table |
| `wiki_title`, `wiki_url` | Linked article (title and URL) |
| `gdp_imf_usd_million`, `gdp_worldbank_usd_million`, `gdp_un_usd_million` | Nominal GDP, USD million |
| `gdp_*_year` | Year of that value (column header year unless the cell says otherwise) |
| `rank_imf`, `rank_worldbank`, `rank_un` | Rank by each source, 1 = largest |
| `currency` | Currency, from the linked article's infobox |
| `population`, `population_year` | Population and its year |
| `gdp_per_capita_usd`, `gdp_per_capita_year` | Nominal GDP per capita from the infobox |
| `gdp_growth_pct`, `gdp_growth_year` | Real GDP growth, first figure in the infobox |
| `inflation_pct`, `inflation_year` | CPI inflation |
| `hdi`, `hdi_year` | Human Development Index |
| `gini`, `gini_year` | Gini coefficient |
| `exports_usd_million`, `exports_year` | Exports, converted to USD million |
| `imports_usd_million`, `imports_year` | Imports, converted to USD million |
| `infobox_gdp_usd_million`, `infobox_gdp_year` | Nominal GDP as stated in the infobox (audit column) |
| `source_url`, `retrieved_at` | Where and when the row was collected |

Missing values are empty cells. `regional_groupings.csv` has
`grouping`, `source_table` (which of the page's two tables the row came
from), the IMF, World Bank and UN values with their years, `source_url` and
`retrieved_at`. The regional table has no UN column, so those cells are
empty for its rows.

Example — GDP per capita from the IMF column:

```python
import pandas as pd
df = pd.read_csv("data/countries_gdp.csv")
df["gdp_per_capita_imf"] = df["gdp_imf_usd_million"] * 1e6 / df["population"]
print(df.nlargest(10, "gdp_per_capita_imf")[["country", "gdp_per_capita_imf"]])
```

## Accuracy

`validate.py` (0 failures, 1 warning) and `crosscheck_sources.py` check the
data in four ways.

* **Against the primary sources.** 195 IMF values were compared with the
  IMF DataMapper API: 192 are identical and 194 are within 0.1 %. The one
  real difference is the **Dominican Republic**: the page says 146,362 and
  the IMF says 145,362 (USD million, 2026) — a digit slip in the source
  page. 213 World Bank values were compared with the World Bank API: all are
  within 1 % and 212 within 0.1 % (the table rounds to whole millions).
  The UN column has no simple public API and was not cross-checked.
* **Internal consistency.** Values are positive whole numbers, every value
  has a year, ranks match the values, and the country rows sum to the
  published World total (ratio 1.000 for the IMF, 0.991 for the World Bank
  and 0.993 for the UN).
* **Cross-source agreement.** The three columns are different vintages, so
  gaps are expected; the median gap is 9.5 % (IMF vs World Bank) and 16.9 %
  (IMF vs UN). The largest gaps are conflict-affected or sanctioned
  economies where the sources use different years (South Sudan, Sudan,
  Cuba, Yemen).
* **Infobox against table.** Where the infobox states a nominal GDP for the
  same year as the IMF column, 101 of 121 rows agree within 5 %. The
  infoboxes are sometimes stale or internally inconsistent (for example
  Bolivia and Ethiopia), so **treat the infobox-derived columns as
  supplementary and use the three table columns for GDP**.

The warning is a genuine inconsistency in the source page: its country
table gives World Bank figures for 2025, while its regional table gives
2024, and the two "World" totals differ accordingly.

Choices made to avoid wrong values:

* A field is left empty rather than guessed — for example a population cell
  reading "38,247 Dutch side – 36,992 French side" is ambiguous, so both
  rows are left blank.
* Only US-dollar amounts are converted; `NT$`, `A$`, `N$` and similar are
  skipped.
* For GDP and GDP per capita the figure labelled "nominal" is used, never
  the PPP figure.

## Adapting this to another site

* **Pagination.** Wikipedia list pages do not paginate. On a site that
  does, wrap the fetch in a loop that follows the "next" link (or
  increments `?page=N`) until no rows are returned, and pass every page
  through the same `parse_*` function.
* **JavaScript-rendered pages.** `requests` only sees the server's HTML.
  Look for the data in a JSON endpoint the page calls, or use a browser
  automation tool such as Playwright.
* **Different table layout.** Keep locating tables by header text and
  reading the column order from the header, as `find_table` does, so a
  redesign does not silently shift the columns.

## Responsible scraping

The scraper reads `robots.txt`, identifies itself, stays at one request per
second and caches everything. Before scraping another site, check its
terms of service and `robots.txt`, and set `--user-agent` to your own
project name and contact details (Wikimedia's policy asks for this).
