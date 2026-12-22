"""Jobs saved with a timezone on their times must not break the job list (temporary database, no network)."""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

_TEMP_DIR = tempfile.TemporaryDirectory()
DATABASE = Path(_TEMP_DIR.name) / "dates.db"
os.environ["JOBPILOT_DATABASE_PATH"] = str(DATABASE)

from fastapi.testclient import TestClient  # noqa: E402

from app.api import main as api_main  # noqa: E402
from app.db import job_repository  # noqa: E402
from app.db.database import Base, engine  # noqa: E402


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def add_job(connection: sqlite3.Connection, key: str, stamp: str) -> None:
    connection.execute("INSERT OR IGNORE INTO companies (id, name, created_at) VALUES (1, 'Acme', ?)", (stamp,))
    connection.execute(
        "INSERT INTO jobs (company_id, external_id, title, location, url, description, source, first_seen_at, last_seen_at, is_active, created_at) "
        "VALUES (1, ?, 'Software Engineer', 'Bengaluru, India', ?, 'Minimum qualifications: 1 year of experience.', 'greenhouse:acme', ?, ?, 1, ?)",
        (key, f"https://acme.example/{key}", stamp, stamp, stamp))
    connection.commit()


def test_a_job_time_with_a_timezone_does_not_break_the_list() -> None:
    Base.metadata.create_all(bind=engine)
    client = TestClient(api_main.app)
    check(client.get("/api/health").status_code == 200, "the app answers")
    connection = sqlite3.connect(DATABASE)
    try:
        add_job(connection, "plain", "2026-12-18T10:00:00")
        add_job(connection, "zoned", "2026-12-18T10:00:00+00:00")  # what jobs made from an email used to be saved with
    finally:
        connection.close()
    answer = client.get("/api/jobs", params={"career_level": "all", "limit": 50})
    check(answer.status_code == 200, f"the list survives: {answer.status_code} {answer.text[:150]}")
    check(len(answer.json()["items"]) == 2, "and shows both jobs")


def test_old_rows_are_repaired_once_per_start() -> None:
    connection = sqlite3.connect(DATABASE)
    try:
        check(connection.execute("SELECT COUNT(*) FROM jobs WHERE first_seen_at LIKE '%+00:00'").fetchone()[0] == 1, "one zoned row to repair")
    finally:
        connection.close()
    job_repository._dates_repaired.discard(id(engine))
    job_repository.ensure_support_tables(engine)
    connection = sqlite3.connect(DATABASE)
    try:
        check(connection.execute("SELECT COUNT(*) FROM jobs WHERE first_seen_at LIKE '%+00:00' OR created_at LIKE '%+00:00'").fetchone()[0] == 0,
              "the timezone is stripped (the times were already UTC)")
        check(connection.execute("SELECT first_seen_at FROM jobs WHERE external_id = 'zoned'").fetchone()[0] == "2026-12-18T10:00:00", "the time itself is kept")
    finally:
        connection.close()


def test_jobs_made_from_an_email_use_plain_times() -> None:
    from app.email import untracked

    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("CREATE TABLE IF NOT EXISTS applications (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL, status TEXT NOT NULL, "
                           "applied_at TEXT, notes TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
        untracked.ensure_table(connection)
        connection.execute("INSERT INTO email_application_suggestions (gmail_message_id, company_guess, title_guess, subject, sender, received_at, created_at) "
                           "VALUES ('m1', 'Newco', 'Platform Engineer', 's', 'x', '2026-12-01T10:00:00+00:00', '2026-12-01T10:00:00+00:00')")
        connection.commit()
        check(untracked.auto_track(connection) == 1, "one application added")
        row = connection.execute("SELECT first_seen_at, last_seen_at, created_at FROM jobs WHERE source = 'email_application'").fetchone()
        check(all("+" not in value and not value.endswith("Z") for value in tuple(row)), f"plain UTC times: {tuple(row)}")
    finally:
        connection.close()


def test_company_counts_follow_the_same_recent_rule_as_the_list() -> None:
    """Regression: "Stripe: 1 job, 4 to review" was shown above an empty list, because the counts included jobs the
    list hides for not having been seen in over two weeks."""
    connection = sqlite3.connect(DATABASE)
    try:
        connection.execute("INSERT INTO companies (id, name, created_at) VALUES (99, 'OldCo', '2026-11-01T00:00:00')")
        for n in range(26):  # enough recent jobs for "the latest update" to be recognised
            add_job(connection, f"recent-{n}", "2026-12-20T10:00:00")
        connection.execute(
            "INSERT INTO jobs (company_id, external_id, title, location, url, description, source, first_seen_at, last_seen_at, is_active, created_at) "
            "VALUES (99, 'old', 'Software Engineer', 'Pune, India', 'https://old.example/1', 'Build things.', 'greenhouse:oldco', "
            "'2026-11-01T10:00:00', '2026-11-01T10:00:00', 1, '2026-11-01T10:00:00')")
        old_id = connection.execute("SELECT id FROM jobs WHERE external_id = 'old'").fetchone()[0]
        connection.execute("CREATE TABLE IF NOT EXISTS job_reviews (job_id INTEGER PRIMARY KEY, status TEXT NOT NULL, flags TEXT, created_at TEXT, decided_at TEXT)")
        connection.execute("INSERT OR REPLACE INTO job_reviews (job_id, status, flags, created_at) VALUES (?, 'pending', '', '2026-11-01T10:00:00')", (old_id,))
        connection.commit()
    finally:
        connection.close()
    client = TestClient(api_main.app)
    items = {item["name"]: item for item in client.get("/api/companies/coverage").json()["items"]}
    check(items.get("OldCo", {"review": 0, "shown": 0})["review"] == 0 and items.get("OldCo", {"shown": 0})["shown"] == 0,
          f"a stale job is not counted: {items.get('OldCo')}")
    check(items["Acme"]["shown"] >= 26, f"recent jobs still are: {items['Acme']['shown']}")


TESTS = [
    ("A job time with a timezone does not break the list", test_a_job_time_with_a_timezone_does_not_break_the_list),
    ("Old rows with a timezone are repaired", test_old_rows_are_repaired_once_per_start),
    ("Jobs made from an email use plain times", test_jobs_made_from_an_email_use_plain_times),
    ("Company counts follow the same recent rule as the list", test_company_counts_follow_the_same_recent_rule_as_the_list),
]


def main() -> int:
    failed = 0
    for name, test in TESTS:
        try:
            test()
            print(f"PASS - {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL - {name}: {type(exc).__name__}: {exc}")
    engine.dispose()
    api_main.engine.dispose()
    _TEMP_DIR.cleanup()
    print(f"\nUnit tests: {len(TESTS) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
