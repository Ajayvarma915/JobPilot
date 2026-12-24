"""Writes data/job_labels.csv: your listed jobs, for you to mark "apply", "stretch" or "no".

Run: python -m scripts.label_jobs        (run it again later to add new jobs; your labels are kept)
Then: python -m scripts.evaluate_ranking
"""
from __future__ import annotations

import csv
from pathlib import Path

from app.config import USER_DATA_DIR

LABELS_FILE = USER_DATA_DIR / "job_labels.csv"
COLUMNS = ("job_id", "label", "company", "title", "location", "url")
WANTED = 50


def read_labels(path: Path = LABELS_FILE) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def merge(existing: list[dict[str, str]], listed: list[dict[str, str]], wanted: int = WANTED) -> list[dict[str, str]]:
    """Every row already there stays as you left it; new jobs are added until there are enough to label."""
    seen = {row["job_id"] for row in existing}
    rows = list(existing)
    for row in listed:
        if len(rows) >= wanted:
            break
        if row["job_id"] not in seen:
            seen.add(row["job_id"])
            rows.append(row)
    return rows


def listed_jobs() -> list[dict[str, str]]:
    from fastapi.testclient import TestClient

    from app.api.main import app

    client = TestClient(app, base_url="http://127.0.0.1:8000")
    page = client.get("/api/jobs?limit=100&location=India&role_scope=software_engineering").json()
    rows = [{"job_id": str(job["id"]), "label": "", "company": job["company"]["name"], "title": job["title"],
             "location": job["location"] or "", "url": job["url"]} for job in page["items"]]
    # Not in score order, so the score cannot sway your answer.
    return sorted(rows, key=lambda row: (row["company"].lower(), row["title"].lower()))


def main() -> None:
    rows = merge(read_labels(), listed_jobs())
    LABELS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LABELS_FILE.open("w", encoding="utf-8-sig", newline="") as handle:  # -sig so Excel reads it correctly
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    empty = sum(not row.get("label", "").strip() for row in rows)
    print(f"{LABELS_FILE}: {len(rows)} jobs, {empty} without a label. Type apply, stretch or no in the label column.")


if __name__ == "__main__":
    main()
