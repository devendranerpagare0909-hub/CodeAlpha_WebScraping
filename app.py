#!/usr/bin/env python3
"""Interactive dashboard for the scraped GDP dataset.

A small Flask app that lets you explore the CSV files produced by
scraper.py and run the three project scripts from the browser.

    python app.py                          # http://127.0.0.1:5000
    python app.py --host 0.0.0.0 --port 8000

The server runs the fixed project scripts only; it is meant for local use
and should not be exposed to the public internet.
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
COUNTRIES_CSV = DATA_DIR / "countries_gdp.csv"
GROUPINGS_CSV = DATA_DIR / "regional_groupings.csv"
PREVIEW_DIR = DATA_DIR / "preview"

app = Flask(__name__, template_folder="dashboard/templates", static_folder="dashboard/static")
app.json.sort_keys = False
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
app.config["TEMPLATES_AUTO_RELOAD"] = True  # pick up edits to index.html without a restart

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
MAX_JOBS = 30


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------
def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def to_number(value: str) -> float | int | None:
    if value is None or value.strip() == "":
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return int(number) if number.is_integer() else number


def load_countries() -> list[dict[str, object]]:
    rows = []
    for row in read_csv(COUNTRIES_CSV):
        rows.append(
            {key: to_number(value) if key in NUMERIC_COLUMNS else value for key, value in row.items()}
        )
    return rows


def load_groupings() -> list[dict[str, object]]:
    numeric = {"gdp_imf_usd_million", "gdp_imf_year", "gdp_worldbank_usd_million",
               "gdp_worldbank_year", "gdp_un_usd_million", "gdp_un_year"}
    return [
        {key: to_number(value) if key in numeric else value for key, value in row.items()}
        for row in read_csv(GROUPINGS_CSV)
    ]


def build_meta(rows: list[dict[str, object]]) -> dict[str, object]:
    groupings = load_groupings()
    world = next(
        (row for row in groupings
         if row.get("grouping") == "World" and row.get("source_table") == "country_table"),
        None,
    )
    updated = None
    if COUNTRIES_CSV.exists():
        updated = datetime.fromtimestamp(COUNTRIES_CSV.stat().st_mtime, tz=timezone.utc)
    return {
        "row_count": len(rows),
        "columns": list(rows[0].keys()) if rows else [],
        "retrieved_at": rows[0].get("retrieved_at") if rows else None,
        "source_url": rows[0].get("source_url") if rows else None,
        "world": world,
        "file_updated_at": updated.strftime("%Y-%m-%d %H:%M UTC") if updated else None,
    }


# --------------------------------------------------------------------------
# Background jobs
# --------------------------------------------------------------------------
def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Job:
    id: str
    kind: str
    title: str
    command: list[str]
    preview: bool = False
    status: str = "queued"
    started_at: str | None = None
    finished_at: str | None = None
    started_monotonic: float = 0.0
    duration: float | None = None
    returncode: int | None = None
    progress: float | None = None
    log: list[str] = field(default_factory=list)


JOBS: dict[str, Job] = {}
JOBS_LOCK = threading.Lock()
RUNNING_JOB: str | None = None


def scrape_options(options: dict[str, object]) -> tuple[list[str], bool]:
    """Translate the form's options into whitelisted scraper.py arguments.

    Returns the arguments and whether this is a limited "preview" run. A
    limited run stops before every article has been visited, so it writes to
    data/preview/ and leaves the full dataset in data/ untouched.
    """
    args: list[str] = []
    preview = False
    if not options.get("details", True):
        args.append("--no-details")
        preview = True
    try:
        delay = float(options.get("delay", 1.0))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        delay = 1.0
    args += ["--delay", str(min(max(delay, 0.5), 10.0))]
    limit = options.get("max_details")
    if limit not in (None, ""):
        try:
            args += ["--max-details", str(max(int(limit), 0))]  # type: ignore[arg-type]
            preview = True
        except (TypeError, ValueError):
            pass
    if preview:
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        args += ["--out-dir", str(PREVIEW_DIR.relative_to(BASE_DIR))]
    if options.get("refresh"):
        args.append("--refresh")
    user_agent = str(options.get("user_agent") or "").replace("\n", " ").replace("\r", " ").strip()
    if user_agent:
        args += ["--user-agent", user_agent[:200]]
    return args, preview


def run_job(job: Job) -> None:
    global RUNNING_JOB
    job.status = "running"
    job.started_at = now_iso()
    job.started_monotonic = time.monotonic()
    job.log.append(f"$ {' '.join(job.command)}")
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    try:
        process = subprocess.Popen(
            job.command,
            cwd=BASE_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=env,
        )
        assert process.stdout is not None
        for line in process.stdout:
            line = line.rstrip("\n")
            job.log.append(line)
            match = PROGRESS_RE.search(line)
            if match:
                job.progress = int(match.group(1)) / int(match.group(2))
        process.wait()
        job.returncode = process.returncode
        job.status = "succeeded" if process.returncode == 0 else "failed"
    except Exception as exc:  # pragma: no cover - only if the script is missing
        job.log.append(f"Could not start the job: {exc}")
        job.status = "failed"
    finally:
        job.finished_at = now_iso()
        job.duration = round(time.monotonic() - job.started_monotonic, 1)
        with JOBS_LOCK:
            RUNNING_JOB = None
            for old_id in list(JOBS)[MAX_JOBS:]:
                if JOBS[old_id].status in {"succeeded", "failed"}:
                    del JOBS[old_id]


def job_summary(job: Job) -> dict[str, object]:
    return {
        "id": job.id,
        "kind": job.kind,
        "title": job.title,
        "status": job.status,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "duration": job.duration,
        "returncode": job.returncode,
        "progress": job.progress,
        "log_lines": len(job.log),
        "preview": job.preview,
    }


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/countries")
def api_countries():
    return jsonify(load_countries())


@app.get("/api/meta")
def api_meta():
    rows = load_countries()
    meta = build_meta(rows)
    with JOBS_LOCK:
        meta["running_job"] = RUNNING_JOB
    return jsonify(meta)


@app.get("/api/jobs")
def api_jobs():
    with JOBS_LOCK:
        jobs = [job_summary(job) for job in JOBS.values()]
    return jsonify(list(reversed(jobs)))


@app.post("/api/jobs")
def api_create_job():
    # Requiring JSON means a cross-site form cannot trigger a job: browsers
    # send a pre-flight for JSON requests, and no CORS headers are returned.
    if not request.is_json:
        abort(415, "Send application/json")
    payload = request.get_json(silent=True) or {}
    kind = payload.get("kind")
    if kind not in SCRIPTS:
        abort(400, "Unknown job kind")
    script, title = SCRIPTS[kind]
    command = [sys.executable, "-u", script]
    preview = False
    if kind == "scrape":
        options = payload.get("options")
        extra, preview = scrape_options(options if isinstance(options, dict) else {})
        command += extra

    global RUNNING_JOB
    with JOBS_LOCK:
        if RUNNING_JOB is not None:
            return jsonify({"error": "A job is already running", "job_id": RUNNING_JOB}), 409
        job = Job(id=uuid.uuid4().hex[:8], kind=kind, title=title, command=command, preview=preview)
        JOBS[job.id] = job
        RUNNING_JOB = job.id
    threading.Thread(target=run_job, args=(job,), daemon=True).start()
    return jsonify(job_summary(job)), 202


@app.get("/api/jobs/<job_id>")
def api_job(job_id: str):
    job = JOBS.get(job_id)
    if job is None:
        abort(404, "Unknown job")
    try:
        offset = max(int(request.args.get("offset", 0)), 0)
    except ValueError:
        offset = 0
    data = job_summary(job)
    data["log"] = job.log[offset:]
    data["offset"] = len(job.log)
    return jsonify(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to reach it from another device")
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args(argv)
    print(f"Dashboard: http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
