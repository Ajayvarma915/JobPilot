"""Other web pages must not be able to read or change the local API. Offline, empty temporary database.

Run: python -m scripts.test_web_protection
"""
from __future__ import annotations

import os
import socket
import tempfile
from pathlib import Path

_TEMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["JOBPILOT_DATABASE_PATH"] = str(Path(_TEMP.name) / "test.db")
os.environ["JOBPILOT_USER_DATA_DIR"] = _TEMP.name

from fastapi.testclient import TestClient  # noqa: E402

from app.api.main import app  # noqa: E402
from app.db.database import engine  # noqa: E402
from app.db.models import Base  # noqa: E402
from app.email import gmail_integration  # noqa: E402
from app.services import job_import  # noqa: E402

Base.metadata.create_all(engine)
client = TestClient(app, base_url="http://127.0.0.1:8000")


def check(value: bool, message: str) -> None:
    if not value:
        raise AssertionError(message)


def test_only_local_host_names_are_served() -> None:
    check(client.get("/api/health").status_code == 200, "the local address works")
    check(client.get("/api/health", headers={"Host": "localhost:8000"}).status_code == 200, "localhost works")
    for host in ("attacker.example", "127.0.0.1.attacker.example", "localhost.attacker.example:8000"):
        check(client.get("/api/health", headers={"Host": host}).status_code == 400, f"{host} must be refused")


def test_another_site_cannot_change_anything() -> None:
    for origin in ("https://attacker.example", "null", "http://127.0.0.1:9999"):
        response = client.post("/api/sync/start", headers={"Origin": origin})
        check(response.status_code == 403, f"{origin} must be refused, got {response.status_code}")


def test_own_page_extension_and_scripts_still_work() -> None:
    body = {"name": "Test Contact", "kind": "other"}
    for headers in ({}, {"Origin": "http://127.0.0.1:8000"}, {"Origin": "http://localhost:5173"},
                    {"Origin": "chrome-extension://abcdefghijklmnop"}):
        status = client.post("/api/jobs/999999/verify-open", headers=headers).status_code
        check(status == 404, f"{headers} should reach the handler, got {status}")
    check(client.get("/api/health", headers={"Origin": "https://attacker.example"}).headers.get("access-control-allow-origin") is None,
          "another site must not be allowed to read")


def test_a_redirect_cannot_reach_this_computer() -> None:
    class Redirect:
        status_code = 302
        headers = {"Location": "https://127.0.0.1/private"}

    seen: list[str] = []

    def get(url, **kwargs):
        check(kwargs.get("allow_redirects") is False, "redirects are followed by hand")
        seen.append(url)
        return Redirect()

    original = socket.getaddrinfo
    socket.getaddrinfo = lambda host, *a, **k: [(2, 1, 6, "", ("127.0.0.1" if host == "127.0.0.1" else "93.184.215.14", 443))]
    try:
        try:
            job_import.fetch_job("https://careers.example.com/jobs/1", get=get)
        except job_import.ImportError_ as exc:
            check("not a public" in str(exc), str(exc))
        else:
            raise AssertionError("a redirect to this computer must be refused")
    finally:
        socket.getaddrinfo = original
    check(seen == ["https://careers.example.com/jobs/1"], f"the private address must never be requested: {seen}")


def test_demo_cannot_touch_your_gmail_or_fetch_jobs() -> None:
    os.environ["JOBPILOT_DEMO"] = "1"
    try:
        for path in (gmail_integration._token_path(), gmail_integration._client_secrets_path()):
            check(Path(_TEMP.name) in path.parents, f"the demo must use its own folder, not {path}")
        check(client.post("/api/sync/start").status_code == 409, "the demo must not fetch real jobs")
    finally:
        del os.environ["JOBPILOT_DEMO"]


def main() -> None:
    tests = [value for name, value in globals().items() if name.startswith("test_")]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"{len(tests)} passed")
    engine.dispose()


if __name__ == "__main__":
    main()
