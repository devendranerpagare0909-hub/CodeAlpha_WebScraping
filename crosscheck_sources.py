#!/usr/bin/env python3
"""Cross-check the scraped GDP columns against the primary sources.

The list page on Wikipedia cites the IMF and the World Bank. This script
pulls the same indicators from their public APIs and compares them with
the scraped values, cell by cell, using the year stored with each cell.

    IMF         DataMapper API, indicator NGDPD (billions of current US$)
    World Bank  indicator NY.GDP.MKTP.CD (current US$)

Responses are cached in data/raw/, so the check can be repeated offline.
The United Nations column has no simple public API and is not checked.

    python crosscheck_sources.py              # uses the cache when present
    python crosscheck_sources.py --refresh    # download fresh API data
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

import requests

IMF_GDP_URL = "https://www.imf.org/external/datamapper/api/v1/NGDPD"
IMF_COUNTRIES_URL = "https://www.imf.org/external/datamapper/api/v1/countries"
WORLD_BANK_URL = (
    "https://api.worldbank.org/v2/country/all/indicator/NY.GDP.MKTP.CD"
    "?format=json&date=2005:2025&per_page=20000"
)
USER_AGENT = "GDPWikiScraper/1.0 (educational web-scraping exercise; python-requests)"

# Wikipedia's display name -> ISO3 code, for names that the APIs spell
# differently ("Korea, Republic of", "Congo, Dem. Rep. of", ...).
MANUAL_CODES = {
    "China": "CHN",
    "Russia": "RUS",
    "South Korea": "KOR",
    "Turkey": "TUR",
    "Taiwan": "TWN",
    "Hong Kong": "HKG",
    "Slovakia": "SVK",
    "DR Congo": "COD",
    "Ivory Coast": "CIV",
    "Macau": "MAC",
    "Kyrgyzstan": "KGZ",
    "North Korea": "PRK",
    "Congo": "COG",
    "Brunei": "BRN",
    "Laos": "LAO",
    "Bahamas": "BHS",
    "Palestine": "PSE",
    "South Sudan": "SSD",
    "U.S. Virgin Islands": "VIR",
    "Faroe Islands": "FRO",
    "Curaçao": "CUW",
    "Cape Verde": "CPV",
    "Gambia": "GMB",
    "Zanzibar": "EAZ",
    "Federated States of Micronesia": "FSM",
    "Nauru": "NRU",
}


def normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def load_json(url: str, cache_path: Path, refresh: bool) -> object:
    if cache_path.exists() and not refresh:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    print(f"GET {url}")
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=60)
    response.raise_for_status()
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(response.text, encoding="utf-8")
    return response.json()


def resolve_code(name: str, *name_maps: dict[str, str]) -> str | None:
    """ISO3 code for a scraped country name, trying each name map in turn."""
    for name_map in name_maps:
        code = name_map.get(normalize(name))
        if code:
            return code
    return MANUAL_CODES.get(name)


def compare(
    rows: list[dict[str, str]],
    column: str,
    year_column: str,
    values: dict[str, dict[str, float]],
    to_million: float,
    source_name_map: dict[str, str],
    fallback_name_map: dict[str, str],
) -> None:
    compared: list[tuple[float, str, str, float, float]] = []
    no_source: list[str] = []
    for row in rows:
        scraped = row[column]
        if not scraped:
            continue
        year = row[year_column]
        code = resolve_code(row["country"], source_name_map, fallback_name_map)
        reference = values.get(code or "", {}).get(year)
        if reference is None:
            no_source.append(f"{row['country']} ({code or 'no code'}, {year})")
            continue
        reference_million = round(reference * to_million, 3)
        gap = abs(float(scraped) - reference_million) / reference_million
        compared.append((gap, row["country"], year, float(scraped), reference_million))

    if not compared:
        print("  no comparable rows")
        return
    exact = sum(1 for gap, *_ in compared if gap < 1e-6)
    within_01 = sum(1 for gap, *_ in compared if gap <= 0.001)
    within_1 = sum(1 for gap, *_ in compared if gap <= 0.01)
    print(f"  rows compared:        {len(compared)}")
    print(f"  identical:            {exact}")
    print(f"  within 0.1%:          {within_01}")
    print(f"  within 1%:            {within_1}")
    print(f"  not in the API data:  {len(no_source)}"
          + (f"  e.g. {', '.join(no_source[:4])}" if no_source else ""))
    outliers = sorted((item for item in compared if item[0] > 0.001), reverse=True)
    if outliers:
        print("  differences above 0.1%:")
        for gap, country, year, scraped, reference in outliers:
            print(f"    {gap * 100:6.2f}%  {country:<22} {year}  "
                  f"scraped {scraped:>14,.1f}  source {reference:>14,.1f}  "
                  f"difference {scraped - reference:+,.1f}")
    else:
        print("  no difference above 0.1%")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--cache-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--refresh", action="store_true", help="ignore the cached API responses")
    args = parser.parse_args(argv)

    with (args.data_dir / "countries_gdp.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    # IMF ------------------------------------------------------------------
    imf_values = load_json(IMF_GDP_URL, args.cache_dir / "api_imf_ngdpd.json", args.refresh)["values"]["NGDPD"]
    imf_countries = load_json(IMF_COUNTRIES_URL, args.cache_dir / "api_imf_countries.json", args.refresh)["countries"]
    imf_names = {
        normalize(meta["label"]): code for code, meta in imf_countries.items() if meta.get("label")
    }

    # World Bank -----------------------------------------------------------
    world_bank = load_json(WORLD_BANK_URL, args.cache_dir / "api_worldbank_gdp.json", args.refresh)
    world_bank_meta, world_bank_records = world_bank[0], world_bank[1]
    wb_values: dict[str, dict[str, float]] = {}
    wb_names: dict[str, str] = {}
    for record in world_bank_records:
        code = record["countryiso3code"] or record["country"]["id"]
        wb_values.setdefault(code, {})[record["date"]] = record["value"]
        wb_names.setdefault(normalize(record["country"]["value"]), code)

    print("IMF (DataMapper NGDPD, billions of US$) vs gdp_imf_usd_million")
    compare(rows, "gdp_imf_usd_million", "gdp_imf_year", imf_values, 1_000.0, imf_names, wb_names)
    print()
    print(f"World Bank (NY.GDP.MKTP.CD, US$; data last updated {world_bank_meta.get('lastupdated')}) "
          "vs gdp_worldbank_usd_million")
    compare(rows, "gdp_worldbank_usd_million", "gdp_worldbank_year", wb_values, 1e-6, wb_names, imf_names)
    return 0


if __name__ == "__main__":
    sys.exit(main())
