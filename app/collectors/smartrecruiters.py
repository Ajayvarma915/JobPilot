from __future__ import annotations

from datetime import datetime
from html import unescape
from typing import Any
from urllib.parse import quote

import requests

from app.collectors.http_retry import with_retries
from bs4 import BeautifulSoup

from app.collectors.base import JobCollector


class SmartRecruitersCollector(JobCollector):
    """Collect public postings from the SmartRecruiters Posting API."""

    API_ROOT = "https://api.smartrecruiters.com/v1/companies"

    def __init__(
        self,
        company_identifier: str,
        company_name: str,
        *,
        website: str | None = None,
        careers_url: str | None = None,
        page_size: int = 100,
        max_pages: int = 20,
        timeout: int = 30,
        fetch_details: bool = False,
        max_detail_fetch: int = 300,
    ) -> None:
        self.company_identifier = company_identifier.strip()
        self.company_name = company_name.strip()
        if not self.company_identifier or not self.company_name:
            raise ValueError("SmartRecruiters company_identifier and company_name are required.")
        if page_size < 1 or page_size > 100:
            raise ValueError("SmartRecruiters page_size must be between 1 and 100.")
        if max_pages < 1:
            raise ValueError("SmartRecruiters max_pages must be positive.")
        self.website = website
        self.careers_url = careers_url
        self.page_size = page_size
        self.max_pages = max_pages
        self.timeout = timeout
        self.fetch_details = fetch_details
        self.max_detail_fetch = max(0, int(max_detail_fetch))
        # external_id -> description already stored; set by the sync in FAST mode.
        self.known_descriptions: dict[str, str] = {}
        self.source = f"smartrecruiters:{self.company_identifier.casefold()}"
        self.session = with_retries(requests.Session())
        self.session.headers.update({
            "Accept": "application/json",
            "User-Agent": "JobPilot/1.0 (personal job discovery)",
        })

    def collect(self) -> list[dict[str, Any]]:
        base = f"{self.API_ROOT}/{quote(self.company_identifier, safe='')}/postings"
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        offset = 0
        for _ in range(self.max_pages):
            response = self.session.get(
                base,
                params={"limit": self.page_size, "offset": offset, "country": "in"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError(f"Unexpected SmartRecruiters response for '{self.company_identifier}'.")
            content = payload.get("content") or []
            if not isinstance(content, list):
                raise ValueError("SmartRecruiters response 'content' must be a list.")
            for raw in content:
                if not isinstance(raw, dict):
                    continue
                job = self._normalise(raw)
                if job is None or job["external_id"] in seen:
                    continue
                seen.add(job["external_id"])
                results.append(job)
            total = payload.get("totalFound")
            offset += self.page_size
            # A short page is only the end when the feed gave no total (see oracle_hcm.py).
            last = offset >= total if isinstance(total, int) else len(content) < self.page_size
            if not content or last:
                break
        if self.fetch_details:
            self._enrich_descriptions(results)
        return results

    def _enrich_descriptions(self, jobs: list[dict[str, Any]]) -> None:
        """The list endpoint carries no job ad; fetch each posting once for its description."""
        base = f"{self.API_ROOT}/{quote(self.company_identifier, safe='')}/postings"
        fetched = 0
        for job in jobs:
            if job.get("description"):
                job["_jobpilot_detail_fetch_status"] = "not_needed"
                continue
            reused = self.known_descriptions.get(job["external_id"])
            if reused:
                job["description"] = reused
                job["_jobpilot_detail_fetch_status"] = "reused"
                continue
            if fetched >= self.max_detail_fetch:
                job["_jobpilot_detail_fetch_status"] = "not_requested"
                continue
            fetched += 1
            try:
                response = self.session.get(f"{base}/{quote(job['external_id'], safe='')}", timeout=self.timeout)
                response.raise_for_status()
                detail = response.json()
            except Exception:  # noqa: BLE001 - one bad posting must not fail the whole source
                job["_jobpilot_detail_fetch_status"] = "failed"
                continue
            description = self._extract_description(detail if isinstance(detail, dict) else {})
            job["description"] = description
            job["_jobpilot_detail_fetch_status"] = "fetched" if description else "fetched_without_description"

    def _normalise(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        external_id = str(raw.get("id") or "").strip()
        title = str(raw.get("name") or "").strip()
        if not external_id or not title:
            return None
        # "ref" in the list is the posting's data (JSON) address. This is the page a person can open and apply from.
        url = f"https://jobs.smartrecruiters.com/{quote(self.company_identifier, safe='')}/{quote(external_id, safe='')}"

        location_data = raw.get("location") if isinstance(raw.get("location"), dict) else {}
        location = str(location_data.get("fullLocation") or "").strip()
        if not location:
            parts = [location_data.get(k) for k in ("city", "region", "country")]
            location = ", ".join(str(v).strip() for v in parts if v)
        employment = raw.get("typeOfEmployment")
        if isinstance(employment, dict):
            employment = employment.get("label") or employment.get("name")
        department = raw.get("department")
        if isinstance(department, dict):
            department = department.get("label") or department.get("name")

        return {
            "external_id": external_id,
            "company": self.company_name,
            "title": title,
            "location": [location] if location else [],
            "url": url,
            "description": self._extract_description(raw),
            "experience_level": None,
            "employment_type": str(employment).strip() if employment else None,
            "posted_at": self._parse_date(raw.get("releasedDate") or raw.get("createdOn")),
            "source": self.source,
            "department": str(department).strip() if department else None,
        }

    @classmethod
    def _extract_description(cls, raw: dict[str, Any]) -> str:
        job_ad = raw.get("jobAd") if isinstance(raw.get("jobAd"), dict) else {}
        raw_sections = job_ad.get("sections")
        if isinstance(raw_sections, dict):
            # Live shape: {"qualifications": {...}, "jobDescription": {...}, ...}. Qualifications first so
            # the experience parser sees them; the company boilerplate goes last.
            order = ("qualifications", "jobDescription", "additionalInformation", "companyDescription")
            sections = [raw_sections[key] for key in order if isinstance(raw_sections.get(key), dict)]
            sections += [v for k, v in raw_sections.items() if k not in order and isinstance(v, dict)]
        elif isinstance(raw_sections, list):
            sections = raw_sections
        else:
            sections = []
        chunks: list[str] = []
        for section in sections:
            if not isinstance(section, dict):
                continue
            heading = str(section.get("title") or "").strip()
            text = str(section.get("text") or "").strip()
            if heading:
                chunks.append(heading)
            if text:
                chunks.append(cls._html_to_text(text))
        return "\n".join(chunks).strip()

    @staticmethod
    def _parse_date(value: Any) -> datetime | None:
        if not value:
            return None
        try:
            text = str(value).strip().replace("Z", "+00:00")
            parsed = datetime.fromisoformat(text)
            return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed
        except ValueError:
            return None

    @staticmethod
    def _html_to_text(value: str) -> str:
        soup = BeautifulSoup(unescape(value), "html.parser")
        for node in soup(["script", "style"]):
            node.decompose()
        return "\n".join(
            " ".join(line.split())
            for line in soup.get_text("\n").splitlines()
            if line.strip()
        )
