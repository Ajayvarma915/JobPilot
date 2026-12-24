"""The 'Can I really apply?' endpoint and the demo seed, on temporary files with made-up jobs.

No network and none of your own data: the database, the resume folder and the demo folder are all temporary.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path

_TEMP_DIR = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # Windows keeps the database file open until exit
ROOT = Path(_TEMP_DIR.name)
DATABASE = ROOT / "apply_check_api.db"
os.environ["JOBPILOT_DATABASE_PATH"] = str(DATABASE)
os.environ["JOBPILOT_USER_DATA_DIR"] = str(ROOT / "user_data")  # no resume here, so no evidence

from fastapi.testclient import TestClient  # noqa: E402

from app.api.main import app  # noqa: E402
from app.db.database import Base, engine  # noqa: E402

STAMP = "2026-12-20T10:00:00"
JOBS = {
    "ok": ("Software Engineer, Backend", "Bengaluru, India", "Minimum qualifications: 1 year of experience building services in Python."),
    "senior": ("Software Engineer, Backend", "Bengaluru, India", "Minimum qualifications: 6 years of experience building services in Python."),
    "abroad": ("Software Engineer, Backend", "Tokyo, Japan", "Minimum qualifications: 1 year of experience. Business fluency in Japanese is required."),
}


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def seed() -> dict[str, int]:
    Base.metadata.create_all(bind=engine)
    ids: dict[str, int] = {}
    connection = sqlite3.connect(DATABASE)
    try:
        connection.execute("INSERT INTO companies (id, name, created_at) VALUES (1, 'Example Co', ?)", (STAMP,))
        for key, (title, location, description) in JOBS.items():
            cursor = connection.execute(
                "INSERT INTO jobs (company_id, external_id, title, location, url, description, source, first_seen_at, last_seen_at, is_active, created_at) "
                "VALUES (1, ?, ?, ?, ?, ?, 'test', ?, ?, 1, ?)",
                (key, title, location, f"https://careers.example/{key}", description, STAMP, STAMP, STAMP))
            ids[key] = int(cursor.lastrowid)
        connection.commit()
    finally:
        connection.close()
    return ids


def test_endpoint_shape_and_verdicts(client: TestClient, ids: dict[str, int]) -> None:
    ok = client.get(f"/api/jobs/{ids['ok']}/apply-check")
    check(ok.status_code == 200, ok.text)
    body = ok.json()
    check({"verdict", "headline", "your_years", "checks", "based_on_confirmed_statements"} <= set(body), f"fields: {sorted(body)}")
    check(body["verdict"] in {"good_fit", "stretch"}, f"a 1-year posting should not be ruled out: {body['verdict']}")
    check(body["your_years"] > 0, "your years should come from the start date")

    senior = client.get(f"/api/jobs/{ids['senior']}/apply-check").json()
    check(senior["verdict"] == "unlikely", f"6 years against 1.x must be unlikely: {senior['verdict']}")
    check(any(c["kind"] == "experience" and c["level"] == "block" for c in senior["checks"]), "the experience check should block")
    check(all("quote" in c for c in senior["checks"]), "every check carries a quote field")

    abroad = client.get(f"/api/jobs/{ids['abroad']}/apply-check").json()
    check(abroad["verdict"] == "unlikely", f"a Japanese-fluency job in Tokyo must be unlikely: {abroad['verdict']}")


def test_unknown_job_is_404(client: TestClient, ids: dict[str, int]) -> None:
    check(client.get("/api/jobs/999999/apply-check").status_code == 404, "an unknown job should be 404")


def test_demo_seed_builds_in_its_own_folder() -> None:
    import subprocess
    import sys

    demo = ROOT / "demo"
    env = {**os.environ, "JOBPILOT_DEMO_DIR": str(demo)}
    for name in ("JOBPILOT_DATABASE_PATH", "JOBPILOT_USER_DATA_DIR"):
        env.pop(name, None)
    result = subprocess.run([sys.executable, "-m", "scripts.seed_demo", "--reset"], env=env, capture_output=True, text=True, timeout=120)
    check(result.returncode == 0, f"seed failed: {result.stderr[-400:]}")
    database = demo / "jobpilot_demo.db"
    check(database.exists(), "the demo database should be in the temporary folder")
    connection = sqlite3.connect(database)
    try:
        jobs = connection.execute("SELECT COUNT(*) FROM jobs WHERE is_active = 1").fetchone()[0]
        companies = connection.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
        applications = connection.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
        statuses = {row[0] for row in connection.execute("SELECT status FROM applications")}
        profile = connection.execute("SELECT resume_facts_json FROM candidate_profile_vault WHERE id = 1").fetchone()
    finally:
        connection.close()
    check(jobs >= 8 and companies >= 5, f"unexpectedly small demo: {jobs} jobs, {companies} companies")
    check(applications == 6, f"the demo tracks 6 applications, found {applications}")
    check({"applied", "interview", "rejected"} <= statuses, f"stages missing: {statuses}")
    check(bool(profile and "Node.js" in profile[0]), "match scores must read the demo resume, not the built-in profile")


def main() -> int:
    ids = seed()
    passed = failed = 0
    with TestClient(app) as client:
        cases = [
            ("endpoint shape and verdicts", lambda: test_endpoint_shape_and_verdicts(client, ids)),
            ("unknown job is 404", lambda: test_unknown_job_is_404(client, ids)),
            ("demo seed builds in its own folder", test_demo_seed_builds_in_its_own_folder),
        ]
        for index, (name, test) in enumerate(cases, start=1):
            try:
                test()
                passed += 1
                print(f"Test {index}: PASS - {name}")
            except Exception as exc:
                failed += 1
                print(f"Test {index}: FAIL - {name}\n  {type(exc).__name__}: {exc}")
    engine.dispose()  # release the database file so the temporary folder can be removed on Windows
    print(f"\nUnit tests: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
