"""The whole JobPilot workflow, start to finish, in one test (temporary database, made-up data, no network).

    a company posts jobs  ->  they are found and listed (only the one you are eligible for)  ->  you track it
    ->  a tailored resume is made from your confirmed evidence  ->  you apply on the company site yourself
    ->  the confirmation email marks it Applied  ->  an interview email  ->  a rejection email

Nothing here sends or submits anything. Each step is also tested in detail elsewhere; this test proves they
still work together through the real application and the real database layer.
"""
from __future__ import annotations

import base64
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

_TEMP_DIR = tempfile.TemporaryDirectory(prefix="jobpilot_e2e_")
_ROOT = Path(_TEMP_DIR.name)
os.environ["JOBPILOT_DATABASE_PATH"] = str(_ROOT / "e2e.db")
os.environ["JOBPILOT_GMAIL_TOKEN_PATH"] = str(_ROOT / "tokens" / "gmail_token.json")
os.environ["JOBPILOT_GOOGLE_CLIENT_SECRETS"] = str(_ROOT / "missing_google_client.json")
os.environ.pop("JOBPILOT_API_TOKEN", None)

from fastapi.testclient import TestClient  # noqa: E402
from pypdf import PdfReader  # noqa: E402

from app.api import main as api_main  # noqa: E402
from app.applications import tracker  # noqa: E402
from app.db.database import Base, engine  # noqa: E402
from app.email import gmail_integration  # noqa: E402
from app.resume.evidence_store import MasterResumeEvidenceStore  # noqa: E402
from scripts import sync_target_companies as sync  # noqa: E402
from scripts.test_resume_parser_layouts import SAMPLE  # noqa: E402

COMPANY = {
    "id": "acme", "name": "Acme", "website": "https://acme.example", "careers_url": "https://acme.example/careers",
    "integration": {"provider": "lever", "status": "active", "verified": True, "settings": {"site": "acme"}},
}
EARLY_JOB = (
    "Minimum qualifications: 1 year of experience building backend services. You will build services with Node.js, "
    "Kafka and Redis, write tests, and work with a friendly team on cloud systems every day."
)
SENIOR_JOB = "Minimum qualifications: 7 years of experience leading backend teams and designing large distributed systems."


class FakeCollector:
    def __init__(self, jobs):
        self.jobs = jobs

    def collect(self):
        return [dict(job) for job in self.jobs]


def posting(key: str, title: str, description: str) -> dict:
    return {"external_id": key, "title": title, "url": f"https://acme.example/jobs/{key}", "source": "lever:acme",
            "location": ["Bengaluru, India"], "description": description}


class _Request:
    def __init__(self, result):
        self.result = result

    def execute(self, **kwargs):
        return self.result


class _Messages:
    def __init__(self, message):
        self.message = message

    def list(self, **kwargs):
        return _Request({"messages": [{"id": self.message["id"], "threadId": self.message["threadId"]}]})

    def get(self, **kwargs):
        return _Request(self.message)


class _Service:
    def __init__(self, message):
        self._messages = _Messages(message)

    def users(self):
        return self

    def messages(self):
        return self._messages


def email(message_id: str, subject: str, body: str) -> dict:
    encoded = base64.urlsafe_b64encode(body.encode("utf-8")).decode("ascii").rstrip("=")
    return {
        "id": message_id, "threadId": "thread-" + message_id, "snippet": body[:200],
        "internalDate": str(int(datetime.now(timezone.utc).timestamp() * 1000)),
        "payload": {"mimeType": "text/plain", "body": {"data": encoded},
                    "headers": [{"name": "From", "value": "Acme Recruiting <recruiting@acme.example>"}, {"name": "Subject", "value": subject}]},
    }


class EndToEndWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        Base.metadata.create_all(bind=engine)
        cls.client = TestClient(api_main.app)
        # Your confirmed evidence: a made-up resume, every record confirmed.
        resume = _ROOT / "resume.txt"
        resume.write_text(SAMPLE, encoding="utf-8")
        cls.store_path = _ROOT / "store.json"
        store = MasterResumeEvidenceStore(cls.store_path)
        store.build_from_file(resume)
        for item in store.load()["evidence"]:
            store.set_verified(item["evidence_id"], True, "test")
        cls.patches = [
            patch.object(api_main, "EVIDENCE_STORE_PATH", cls.store_path),
            patch.object(api_main, "GENERATED_RESUMES_DIR", _ROOT / "resumes"),
            patch.object(tracker, "GENERATED_RESUMES_DIR", _ROOT / "resumes"),
        ]
        for item in cls.patches:
            item.start()

    @classmethod
    def tearDownClass(cls) -> None:
        for item in cls.patches:
            item.stop()
        cls.client.close()

    def _find_jobs(self) -> None:
        original = sync._build_collector
        sync._build_collector = lambda company, **kwargs: FakeCollector([
            posting("be1", "Backend Engineer", EARLY_JOB), posting("lead1", "Staff Backend Engineer", SENIOR_JOB)])
        try:
            result = sync.sync_company(COMPANY, dry_run=False, maximum_required_years=2.0)
        finally:
            sync._build_collector = original
        self.assertEqual(result.inserted, 1, f"only the job you are eligible for is stored: {result}")

    def _mail(self, message: dict) -> dict:
        with patch.object(gmail_integration, "_gmail_service", return_value=_Service(message)):
            response = self.client.post("/api/email/sync", json={"days_back": 30, "max_messages": 10})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_the_whole_workflow(self) -> None:
        # 1. Jobs are found, and the one asking for 7 years never reaches you.
        self._find_jobs()
        listed = self.client.get("/api/jobs", params={"location": "India", "limit": 50}).json()["items"]
        self.assertEqual([job["title"] for job in listed], ["Backend Engineer"], "the list shows only the eligible job")
        job = listed[0]
        self.assertTrue(job["match"]["score"] > 0 and job["match"]["recommendation"], "it carries an honest match")

        # 2. You track it.
        tracked = self.client.post("/api/applications", json={"job_id": job["id"]})
        self.assertEqual(tracked.status_code, 201, tracked.text)
        application_id = tracked.json()["id"]
        self.assertEqual(tracked.json()["status"], "saved")

        # 3. A tailored resume is made from confirmed evidence only, and it passes its own checks.
        made = self.client.post("/api/resumes/generate", json={
            "job_title": job["title"], "job_description": EARLY_JOB, "job_id": job["id"],
            "required_skills": ["Node.js", "Kafka"], "preferred_skills": ["Redis"]})
        self.assertEqual(made.status_code, 201, made.text)
        resume = made.json()
        self.assertTrue(resume["fabrication_check"]["ok"], "every line is backed by your evidence")
        self.assertGreaterEqual(resume["evaluation"]["overall"]["score"], 85, "it clears the 85 ATS target")
        pdf = _ROOT / "resumes" / resume["pdf_filename"]
        self.assertEqual(len(PdfReader(str(pdf)).pages), 1, "one page")
        text = PdfReader(str(pdf)).pages[0].extract_text()
        self.assertIn("Kafka", text, "the job's skill is on it because the evidence has it")

        # 4. You check it and mark it ready (the extension would fill the form; you upload and submit yourself).
        ready = self.client.patch(f"/api/applications/{application_id}", json={
            "status": "ready_to_apply", "resume_filename": resume["pdf_filename"], "job_reviewed": True,
            "eligibility_confirmed": True, "resume_reviewed": True, "application_details_reviewed": True})
        self.assertEqual(ready.status_code, 200, ready.text)
        self.assertTrue(self.client.get(f"/api/applications/{application_id}/readiness").json()["ready"], "nothing blocks it")

        # 5. The company's confirmation email marks it Applied by itself.
        result = self._mail(email("m1", "We received your application",
                                  "Thank you. We have received your application for the Backend Engineer role at Acme."))
        self.assertEqual(result["auto_applied"], 1, result)
        application = self.client.get(f"/api/applications/{application_id}").json()
        self.assertEqual(application["status"], "applied")
        self.assertTrue(application["applied_at"], "the date comes from the email")

        # 6. An interview invitation moves it forward, and a later rejection closes it.
        self._mail(email("m2", "Interview invitation: Backend Engineer at Acme",
                         "We would like to invite you to interview for the Backend Engineer role at Acme. Please choose a time."))
        self.assertEqual(self.client.get(f"/api/applications/{application_id}").json()["status"], "interview")
        self._mail(email("m3", "Your application to Acme",
                         "Thank you for interviewing. After careful consideration, we have decided not to move forward with "
                         "your application for the Backend Engineer role at Acme."))
        final = self.client.get(f"/api/applications/{application_id}").json()
        self.assertEqual(final["status"], "rejected")
        steps = [item["to_status"] for item in self.client.get(f"/api/applications/{application_id}/history").json()["items"]]
        self.assertEqual(steps, ["saved", "ready_to_apply", "applied", "interview", "rejected"], "the whole story is kept, in order")


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(EndToEndWorkflow))
    raise SystemExit(0 if result.wasSuccessful() else 1)
