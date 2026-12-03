#!/usr/bin/env python3
"""Scrape a country-level GDP dataset from Wikipedia.

Pipeline
--------
1. GET the list page "List of countries by GDP (nominal)".
2. Locate the data table by its *header text* (not by position), then read
   the source year of each column from the header.
3. Parse every row: country name, GDP from the IMF / World Bank / UN, and
   the year of each cell (some cells carry a year of their own).
4. Follow each row's link to the linked article and read selected fields
   from its infobox (currency, population, GDP per capita, ...).
5. Clean, rank and write two CSV files:

     data/countries_gdp.csv       one row per country / territory
     data/regional_groupings.csv  aggregates (World, G7, EU, ...)

The HTTP layer is deliberately polite: it checks robots.txt, sends a
descriptive User-Agent, waits between requests, retries on errors and
keeps an on-disk cache so a re-run does not hit the site again.

Usage
-----
    python scraper.py                 # full run (re-uses the on-disk cache)
    python scraper.py --refresh       # ignore the cache and re-download
    python scraper.py --no-details    # list table only (fast, 1 request)
    python scraper.py --delay 2       # wait 2 s between requests
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import logging
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup
from bs4.element import Tag

LOG = logging.getLogger("scraper")

WIKI = "https://en.wikipedia.org"
LIST_URL = f"{WIKI}/wiki/List_of_countries_by_GDP_(nominal)"

# Wikimedia asks bots to identify themselves. Replace this with your own
# project name and contact details before running against their servers.
DEFAULT_USER_AGENT = (
    "GDPWikiScraper/1.0 (educational web-scraping exercise; python-requests)"
)

SOURCES = ("imf", "worldbank", "un")
SOURCE_PATTERNS = (
    ("imf", re.compile(r"^imf\b", re.I)),
    ("worldbank", re.compile(r"^world\s*bank\b", re.I)),
    ("un", re.compile(r"^united\s*nations\b", re.I)),
)

CSV_FIELDS = [
    "country",
    "wiki_title",
    "wiki_url",
    "gdp_imf_usd_million",
    "gdp_imf_year",
    "gdp_worldbank_usd_million",
    "gdp_worldbank_year",
    "gdp_un_usd_million",
    "gdp_un_year",
    "rank_imf",
    "rank_worldbank",
    "rank_un",
    "currency",
    "population",
    "population_year",
    "gdp_per_capita_usd",
    "gdp_per_capita_year",
    "gdp_growth_pct",
    "gdp_growth_year",
    "inflation_pct",
    "inflation_year",
    "hdi",
    "hdi_year",
    "gini",
    "gini_year",
    "exports_usd_million",
    "exports_year",
    "imports_usd_million",
    "imports_year",
    "infobox_gdp_usd_million",
    "infobox_gdp_year",
    "source_url",
    "retrieved_at",
]

GROUPING_FIELDS = [
    "grouping",
    "source_table",
    "gdp_imf_usd_million",
    "gdp_imf_year",
    "gdp_worldbank_usd_million",
    "gdp_worldbank_year",
    "gdp_un_usd_million",
    "gdp_un_year",
    "source_url",
    "retrieved_at",
]


# --------------------------------------------------------------------------
# HTTP layer
# --------------------------------------------------------------------------
@dataclass
class Page:
    url: str
    html: str
    fetched_at: datetime
    cached: bool


class Fetcher:
    """Polite, cached HTTP client: robots.txt, rate limit, retries, cache."""

    def __init__(
        self,
        cache_dir: Path,
        user_agent: str = DEFAULT_USER_AGENT,
        delay: float = 1.0,
        timeout: float = 30.0,
        max_retries: int = 3,
        refresh: bool = False,
        ignore_robots: bool = False,
    ) -> None:
        self.cache_dir = cache_dir
        self.user_agent = user_agent
        self.delay = delay
        self.timeout = timeout
        self.max_retries = max_retries
        self.refresh = refresh
        self.ignore_robots = ignore_robots
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": user_agent,
                "Accept": "text/html",
                "Accept-Language": "en",
            }
        )
        self._robots: dict[str, RobotFileParser] = {}
        self._last_request_at = 0.0
        self.downloaded = 0
        self.cache_hits = 0

    # -- cache -------------------------------------------------------------
    def _cache_path(self, url: str) -> Path:
        """Readable file name plus a short hash of the full URL."""
        path = urlparse(url).path.lstrip("/")
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", path)[:80] or "index"
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
        return self.cache_dir / f"{slug}__{digest}.html"

    # -- robots.txt --------------------------------------------------------
    def _robots_for(self, url: str) -> RobotFileParser:
        origin = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
        if origin not in self._robots:
            robots_url = f"{origin}/robots.txt"
            LOG.info("Fetching %s", robots_url)
            response = self._request(robots_url)
            parser = RobotFileParser()
            parser.parse(response.text.splitlines())
            self._robots[origin] = parser
        return self._robots[origin]

    # -- network -----------------------------------------------------------
    def _throttle(self) -> None:
        wait = self.delay - (time.monotonic() - self._last_request_at)
        if wait > 0:
            time.sleep(wait)

    def _request(self, url: str) -> requests.Response:
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                response = self.session.get(url, timeout=self.timeout)
                self._last_request_at = time.monotonic()
            except requests.RequestException as exc:
                last_error = exc
                LOG.warning(
                    "Request error (attempt %d/%d) for %s: %s",
                    attempt + 1,
                    self.max_retries + 1,
                    url,
                    exc,
                )
                time.sleep(2**attempt)
                continue
            if response.status_code == 200:
                return response
            if response.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                retry_after = response.headers.get("Retry-After", "")
                pause = float(retry_after) if retry_after.isdigit() else float(2**attempt)
                LOG.warning("HTTP %d for %s; retrying in %.0fs", response.status_code, url, pause)
                time.sleep(min(pause, 60.0))
                continue
            response.raise_for_status()
        raise RuntimeError(f"Gave up on {url}: {last_error}")

    # -- public API --------------------------------------------------------
    def get(self, url: str) -> Page | None:
        """Return the page, or None if it does not exist (HTTP 404)."""
        path = self._cache_path(url)
        if path.exists() and not self.refresh:
            self.cache_hits += 1
            LOG.debug("cache hit %s", url)
            return Page(
                url=url,
                html=path.read_text(encoding="utf-8"),
                fetched_at=datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc),
                cached=True,
            )
        if not self.ignore_robots and not self._robots_for(url).can_fetch(self.user_agent, url):
            raise PermissionError(f"robots.txt does not allow fetching {url}")
        LOG.info("GET %s", url)
        try:
            response = self._request(url)
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status == 404:
                LOG.warning("404 Not Found: %s", url)
                return None
            raise
        path.write_text(response.text, encoding="utf-8")
        self.downloaded += 1
        return Page(url=url, html=response.text, fetched_at=datetime.now(timezone.utc), cached=False)


# --------------------------------------------------------------------------
# HTML helpers
# --------------------------------------------------------------------------
# Elements whose text is not part of the data: footnote markers, inline CSS
# injected by templates, and MediaWiki's edit links.
NOISE_SELECTORS = ("sup", "style", "script", "link", ".mw-editsection", ".reference", ".sortkey")
# Leftover reference markers such as "[1]", "[n 3]", "[note 1]", "[r 2]".
REF_RE = re.compile(r"\[\s*[^\]]{0,30}\]")
WHITESPACE_RE = re.compile(r"\s+")
# A four-digit year, optionally followed by a forecast marker such as "2025f".
YEAR_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
NUMBER_RE = re.compile(r"\d[\d,]*")
NAMESPACE_RE = re.compile(
    r"^(File|Image|Template|Help|Wikipedia|Special|Category|Portal|Module|Draft|Talk|User):",
    re.I,
)


def make_soup(html: str) -> BeautifulSoup:
    """Parse HTML with lxml when available, otherwise the stdlib parser."""
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:  # pragma: no cover - only when lxml is missing
        return BeautifulSoup(html, "html.parser")


def visible_text(node: Tag) -> str:
    """Text of a node with footnotes/styles removed and whitespace collapsed.

    The node is modified in place, which is fine because every page is
    parsed exactly once.
    """
    for selector in NOISE_SELECTORS:
        for element in node.select(selector):
            element.decompose()
    text = node.get_text(" ", strip=True)
    text = text.replace("\u00a0", " ").replace("\u202f", " ")
    text = REF_RE.sub(" ", text)
    return WHITESPACE_RE.sub(" ", text).strip()


def top_level_rows(table: Tag) -> Iterator[Tag]:
    """Rows that belong to this table, skipping rows of nested tables."""
    for row in table.find_all("tr"):
        if row.find_parent("table") is table:
            yield row


def direct_cells(row: Tag) -> list[Tag]:
    return row.find_all(["th", "td"], recursive=False)


def normalize_label(text: str) -> str:
    """'Inflation ( CPI )' -> 'inflationcpi' so label variants collapse."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def find_table(soup: BeautifulSoup, required: list[str]) -> Tag:
    """Find a wikitable whose header row mentions all `required` phrases.

    Matching on header text keeps the scraper working if the page gains or
    loses tables, which a fixed index such as `tables[2]` would not.
    """
    content = soup.select_one("#mw-content-text") or soup
    seen: list[str] = []
    for table in content.find_all("table"):
        classes = table.get("class") or []
        if "wikitable" not in classes:
            continue
        first_row = next(top_level_rows(table), None)
        if first_row is None:
            continue
        header = " | ".join(visible_text(cell) for cell in direct_cells(first_row)).lower()
        seen.append(header[:120])
        if all(phrase in header for phrase in required):
            return table
    raise LookupError(
        f"No wikitable with header containing {required}. Headers seen: {seen}"
    )


def wiki_link(cell: Tag) -> tuple[str, str] | None:
    """Return (article title, absolute URL) of the first article link."""
    for anchor in cell.find_all("a", href=True):
        url = urljoin(WIKI, anchor["href"])
        if "/wiki/" not in urlparse(url).path:
            continue
        title = unquote(urlparse(url).path.split("/wiki/", 1)[1])
        if NAMESPACE_RE.match(title) or not anchor.get_text(strip=True):
            continue  # skip File:/Template: links and image-only links
        return title, url
    return None


# --------------------------------------------------------------------------
# Value parsers
# --------------------------------------------------------------------------
# Some infoboxes write "39, 047,321" (a space after the thousands separator)
# or use a decimal comma ("$33,8 billion", "34,4 high"). Normalise both
# before any number is parsed.
COMMA_SPACE_RE = re.compile(r"(?<=\d),\s+(?=\d)")
COMMA_DECIMAL_RE = re.compile(r"(?<=\d),(?=\d{1,2}(?!\d))")


def normalize_numbers(text: str) -> str:
    return COMMA_DECIMAL_RE.sub(".", COMMA_SPACE_RE.sub(",", text))


def first_year(text: str) -> int | None:
    match = YEAR_RE.search(text)
    return int(match.group(0)) if match else None


def parse_gdp_cell(cell: Tag, default_year: int | None) -> tuple[int | None, int | None]:
    """Parse one GDP cell -> (value in USD million, year).

    Handles the three shapes that occur in the table:
      "32,642,373"      value, year comes from the column header
      "37,076 (2025)"   value with its own year
      "— N/a"           missing (marked with class "table-na")
    """
    if "table-na" in (cell.get("class") or []):
        return None, None
    text = normalize_numbers(visible_text(cell))
    if not text or text in {"-", "\u2013", "\u2014"} or text.lower().startswith("n/a"):
        return None, None
    match = NUMBER_RE.search(text)
    if not match:
        return None, None
    value = int(match.group(0).replace(",", ""))
    # Look for a year *after* the number so the value itself is not matched.
    year = first_year(text[match.end() :]) or default_year
    return value, year


# A dollar amount. The look-behind rejects other currencies that use "$"
# (NT$, A$, N$, C$, HK$); an explicit "US$" prefix is accepted.
MONEY_RE = re.compile(
    r"(?<![A-Za-z])(?:US)?\$\s*(\d[\d,]*(?:\.\d+)?)\s*(trillion|billion|million|thousand)?",
    re.I,
)
UNIT_TO_MILLION = {"trillion": 1_000_000.0, "billion": 1_000.0, "million": 1.0, "thousand": 0.001}
PERCENT_RE = re.compile(r"([\u2212\u2013-]?\d+(?:\.\d+)?)\s*%")
POPULATION_RE = re.compile(r"\b(\d{1,3}(?:,\d{3})+)\b")
POPULATION_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(million|billion)", re.I)
HDI_RE = re.compile(r"\b0\.\d{3}\b")
GINI_RE = re.compile(r"\b(\d{1,2}(?:\.\d+)?)\b")


def money_matches(text: str) -> Iterator[tuple[float, str]]:
    """Yield (amount in USD million, label context) for each '$ amount'.

    The context is the text right before and right after the amount, cut at
    the surrounding parentheses, e.g. for
        "$34.73 billion ( nominal ; 2025 ) $105.43 billion ( PPP ; 2025 )"
    the first amount gets the context "nominal ; 2025" and the second one
    "nominal ; 2025 ( PPP ; 2025".
    """
    matches = list(MONEY_RE.finditer(normalize_numbers(text)))
    for index, match in enumerate(matches):
        before = text[matches[index - 1].end() if index else 0 : match.start()]
        after = text[match.end() : matches[index + 1].start() if index + 1 < len(matches) else len(text)]
        if "(" in before:
            before = before[before.rfind("(") + 1 :]
        if ")" in after:
            after = after[: after.find(")")]
        unit = (match.group(2) or "million").lower()
        # round() removes binary-float noise such as 4.06 * 1e6 = 4059999.9999999995
        amount = round(float(match.group(1).replace(",", "")) * UNIT_TO_MILLION[unit], 3)
        yield amount, f"{before} {after}".lower()


def parse_nominal_usd(text: str) -> tuple[float | None, int | None]:
    """Nominal amount, never the PPP figure.

    Preferred: an amount labelled "nominal". Fallback: the first amount that
    is not labelled PPP, because these infoboxes list nominal first
    ("$7,660 (Q3 2026 est) $16,840 (PPP, Q3 2026 est)").
    """
    amounts = list(money_matches(text))
    for amount, context in amounts:
        if "nominal" in context and "ppp" not in context:
            return amount, first_year(context)
    for amount, context in amounts:
        if "ppp" not in context:
            return amount, first_year(context)
    return None, None


def parse_usd_amount(text: str) -> tuple[float | None, int | None]:
    """First US-dollar amount (skips NT$, A$, N$ and other "$" currencies)."""
    for amount, context in money_matches(text):
        return amount, first_year(context)
    return None, None


def parse_population(text: str) -> tuple[int | None, int | None]:
    """Population and its year; (None, None) when the text is not unambiguous.

    A few infoboxes list two populations at once ("38,247 Dutch side -
    36,992 French side"); guessing which one applies would be wrong.
    """
    text = normalize_numbers(text)
    candidates = [int(match.group(1).replace(",", "")) for match in POPULATION_RE.finditer(text)]
    candidates += [
        int(float(match.group(1)) * (1_000_000 if match.group(2).lower() == "million" else 1_000_000_000))
        for match in POPULATION_UNIT_RE.finditer(text)
    ]
    unique = list(dict.fromkeys(candidates))
    if len(unique) != 1:
        if unique:
            LOG.warning("Ambiguous population text, skipped: %s", text)
        return None, None
    return unique[0], first_year(text)


def parse_percent(text: str) -> tuple[float | None, int | None]:
    match = PERCENT_RE.search(normalize_numbers(text))
    if not match:
        return None, None
    value = float(match.group(1).replace("\u2212", "-").replace("\u2013", "-"))
    return value, first_year(text)


def parse_hdi(text: str) -> tuple[str | None, int | None]:
    """Human Development Index, kept as a 3-decimal string such as '0.530'."""
    match = HDI_RE.search(normalize_numbers(text))
    if not match:
        return None, None
    return match.group(0), first_year(text[match.end() :])


def parse_gini(text: str) -> tuple[float | None, int | None]:
    match = GINI_RE.search(normalize_numbers(text))
    if not match:
        return None, None
    value = float(match.group(1))
    if not 10 <= value <= 80:  # a Gini index is never outside this range
        return None, None
    return value, first_year(text[match.end() :])


# --------------------------------------------------------------------------
# Table and infobox parsing
# --------------------------------------------------------------------------
@dataclass
class TableRow:
    name: str
    wiki_title: str = ""
    wiki_url: str = ""
    values: dict[str, tuple[int | None, int | None]] = field(default_factory=dict)


def parse_gdp_table(
    table: Tag, country_table: bool
) -> tuple[list[TableRow], list[TableRow], dict[str, int | None]]:
    """Parse a GDP table into (country rows, aggregate rows, column years).

    In the country table a row is an aggregate when its first cell has no
    article link (the "World" row). In the regional table every row is an
    aggregate, even though some groupings link to an article.
    """
    rows = list(top_level_rows(table))
    header_cells = direct_cells(rows[0])
    columns: dict[str, int] = {}
    column_year: dict[str, int | None] = {}
    for index, cell in enumerate(header_cells):
        text = visible_text(cell)
        for key, pattern in SOURCE_PATTERNS:
            if pattern.match(text):
                columns[key] = index
                column_year[key] = first_year(text)
    missing = [source for source in SOURCES[:2] if source not in columns]
    if missing:
        raise LookupError(f"Could not find column(s) {missing} in table header")

    countries: list[TableRow] = []
    aggregates: list[TableRow] = []
    for row in rows[1:]:
        cells = direct_cells(row)
        if len(cells) != len(header_cells):
            continue  # empty spacer rows
        name = visible_text(cells[0])
        if not name:
            continue
        values = {
            source: parse_gdp_cell(cells[columns[source]], column_year.get(source))
            for source in columns
        }
        link = wiki_link(cells[0]) if country_table else None
        if link is None:
            aggregates.append(TableRow(name=name, values=values))
            continue
        title, url = link
        countries.append(TableRow(name=name, wiki_title=title, wiki_url=url, values=values))
    return countries, aggregates, column_year


def infobox_fields(soup: BeautifulSoup) -> dict[str, str]:
    """Flatten the page's infobox into {normalized label: text value}."""
    table = soup.select_one("table.infobox")
    if table is None:
        return {}
    fields: dict[str, str] = {}
    for row in top_level_rows(table):
        cells = direct_cells(row)
        headers = [cell for cell in cells if cell.name == "th"]
        data = [cell for cell in cells if cell.name == "td"]
        if len(headers) != 1 or not data:
            continue  # title rows, sub-headers, nested tables
        label = normalize_label(visible_text(headers[0]))
        fields.setdefault(label, visible_text(data[0]))
    return fields


def parse_detail_page(html: str) -> dict[str, object]:
    """Extract the enrichment columns from a country/economy article."""
    soup = make_soup(html)
    title = soup.find("h1")
    page_title = visible_text(title) if title else ""
    fields = infobox_fields(soup)

    def pick(*labels: str) -> str:
        for label in labels:
            if label in fields:
                return fields[label]
        return ""

    population, population_year = parse_population(pick("population"))
    per_capita, per_capita_year = parse_nominal_usd(pick("gdppercapita"))
    growth, growth_year = parse_percent(pick("gdpgrowth"))
    inflation, inflation_year = parse_percent(pick("inflationcpi", "inflation"))
    hdi, hdi_year = parse_hdi(pick("humandevelopmentindex", "hdi"))
    gini, gini_year = parse_gini(pick("ginicoefficient", "gini"))
    exports, exports_year = parse_usd_amount(pick("exports"))
    imports, imports_year = parse_usd_amount(pick("imports"))
    gdp, gdp_year = parse_nominal_usd(pick("gdp"))

    return {
        "page_title": page_title,
        "currency": pick("currency"),
        "population": population,
        "population_year": population_year,
        "gdp_per_capita_usd": per_capita,
        "gdp_per_capita_year": per_capita_year,
        "gdp_growth_pct": growth,
        "gdp_growth_year": growth_year,
        "inflation_pct": inflation,
        "inflation_year": inflation_year,
        "hdi": hdi,
        "hdi_year": hdi_year,
        "gini": gini,
        "gini_year": gini_year,
        "exports_usd_million": exports,
        "exports_year": exports_year,
        "imports_usd_million": imports,
        "imports_year": imports_year,
        "infobox_gdp_usd_million": gdp,
        "infobox_gdp_year": gdp_year,
    }


# --------------------------------------------------------------------------
# Output helpers
# --------------------------------------------------------------------------
def format_number(value: object) -> str:
    """CSV-friendly number: empty for missing values, 1810.0 becomes 1810."""
    if value is None or value == "":
        return ""
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value)
    return str(value)


def add_ranks(records: list[dict[str, object]], column: str, rank_column: str) -> None:
    """Competition ranking (1, 2, 2, 4) of `column`, largest value first."""
    ranked = sorted(
        (record for record in records if record.get(column) is not None),
        key=lambda record: record[column],  # type: ignore[arg-type,return-value]
        reverse=True,
    )
    previous_value: object = None
    previous_rank = 0
    for position, record in enumerate(ranked, start=1):
        if record[column] != previous_value:
            previous_rank = position
            previous_value = record[column]
        record[rank_column] = previous_rank


def write_csv(path: Path, fieldnames: list[str], records: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for record in records:
            writer.writerow({key: format_number(record.get(key)) for key in fieldnames})
    LOG.info("Wrote %s (%d rows)", path, len(records))


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-dir", type=Path, default=Path("data"), help="where the CSV files go")
    parser.add_argument("--cache-dir", type=Path, default=Path("data/raw"), help="where raw HTML is cached")
    parser.add_argument("--delay", type=float, default=1.0, help="seconds between HTTP requests (default 1.0)")
    parser.add_argument("--timeout", type=float, default=30.0, help="HTTP timeout in seconds")
    parser.add_argument("--user-agent", default=DEFAULT_USER_AGENT, help="User-Agent header to send")
    parser.add_argument("--refresh", action="store_true", help="ignore the cache and re-download")
    parser.add_argument("--no-details", action="store_true", help="skip the linked-article enrichment")
    parser.add_argument("--max-details", type=int, default=None, help="only enrich the first N rows (testing)")
    parser.add_argument(
        "--ignore-robots",
        action="store_true",
        help="do not check robots.txt (only for sites you own or have permission to scrape)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    fetcher = Fetcher(
        cache_dir=args.cache_dir,
        user_agent=args.user_agent,
        delay=args.delay,
        timeout=args.timeout,
        refresh=args.refresh,
        ignore_robots=args.ignore_robots,
    )

    # 1. List page ---------------------------------------------------------
    list_page = fetcher.get(LIST_URL)
    if list_page is None:
        LOG.error("List page not found: %s", LIST_URL)
        return 1
    retrieved_at = list_page.fetched_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    soup = make_soup(list_page.html)

    # 2. Main table and regional aggregates --------------------------------
    main_table = find_table(soup, ["imf", "world bank"])
    countries, world_rows, column_year = parse_gdp_table(main_table, country_table=True)
    LOG.info("Main table: %d country rows, %d aggregate row(s), column years %s",
             len(countries), len(world_rows), column_year)

    groupings = [(row, "country_table") for row in world_rows]
    try:
        regional_table = find_table(soup, ["regional groupings"])
        # For this table every row is an aggregate, so the second return value is the one we want.
        _, regional_rows, regional_year = parse_gdp_table(regional_table, country_table=False)
        groupings.extend((row, "regional_table") for row in regional_rows)
        if regional_year.get("worldbank") != column_year.get("worldbank"):
            LOG.warning(
                "Source inconsistency: main table says World Bank (%s), regional table says (%s)",
                column_year.get("worldbank"),
                regional_year.get("worldbank"),
            )
    except LookupError:
        LOG.warning("Regional groupings table not found; continuing without it")

    # 3. Follow links to the linked articles -------------------------------
    records: list[dict[str, object]] = []
    detail_total = 0 if args.no_details else len(countries)
    if args.max_details is not None:
        detail_total = min(detail_total, args.max_details)
    detail_done = 0
    for row in countries:
        record: dict[str, object] = {"country": row.name, "wiki_title": row.wiki_title, "wiki_url": row.wiki_url}
        for source in SOURCES:
            value, year = row.values.get(source, (None, None))
            record[f"gdp_{source}_usd_million"] = value
            record[f"gdp_{source}_year"] = year
        record["source_url"] = LIST_URL
        record["retrieved_at"] = retrieved_at

        if detail_done < detail_total:
            detail_done += 1
            page = fetcher.get(row.wiki_url)
            if page is None:
                LOG.warning("No detail page for %s (%s)", row.name, row.wiki_url)
            else:
                details = parse_detail_page(page.html)
                record.update({key: value for key, value in details.items() if key != "page_title"})
                if details["page_title"] and details["page_title"] != row.wiki_title.replace("_", " "):
                    LOG.debug("%s -> redirected to %s", row.wiki_title, details["page_title"])
            if detail_done % 25 == 0 or detail_done == detail_total:
                LOG.info("Detail pages: %d/%d", detail_done, detail_total)

        records.append(record)

    # 4. Ranks and output ---------------------------------------------------
    for source in SOURCES:
        add_ranks(records, f"gdp_{source}_usd_million", f"rank_{source}")

    write_csv(args.out_dir / "countries_gdp.csv", CSV_FIELDS, records)

    grouping_records = [
        {
            "grouping": row.name,
            "source_table": source_table,
            "gdp_imf_usd_million": row.values.get("imf", (None, None))[0],
            "gdp_imf_year": row.values.get("imf", (None, None))[1],
            "gdp_worldbank_usd_million": row.values.get("worldbank", (None, None))[0],
            "gdp_worldbank_year": row.values.get("worldbank", (None, None))[1],
            "gdp_un_usd_million": row.values.get("un", (None, None))[0],
            "gdp_un_year": row.values.get("un", (None, None))[1],
            "source_url": LIST_URL,
            "retrieved_at": retrieved_at,
        }
        for row, source_table in groupings
    ]
    write_csv(args.out_dir / "regional_groupings.csv", GROUPING_FIELDS, grouping_records)

    LOG.info(
        "Done: %d countries, %d groupings | %d pages downloaded, %d from cache",
        len(records),
        len(grouping_records),
        fetcher.downloaded,
        fetcher.cache_hits,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
