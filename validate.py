#!/usr/bin/env python3
"""Data-quality checks for the scraped GDP dataset.

Reads data/countries_gdp.csv and data/regional_groupings.csv and reports
on structure, completeness, internal consistency and cross-source
agreement. Every check prints PASS, WARN, FAIL or INFO.

    python validate.py                       # print the report
    python validate.py --report report.md    # also save it as Markdown
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path
from statistics import median

from scraper import CSV_FIELDS, GROUPING_FIELDS

SOURCES = ("imf", "worldbank", "un")
SOURCE_LABEL = {"imf": "IMF", "worldbank": "World Bank", "un": "United Nations"}
DETAIL_COLUMNS = (
    "currency",
    "population",
    "gdp_per_capita_usd",
    "gdp_growth_pct",
    "inflation_pct",
    "hdi",
    "gini",
    "exports_usd_million",
    "imports_usd_million",
    "infobox_gdp_usd_million",
)
# Sane value ranges; anything outside is almost certainly a parsing error.
RANGES = {
    "population": (1, 2_000_000_000),
    "gdp_per_capita_usd": (1, 1_000_000),
    "gdp_growth_pct": (-100, 200),
    "inflation_pct": (-100, 1_000),
    "hdi": (0, 1),
    "gini": (0, 100),
    "exports_usd_million": (0, 10_000_000),
    "imports_usd_million": (0, 10_000_000),
}


def to_number(value: str | None) -> float | None:
    if value is None or value.strip() == "":
        return None
    try:
        return float(value)
    except ValueError:
        return None


def fmt(value: float | None, digits: int = 1) -> str:
    return "n/a" if value is None else f"{value:,.{digits}f}"


class Report:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.failures = 0
        self.warnings = 0

    def add(self, status: str, title: str, detail: str = "") -> None:
        if status == "FAIL":
            self.failures += 1
        elif status == "WARN":
            self.warnings += 1
        self.lines.append(f"[{status}] {title}")
        if detail:
            self.lines.extend(f"       {line}" for line in detail.splitlines())

    def render(self) -> str:
        return "\n".join(self.lines)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def check_structure(report: Report, rows: list[dict[str, str]], groups: list[dict[str, str]]) -> None:
    missing = [field for field in CSV_FIELDS if field not in (rows[0] if rows else {})]
    report.add("PASS" if not missing else "FAIL", "All expected columns are present",
               f"missing: {missing}" if missing else f"{len(CSV_FIELDS)} columns")
    missing_groups = [field for field in GROUPING_FIELDS if field not in (groups[0] if groups else {})]
    report.add("PASS" if not missing_groups else "FAIL", "Grouping file has all expected columns",
               f"missing: {missing_groups}" if missing_groups else f"{len(groups)} rows")

    count = len(rows)
    report.add("PASS" if 200 <= count <= 260 else "WARN", f"Row count is {count}",
               "expected roughly 200-230 countries and territories")

    names = [row["country"] for row in rows]
    duplicates = [name for name, n in Counter(names).items() if n > 1]
    report.add("PASS" if not duplicates else "FAIL", "Country names are unique",
               f"duplicates: {duplicates}" if duplicates else "")

    urls = [row["wiki_url"] for row in rows]
    bad_urls = [url for url in urls if not url.startswith("https://en.wikipedia.org/wiki/")]
    report.add("PASS" if not bad_urls else "FAIL", "Every row links to an English Wikipedia article",
               f"bad urls: {bad_urls[:5]}" if bad_urls else "")


def check_values(report: Report, rows: list[dict[str, str]], groups: list[dict[str, str]]) -> None:
    bad_numbers: list[str] = []
    missing_year: list[str] = []
    bad_years: list[str] = []
    for row in rows:
        for source in SOURCES:
            value = to_number(row[f"gdp_{source}_usd_million"])
            year = to_number(row[f"gdp_{source}_year"])
            if value is not None and (value <= 0 or value != int(value)):
                bad_numbers.append(f"{row['country']} {source}={value}")
            if value is not None and year is None:
                missing_year.append(f"{row['country']} {source}")
            if year is not None and not 1990 <= year <= 2030:
                bad_years.append(f"{row['country']} {source}={year}")
    report.add("PASS" if not bad_numbers else "FAIL", "GDP values are positive whole numbers (USD million)",
               "; ".join(bad_numbers[:8]) if bad_numbers else "")
    report.add("PASS" if not missing_year else "FAIL", "Every GDP value has a year",
               "; ".join(missing_year[:8]) if missing_year else "")
    report.add("PASS" if not bad_years else "FAIL", "Years are within 1990-2030",
               "; ".join(bad_years[:8]) if bad_years else "")

    # Column year (the table header) is the most common year in each column.
    detail_lines = []
    for source in SOURCES:
        years = [int(row[f"gdp_{source}_year"]) for row in rows if row[f"gdp_{source}_year"]]
        default_year = Counter(years).most_common(1)[0][0] if years else None
        present = len(years)
        off_year = sorted({year for year in years if year != default_year})
        detail_lines.append(
            f"{SOURCE_LABEL[source]:<14} column year {default_year}, {present}/{len(rows)} values present"
            + (f", other years in cells: {off_year}" if off_year else "")
        )
    report.add("INFO", "GDP coverage and cell-level years", "\n".join(detail_lines))

    out_of_range: list[str] = []
    for row in rows:
        for column, (low, high) in RANGES.items():
            value = to_number(row[column])
            if value is not None and not low <= value <= high:
                out_of_range.append(f"{row['country']} {column}={value}")
    report.add("PASS" if not out_of_range else "FAIL", "Enrichment values are within plausible ranges",
               "; ".join(out_of_range[:8]) if out_of_range else "")

    coverage = []
    for column in DETAIL_COLUMNS:
        present = sum(1 for row in rows if row[column].strip())
        coverage.append(f"{column:<24} {present:>3}/{len(rows)}")
    report.add("INFO", "Enrichment coverage (values found in the linked article's infobox)",
               "\n".join(coverage))


def check_ranks(report: Report, rows: list[dict[str, str]]) -> None:
    problems: list[str] = []
    for source in SOURCES:
        value_col, rank_col = f"gdp_{source}_usd_million", f"rank_{source}"
        present = [(row["country"], to_number(row[value_col]), to_number(row[rank_col])) for row in rows]
        present = [item for item in present if item[1] is not None]
        for country, value, rank in present:
            expected = 1 + sum(1 for _, other, _ in present if other > value)
            if rank != expected:
                problems.append(f"{country} {source}: rank {rank}, expected {expected}")
    report.add("PASS" if not problems else "FAIL", "Ranks match the values (1 = largest)",
               "; ".join(problems[:8]) if problems else "")


def relative_difference(a: float, b: float) -> float:
    return abs(a - b) / max(a, b)


def check_cross_source(report: Report, rows: list[dict[str, str]]) -> None:
    pairs = (("imf", "worldbank"), ("imf", "un"), ("worldbank", "un"))
    lines = []
    worst: list[tuple[float, str]] = []
    for left, right in pairs:
        diffs = []
        for row in rows:
            a, b = to_number(row[f"gdp_{left}_usd_million"]), to_number(row[f"gdp_{right}_usd_million"])
            if a is None or b is None:
                continue
            diff = relative_difference(a, b)
            diffs.append(diff)
            worst.append((diff, f"{row['country']}: {SOURCE_LABEL[left]} {fmt(a, 0)} vs {SOURCE_LABEL[right]} {fmt(b, 0)}"))
        lines.append(
            f"{SOURCE_LABEL[left]} vs {SOURCE_LABEL[right]:<12} n={len(diffs):<3} median gap {median(diffs) * 100:5.1f}%"
            f"   rows differing by >25%: {sum(1 for d in diffs if d > 0.25)}"
        )
    report.add("INFO", "Cross-source agreement (different vintages, so gaps are expected)", "\n".join(lines))
    worst.sort(reverse=True)
    report.add("INFO", "Largest cross-source gaps",
               "\n".join(f"{diff * 100:5.1f}%  {text}" for diff, text in worst[:8]))


def check_world_total(report: Report, rows: list[dict[str, str]], groups: list[dict[str, str]]) -> None:
    # The page prints a World total in both tables; compare against the one
    # in the country table because it shares the country rows' vintages.
    world = next(
        (row for row in groups
         if row["grouping"] == "World" and row.get("source_table") == "country_table"),
        None,
    )
    if world is None:
        report.add("WARN", "World total not found in regional_groupings.csv")
        return
    lines = []
    for source in SOURCES:
        column = f"gdp_{source}_usd_million"
        total = to_number(world.get(column))
        if total is None:
            continue
        country_sum = sum(to_number(row[column]) or 0 for row in rows)
        lines.append(f"{SOURCE_LABEL[source]:<14} sum of rows {fmt(country_sum, 0):>15}  World {fmt(total, 0):>15}  ratio {country_sum / total:.3f}")
    report.add("INFO", "Sum of country rows against the published World total", "\n".join(lines))

    # The page prints the World total twice; the World Bank vintage differs.
    other_worlds = [
        row for row in groups
        if row["grouping"] == "World" and row.get("source_table") != "country_table"
    ]
    for other in other_worlds:
        if other.get("gdp_worldbank_year") != world.get("gdp_worldbank_year"):
            report.add(
                "WARN",
                "The page's regional table uses a different World Bank vintage than its country table",
                f"country table: World Bank {world.get('gdp_worldbank_year')} = {world.get('gdp_worldbank_usd_million')}\n"
                f"regional table: World Bank {other.get('gdp_worldbank_year')} = {other.get('gdp_worldbank_usd_million')}",
            )


def check_infobox_consistency(report: Report, rows: list[dict[str, str]]) -> None:
    """Compare the infobox of each linked article with the list table."""
    compared = []
    for row in rows:
        table_gdp = to_number(row["gdp_imf_usd_million"])
        infobox_gdp = to_number(row["infobox_gdp_usd_million"])
        if table_gdp is None or infobox_gdp is None:
            continue
        if row["gdp_imf_year"] != row["infobox_gdp_year"]:
            continue  # different years are not comparable
        compared.append((relative_difference(table_gdp, infobox_gdp), row["country"], table_gdp, infobox_gdp))
    if not compared:
        report.add("INFO", "Infobox GDP cross-check: no comparable rows")
    else:
        within_1 = sum(1 for diff, *_ in compared if diff <= 0.01)
        within_5 = sum(1 for diff, *_ in compared if diff <= 0.05)
        within_10 = sum(1 for diff, *_ in compared if diff <= 0.10)
        n = len(compared)
        status = "PASS" if within_5 / n >= 0.7 else "WARN"
        compared.sort(reverse=True)
        worst = "\n".join(
            f"{diff * 100:5.1f}%  {country}: table {fmt(a, 0)} vs infobox {fmt(b, 0)}"
            for diff, country, a, b in compared[:8]
        )
        report.add(
            status,
            f"Infobox nominal GDP agrees with the IMF column where the year matches (n={n})",
            f"within 1%: {within_1}   within 5%: {within_5}   within 10%: {within_10}\n"
            "largest gaps:\n" + worst,
        )

    # The infobox's own GDP, population and per-capita figure should agree.
    # A mismatch here usually means one of the three was parsed wrongly;
    # smaller gaps come from the infobox mixing different years.
    compared_pc = []
    for row in rows:
        gdp = to_number(row["infobox_gdp_usd_million"])
        population = to_number(row["population"])
        per_capita = to_number(row["gdp_per_capita_usd"])
        if not gdp or not population or not per_capita:
            continue
        implied = gdp * 1_000_000 / population
        compared_pc.append((relative_difference(implied, per_capita), row["country"], implied, per_capita))
    if compared_pc:
        within_10 = sum(1 for diff, *_ in compared_pc if diff <= 0.10)
        n = len(compared_pc)
        compared_pc.sort(reverse=True)
        worst = "\n".join(
            f"{diff * 100:5.1f}%  {country}: GDP/population {fmt(a, 0)} vs infobox {fmt(b, 0)}"
            for diff, country, a, b in compared_pc[:6]
        )
        report.add(
            "PASS" if within_10 / n >= 0.8 else "WARN",
            f"Infobox GDP / population is close to the infobox GDP per capita (n={n})",
            f"within 10%: {within_10} of {n}\nlargest gaps:\n" + worst,
        )


def check_raw_html(report: Report, rows: list[dict[str, str]], data_dir: Path, cache_dir: Path) -> None:
    """Independent smoke test: the formatted values must exist in the raw page."""
    candidates = sorted((data_dir / "source").glob("list_page*.html"))
    candidates += sorted(cache_dir.glob("wiki_List_of_countries_by_GDP*nominal*.html"))
    if not candidates:
        report.add("INFO", "No copy of the list page found; skipped the raw-HTML smoke test")
        return
    html = candidates[0].read_text(encoding="utf-8")
    missing = []
    for row in rows:
        value = to_number(row["gdp_imf_usd_million"])
        if value is not None and f"{int(value):,}" not in html:
            missing.append(f"{row['country']} ({int(value):,})")
    report.add("PASS" if not missing else "WARN",
               "Every IMF value occurs verbatim in the raw HTML of the list page",
               f"not found: {missing[:8]}" if missing else f"{len(rows)} rows checked against {candidates[0].name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--cache-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--report", type=Path, default=None, help="also write the report to this Markdown file")
    args = parser.parse_args(argv)

    rows = read_csv(args.data_dir / "countries_gdp.csv")
    groups = read_csv(args.data_dir / "regional_groupings.csv")
    report = Report()
    check_structure(report, rows, groups)
    check_values(report, rows, groups)
    check_ranks(report, rows)
    check_cross_source(report, rows)
    check_world_total(report, rows, groups)
    check_infobox_consistency(report, rows)
    check_raw_html(report, rows, args.data_dir, args.cache_dir)

    summary = f"{report.failures} failure(s), {report.warnings} warning(s)"
    report.add("PASS" if report.failures == 0 else "FAIL", f"Summary: {summary}")
    text = report.render()
    print(text)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(f"```\n{text}\n```\n", encoding="utf-8")
        print(f"\nReport written to {args.report}")
    return 1 if report.failures else 0


if __name__ == "__main__":
    sys.exit(main())
