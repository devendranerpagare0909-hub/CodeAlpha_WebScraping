#!/usr/bin/env python3
"""Streamlit dashboard for the scraped GDP dataset.

Explore the CSV files produced by scraper.py and run the three project
scripts (scrape, validate, cross-check) from the browser.

    streamlit run app.py

On Streamlit Community Cloud, optionally set ADMIN_PASSWORD in the app's
Secrets to protect the "Run scripts" tab from public visitors.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
COUNTRIES_CSV = DATA_DIR / "countries_gdp.csv"
GROUPINGS_CSV = DATA_DIR / "regional_groupings.csv"
PREVIEW_DIR = DATA_DIR / "preview"

NUMERIC_COLUMNS = {
    "gdp_imf_usd_million", "gdp_imf_year", "gdp_worldbank_usd_million", "gdp_worldbank_year",
    "gdp_un_usd_million", "gdp_un_year", "rank_imf", "rank_worldbank", "rank_un",
    "population", "population_year", "gdp_per_capita_usd", "gdp_per_capita_year",
    "gdp_growth_pct", "gdp_growth_year", "inflation_pct", "inflation_year",
    "hdi", "hdi_year", "gini", "gini_year", "exports_usd_million", "exports_year",
    "imports_usd_million", "imports_year", "infobox_gdp_usd_million", "infobox_gdp_year",
}

SCRIPTS = {
    "scrape": ("scraper.py", "Scrape the data"),
    "validate": ("validate.py", "Validation report"),
    "crosscheck": ("crosscheck_sources.py", "Primary-source cross-check"),
}
PROGRESS_RE = re.compile(r"Detail pages: (\d+)/(\d+)")

st.set_page_config(page_title="GDP Dashboard", page_icon="📊", layout="wide")


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def load_csv(path_str: str, mtime: float) -> pd.DataFrame:
    """Read a CSV; `mtime` is part of the cache key so edits reload the data."""
    path = Path(path_str)
    if not path.exists():
        return pd.DataFrame()
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    for col in NUMERIC_COLUMNS & set(df.columns):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def load(path: Path) -> pd.DataFrame:
    mtime = path.stat().st_mtime if path.exists() else 0.0
    return load_csv(str(path), mtime)


def name_column(df: pd.DataFrame) -> str:
    for candidate in ("country", "country_name", "name", "country_or_territory"):
        if candidate in df.columns:
            return candidate
    return df.columns[0]


def fmt_usd_million(value) -> str:
    if value is None or pd.isna(value):
        return "n/a"
    return f"${value / 1_000_000:,.1f} trillion" if value >= 1_000_000 else f"${value:,.0f} million"


# --------------------------------------------------------------------------
# Running the project scripts
# --------------------------------------------------------------------------
def scrape_options(details: bool, delay: float, max_details: int | None,
                   refresh: bool, user_agent: str) -> tuple[list[str], bool]:
    """Translate the form into whitelisted scraper.py arguments.

    A limited run writes to data/preview/ and leaves the full dataset alone.
    """
    args: list[str] = []
    preview = False
    if not details:
        args.append("--no-details")
        preview = True
    args += ["--delay", str(min(max(delay, 0.5), 10.0))]
    if max_details:
        args += ["--max-details", str(max(int(max_details), 0))]
        preview = True
    if preview:
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        args += ["--out-dir", str(PREVIEW_DIR.relative_to(BASE_DIR))]
    if refresh:
        args.append("--refresh")
    user_agent = user_agent.replace("\n", " ").replace("\r", " ").strip()
    if user_agent:
        args += ["--user-agent", user_agent[:200]]
    return args, preview


def run_script(kind: str, extra_args: list[str] | None = None) -> None:
    script, title = SCRIPTS[kind]
    if not (BASE_DIR / script).exists():
        st.error(f"`{script}` was not found in the repository.")
        return

    command = [sys.executable, "-u", script, *(extra_args or [])]
    log: list[str] = [f"$ {' '.join(command)}"]
    started = time.monotonic()

    with st.status(f"Running: {title}…", expanded=True) as status:
        progress = st.progress(0.0)
        box = st.empty()
        box.code("\n".join(log), language="text")
        try:
            process = subprocess.Popen(
                command,
                cwd=BASE_DIR,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env={**os.environ, "PYTHONUNBUFFERED": "1"},
            )
            assert process.stdout is not None
            for line in process.stdout:
                line = line.rstrip("\n")
                log.append(line)
                match = PROGRESS_RE.search(line)
                if match and int(match.group(2)):
                    progress.progress(min(int(match.group(1)) / int(match.group(2)), 1.0))
                box.code("\n".join(log[-300:]), language="text")
            process.wait()
            ok = process.returncode == 0
        except Exception as exc:
            log.append(f"Could not start the job: {exc}")
            box.code("\n".join(log[-300:]), language="text")
            ok = False

        duration = round(time.monotonic() - started, 1)
        status.update(
            label=f"{title}: {'succeeded' if ok else 'failed'} in {duration}s",
            state="complete" if ok else "error",
            expanded=False,
        )

    if ok:
        st.cache_data.clear()
        st.success(f"{title} finished in {duration}s. Open the Data tab to see the results.")
    else:
        st.error(f"{title} failed. Check the log above.")


def password_ok() -> bool:
    """Gate the run tab if ADMIN_PASSWORD is set in Streamlit secrets."""
    try:
        expected = st.secrets["ADMIN_PASSWORD"]
    except Exception:
        return True  # no password configured (e.g. running locally)
    if st.session_state.get("authed"):
        return True
    entered = st.text_input("Password", type="password")
    if entered and entered == expected:
        st.session_state["authed"] = True
        st.rerun()
    elif entered:
        st.error("Wrong password.")
    return False


# --------------------------------------------------------------------------
# UI
# --------------------------------------------------------------------------
st.title("📊 GDP Dashboard")
st.caption("Explore the scraped GDP dataset and run the project scripts.")

tab_data, tab_charts, tab_run = st.tabs(["Data", "Charts", "Run scripts"])

countries = load(COUNTRIES_CSV)
groupings = load(GROUPINGS_CSV)

# ---- Data -----------------------------------------------------------------
with tab_data:
    if countries.empty:
        st.info("No data yet. Open the **Run scripts** tab and run the scraper first.")
    else:
        updated = datetime.fromtimestamp(COUNTRIES_CSV.stat().st_mtime, tz=timezone.utc)
        retrieved = countries["retrieved_at"].iloc[0] if "retrieved_at" in countries else "n/a"
        source_url = countries["source_url"].iloc[0] if "source_url" in countries else None

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Rows", len(countries))
        c2.metric("Columns", len(countries.columns))
        c3.metric("Retrieved at", str(retrieved))
        c4.metric("File updated", updated.strftime("%Y-%m-%d %H:%M UTC"))

        if not groupings.empty and {"grouping", "source_table"} <= set(groupings.columns):
            world = groupings[(groupings["grouping"] == "World")
                              & (groupings["source_table"] == "country_table")]
            if not world.empty:
                w = world.iloc[0]
                st.write(
                    "**World GDP** — "
                    f"IMF: {fmt_usd_million(w.get('gdp_imf_usd_million'))} · "
                    f"World Bank: {fmt_usd_million(w.get('gdp_worldbank_usd_million'))} · "
                    f"UN: {fmt_usd_million(w.get('gdp_un_usd_million'))}"
                )
        if source_url:
            st.caption(f"Source: {source_url}")

        name_col = name_column(countries)
        search = st.text_input("Search", placeholder=f"Filter by {name_col}…")
        default_cols = list(countries.columns[:8])
        chosen = st.multiselect("Columns", list(countries.columns), default=default_cols)

        view = countries
        if search:
            view = view[view[name_col].astype(str).str.contains(search, case=False, na=False)]
        if chosen:
            view = view[chosen]

        st.dataframe(view, use_container_width=True, hide_index=True)
        st.download_button(
            "Download filtered CSV",
            view.to_csv(index=False).encode("utf-8"),
            file_name="countries_gdp_filtered.csv",
            mime="text/csv",
        )

        if not groupings.empty:
            with st.expander("Regional groupings"):
                st.dataframe(groupings, use_container_width=True, hide_index=True)

# ---- Charts ---------------------------------------------------------------
with tab_charts:
    if countries.empty:
        st.info("No data to chart yet.")
    else:
        name_col = name_column(countries)
        numeric_cols = [c for c in countries.columns
                        if c in NUMERIC_COLUMNS and not c.endswith("_year") and not c.startswith("rank_")]
        if not numeric_cols:
            st.warning("No numeric columns found in the dataset.")
        else:
            st.subheader("Top countries")
            left, right = st.columns([3, 1])
            default_idx = numeric_cols.index("gdp_imf_usd_million") if "gdp_imf_usd_million" in numeric_cols else 0
            metric = left.selectbox("Metric", numeric_cols, index=default_idx)
            top_n = right.slider("Top N", 5, 50, 15)
            top = countries.nlargest(top_n, metric)[[name_col, metric]].set_index(name_col)
            st.bar_chart(top)

            st.subheader("Compare two metrics")
            a, b = st.columns(2)
            x = a.selectbox("X axis", numeric_cols, index=0, key="x_axis")
            y = b.selectbox("Y axis", numeric_cols, index=min(1, len(numeric_cols) - 1), key="y_axis")
            st.scatter_chart(countries[[name_col, x, y]].dropna(), x=x, y=y)

# ---- Run scripts ----------------------------------------------------------
with tab_run:
    st.warning(
        "This tab runs the project scripts on the server. On a public deployment, "
        "set an `ADMIN_PASSWORD` secret so only you can use it. Files written here "
        "are temporary on Streamlit Community Cloud and reset when the app restarts."
    )
    if password_ok():
        st.subheader("1 · Scrape the data")
        with st.expander("Scraper options", expanded=False):
            o1, o2 = st.columns(2)
            details = o1.checkbox("Visit every detail page", value=True,
                                  help="Unchecked = quick preview run written to data/preview/.")
            refresh = o1.checkbox("Refresh cached pages", value=False)
            delay = o2.number_input("Delay between requests (s)", 0.5, 10.0, 1.0, step=0.5)
            max_details = o2.number_input("Max detail pages (0 = all)", 0, 500, 0, step=5)
            user_agent = st.text_input("Custom user agent (optional)")

        if st.button("Run scraper", type="primary"):
            args, preview = scrape_options(details, delay, int(max_details) or None, refresh, user_agent)
            if preview:
                st.info("Limited run: results go to data/preview/ and the full dataset is untouched.")
            run_script("scrape", args)

        st.divider()
        v1, v2 = st.columns(2)
        with v1:
            st.subheader("2 · Validation report")
            if st.button("Run validation"):
                run_script("validate")
        with v2:
            st.subheader("3 · Primary-source cross-check")
            if st.button("Run cross-check"):
                run_script("crosscheck")
