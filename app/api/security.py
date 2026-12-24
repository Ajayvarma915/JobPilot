"""Keeps other web pages away from the local API.

The API answers on this computer without a password, so the browser is the attack path:

* A hostile site can point its own domain name at 127.0.0.1 (DNS rebinding) and then read the API as if it
  were that site. Such a request carries the site's name in the Host header, so only known names are served.
* Any page can send a plain POST to http://127.0.0.1:8000 without being able to read the answer, which is
  still enough to disconnect Gmail or start a job update. Browsers put the sending page in the Origin header,
  so a request that changes something is accepted only from JobPilot's own page, the configured web
  addresses and browser extensions.

Programs that are not browsers (scripts, curl) send no Origin and are unaffected. A deployment behind its own
domain lists it in JOBPILOT_ALLOWED_HOSTS.
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

ALLOWED_HOSTS_ENV = "JOBPILOT_ALLOWED_HOSTS"
# "testserver" is the in-process test client. It has no domain ending, so no public website can use it.
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "testserver"})
READ_ONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_EXTENSION_SCHEMES = ("chrome-extension", "moz-extension")


def host_name(host_header: str) -> str:
    """The name in a Host header without its port, lower-cased."""
    try:
        return (urlsplit(f"//{host_header}").hostname or "").lower()
    except ValueError:
        return ""


def host_allowed(host_header: str) -> bool:
    extra = {item.strip().lower() for item in os.getenv(ALLOWED_HOSTS_ENV, "").split(",") if item.strip()}
    return host_name(host_header) in LOCAL_HOSTS | extra


def origin_allowed(origin: str | None, host_header: str, configured: list[str]) -> bool:
    """Whether a page at this origin may change data. No origin means the caller is not a web page."""
    if not origin:
        return True
    value = origin.strip().rstrip("/").lower()
    if value in {item.lower() for item in configured}:
        return True
    parts = urlsplit(value)
    if parts.scheme in _EXTENSION_SCHEMES:
        return True
    return parts.scheme in ("http", "https") and parts.netloc == host_header.strip().lower()
