"""Build a self-contained DEMO of JobPilot: invented companies, jobs and a made-up resume, in their own folder.

    python -m scripts.seed_demo            # creates data/demo/ (does nothing if it already exists)
    python -m scripts.seed_demo --reset    # throws the demo away and builds it again

Nothing here touches your real database or your real resume: the demo has its own database file and its own
data folder, and `Start JobPilot Demo.bat` points the app at them. Every company, job, person and number below is
invented. It exists so anyone (a recruiter, a friend, you with a screenshot tool) can see the whole workflow
without any personal data.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEMO_DIR = Path(os.getenv("JOBPILOT_DEMO_DIR") or PROJECT_ROOT / "data" / "demo")  # the override lets the test build it in a temp folder
DEMO_DB = DEMO_DIR / "jobpilot_demo.db"
DEMO_USER_DATA = DEMO_DIR / "user_data"

# The demo must never fall back to your real files, whatever the caller's environment says.
os.environ["JOBPILOT_DATABASE_PATH"] = str(DEMO_DB)
os.environ["JOBPILOT_USER_DATA_DIR"] = str(DEMO_USER_DATA)
os.environ["JOBPILOT_DEMO"] = "1"
sys.path.insert(0, str(PROJECT_ROOT))

EARLY = (
    "Minimum qualifications: Bachelor's degree in Computer Science or equivalent practical experience. "
    "1 year of experience building software in {stack}. Experience with data structures and algorithms.\n"
    "Preferred qualifications: Experience with {extra}.\n"
    "Responsibilities: {work}"
)
SENIOR = "Minimum qualifications: 6+ years of experience designing large distributed systems and leading engineering teams."
UNSTATED = "You will build and run backend services with a friendly team. We value curiosity, ownership and clear writing."

# (company, website provider key, jobs: (id, title, location, description))
COMPANIES = [
    ("Northwind Labs", "northwind", [
        ("nw1", "Software Engineer, Backend", "Bengaluru, India", EARLY.format(stack="Java or Python", extra="Kafka and Redis", work="Build and operate order-routing services used by thousands of merchants.")),
        ("nw2", "Staff Software Engineer, Platform", "Bengaluru, India", SENIOR),
    ]),
    ("Helio Systems", "helio", [
        ("he1", "Software Engineer I, Full Stack", "Hyderabad, India", EARLY.format(stack="JavaScript, React and Node.js", extra="TypeScript and GraphQL", work="Ship customer-facing dashboards end to end, from the database to the browser.")),
        ("he2", "Backend Engineer", "Hyderabad, India", UNSTATED),
    ]),
    ("Lumen Payments", "lumen", [
        ("lu1", "Software Development Engineer", "Pune, India", EARLY.format(stack="Java", extra="payments or fintech systems", work="Own reconciliation services that move money safely between banks.")),
        ("lu2", "Security Engineer", "Pune, India", "Minimum qualifications: 1 year of experience in application security and penetration testing. Bachelor's degree."),
    ]),
    ("Orbit Cloud", "orbit", [
        ("or1", "Software Engineer, Infrastructure", "Bengaluru, India", EARLY.format(stack="Python or Go", extra="Kubernetes and Terraform", work="Automate how engineers deploy and observe services across regions.")),
        ("or2", "Site Reliability Engineer", "Remote, India", EARLY.format(stack="Linux and Python", extra="Prometheus and incident response", work="Keep the platform fast and reliable, and learn from every incident.")),
    ]),
    ("Kite Analytics", "kite", [
        ("ki1", "Data Engineer", "Chennai, India", EARLY.format(stack="Python and SQL", extra="Spark and Airflow", work="Build the pipelines behind our analytics product.")),
        ("ki2", "Software Engineer, Mobile (Japan market)", "Chennai, India", "Minimum qualifications: 1 year of experience with Kotlin. Business fluency in Japanese is required."),
    ]),
    ("Quanta Mobility", "quanta", [
        ("qu1", "Associate Software Engineer", "Bengaluru, India", EARLY.format(stack="Java or C++", extra="embedded or real-time systems", work="Write the services that match riders with vehicles in under a second.")),
        ("qu2", "Software Engineer, Frontend", "Remote, India", EARLY.format(stack="React", extra="accessibility and performance work", work="Make the rider and driver apps feel instant.")),
    ]),
]

# (job external id, final status, days ago applied or None). Applied ones older than 10 days show the follow-up reminder.
APPLICATIONS = [
    ("nw1", "applied", 14), ("lu1", "interview", 20), ("he1", "assessment", 9), ("or1", "rejected", 25),
    ("qu2", "ready_to_apply", None), ("ki1", "saved", None),
]


def build() -> None:
    from fastapi.testclient import TestClient

    from app.api import main as api_main
    from app.db.database import Base, SessionLocal, engine
    from app.db.models import Job
    from app.resume.evidence_store import MasterResumeEvidenceStore
    from scripts import sync_target_companies as sync
    from scripts.test_resume_parser_layouts import SAMPLE

    Base.metadata.create_all(bind=engine)

    # Jobs, through the real sync so the demo shows the real eligibility and review rules at work.
    original = sync._build_collector
    try:
        for name, key, jobs in COMPANIES:
            company = {"id": key, "name": name, "website": f"https://{key}.example", "careers_url": f"https://{key}.example/careers",
                       "integration": {"provider": "lever", "status": "active", "verified": True, "settings": {"site": key}}}
            postings = [{"external_id": ext, "title": title, "url": f"https://{key}.example/jobs/{ext}", "source": f"lever:{key}",
                         "location": [place], "description": text} for ext, title, place, text in jobs]

            class Fake:
                def __init__(self, items):
                    self.items = items

                def collect(self):
                    return [dict(item) for item in self.items]

            sync._build_collector = lambda c, items=postings, **kwargs: Fake(items)
            sync.sync_company(company, dry_run=False, maximum_required_years=2.0)
    finally:
        sync._build_collector = original

    # A made-up resume, with most statements confirmed and two left waiting so the Resume screen has something to do.
    DEMO_USER_DATA.mkdir(parents=True, exist_ok=True)
    resume_dir = DEMO_USER_DATA / "master_resume"
    resume_dir.mkdir(parents=True, exist_ok=True)
    resume = resume_dir / "Jane_Example_Resume.txt"
    resume.write_text(SAMPLE, encoding="utf-8")
    store = MasterResumeEvidenceStore(resume_dir / "master_resume_evidence.json")
    store.build_from_file(resume)
    records = store.load()["evidence"]
    for index, item in enumerate(records):
        if index < len(records) - 2:
            store.set_verified(item["evidence_id"], True, "demo")

    # Applications at different stages, with believable dates.
    client = TestClient(api_main.app)
    # Without this the match scores would use the built-in profile instead of the demo resume.
    imported = client.post("/api/applications/candidate-profile/import-master-resume", json={"filename": resume.name})
    if imported.status_code != 200:
        raise RuntimeError(f"The demo resume could not be imported as the profile: {imported.text}")
    session = SessionLocal()
    try:
        ids = {job.external_id: job.id for job in session.query(Job).all()}
    finally:
        session.close()
    now = datetime.utcnow()
    for external, status, days in APPLICATIONS:
        created = client.post("/api/applications", json={"job_id": ids[external]})
        application_id = created.json()["id"]
        if status in ("saved",):
            continue
        if status == "ready_to_apply":
            # Needs a real generated file to be "ready"; a demo keeps it as preparing instead.
            client.patch(f"/api/applications/{application_id}", json={"status": "preparing"})
            continue
        client.patch(f"/api/applications/{application_id}", json={"status": "applied"})
        if status != "applied":
            client.patch(f"/api/applications/{application_id}", json={"status": status})
        stamp = (now - timedelta(days=days or 0)).replace(microsecond=0).isoformat()
        with sqlite3.connect(DEMO_DB) as connection:
            connection.execute("UPDATE applications SET applied_at = ?, updated_at = ? WHERE id = ?", (stamp, stamp, application_id))
            connection.execute("UPDATE application_status_history SET changed_at = ? WHERE application_id = ? AND to_status = 'applied'", (stamp, application_id))
    client.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Create the invented JobPilot demo (separate database and data folder).")
    parser.add_argument("--reset", action="store_true", help="Delete the demo and build it again.")
    args = parser.parse_args()
    if args.reset and DEMO_DIR.exists():
        shutil.rmtree(DEMO_DIR)
    if DEMO_DB.exists():
        print(f"The demo already exists at {DEMO_DIR}. Use --reset to rebuild it.")
        return 0
    DEMO_DIR.mkdir(parents=True, exist_ok=True)
    build()
    print(f"Demo built at {DEMO_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
