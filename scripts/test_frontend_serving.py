"""The API serves the built web page, so JobPilot is one program at one address (temporary files, no network)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_TEMP_DIR = tempfile.TemporaryDirectory()
os.environ["JOBPILOT_DATABASE_PATH"] = str(Path(_TEMP_DIR.name) / "serving.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.api import main as api_main  # noqa: E402
from app.db.database import Base, engine  # noqa: E402


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def test_page_files_and_api_share_one_address() -> None:
    Base.metadata.create_all(bind=engine)
    dist = Path(_TEMP_DIR.name) / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>JobPilot page</title>", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (Path(_TEMP_DIR.name) / "secret.txt").write_text("not for the web", encoding="utf-8")
    original = api_main.FRONTEND_DIST
    api_main.FRONTEND_DIST = dist
    try:
        client = TestClient(api_main.app)
        page = client.get("/", headers={"Accept": "text/html,application/xhtml+xml"})
        check(page.status_code == 200 and "JobPilot page" in page.text, "a browser gets the page")
        described = client.get("/")
        check(described.json().get("application") == "JobPilot", "a program asking for data still gets the API description")
        check(client.get("/favicon.svg").status_code == 200, "top-level page files are served")
        for path in ("/secret.txt", "/nothing-here", "/..%2Fsecret.txt", "/%2e%2e%5csecret.txt"):
            check(client.get(path).status_code == 404, f"{path} is not served")
        check(client.get("/api/health").json().get("status") == "ok", "the API is unaffected")
        check(client.get("/api/does-not-exist").status_code == 404, "unknown API addresses stay 404")
    finally:
        api_main.FRONTEND_DIST = original

    api_main.FRONTEND_DIST = Path(_TEMP_DIR.name) / "no-build-yet"
    try:
        check(TestClient(api_main.app).get("/", headers={"Accept": "text/html"}).json().get("status") == "running",
              "without a built page the root describes the API")
    finally:
        api_main.FRONTEND_DIST = original


def test_the_page_loads_fast_compressed_and_kept_by_the_browser() -> None:
    """Lighthouse found the page uncompressed and re-downloaded on every visit (performance 47); keep it fixed."""
    from fastapi import FastAPI

    Base.metadata.create_all(bind=engine)
    dist = Path(_TEMP_DIR.name) / "dist2"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>JobPilot page</title>", encoding="utf-8")
    (dist / "assets" / "index-abc123.js").write_text("console.log('x');" * 200, encoding="utf-8")
    original = api_main.FRONTEND_DIST
    api_main.FRONTEND_DIST = dist
    try:
        client = TestClient(api_main.app)
        page = client.get("/", headers={"Accept": "text/html"})
        check(page.headers.get("cache-control") == "no-cache", f"the page itself is always rechecked: {page.headers.get('cache-control')}")
        big = client.get("/openapi.json", headers={"Accept-Encoding": "gzip"})
        check(big.headers.get("content-encoding") == "gzip", "larger answers are compressed")
        mini = FastAPI()
        mini.mount("/assets", api_main._LongCachedFiles(directory=dist / "assets"))
        asset = TestClient(mini).get("/assets/index-abc123.js")
        check(asset.status_code == 200 and "immutable" in asset.headers.get("cache-control", ""), "fingerprinted files are kept by the browser")
        check(TestClient(mini).get("/assets/missing.js").headers.get("cache-control", "") == "", "a missing file is never cached")
    finally:
        api_main.FRONTEND_DIST = original


TESTS = [
    ("The API serves the built page at one address", test_page_files_and_api_share_one_address),
    ("The page loads compressed and is kept by the browser", test_the_page_loads_fast_compressed_and_kept_by_the_browser),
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
