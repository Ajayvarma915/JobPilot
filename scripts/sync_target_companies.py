from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from app.collectors.google_careers import GoogleCareersCollector
from app.collectors.greenhouse import GreenhouseCollector
from app.collectors.lever import LeverCollector
from app.collectors.ashby import AshbyCollector
from app.collectors.smartrecruiters import SmartRecruitersCollector
from app.collectors.workday import WorkdayCollector
from app.collectors.amazon_jobs import AmazonJobsCollector
from app.collectors.oracle_hcm import OracleHCMCollector
from app.collectors.atlassian_careers import AtlassianCareersCollector
from sqlalchemy import select

from app.db.database import SessionLocal
from app.db.models import Company, Job
from app.db.job_repository import JobRepository
from app.services.target_role_policy import (
    ELIGIBLE_NEEDS_REVIEW,
    EXCLUDED,
    SOURCE_UNVERIFIED,
    evaluate_eligibility,
    is_target_software_role,
)
from app.services.source_health import record_fetch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = PROJECT_ROOT / "data" / "target_companies.json"

# In v6 benchmarking, these three Google queries produced zero additional
# unique cards after the other nine queries had been merged. They remain in
# the full-coverage plan and are omitted only when --fast-google-scan is used.
GOOGLE_LOW_YIELD_QUERIES = {
    "frontend engineer",
    "devops engineer",
    "platform engineer",
}

def google_query_plan(queries: list[Any], *, fast_scan: bool = False) -> list[str]:
    """Return Google queries, optionally omitting only the observed low-yield tier."""
    normalized = [str(query).strip() for query in queries if str(query).strip()]
    if not fast_scan:
        return normalized
    return [query for query in normalized if query.casefold() not in GOOGLE_LOW_YIELD_QUERIES]


@dataclass
class SyncResult:
    company: str
    provider: str
    status: str
    collected: int = 0
    eligible: int = 0
    inserted: int = 0
    updated: int = 0
    skipped: int = 0
    review_required: int = 0
    stored_for_review: int = 0
    exclusions: dict[str, int] = field(default_factory=dict)
    auto_sync_eligible: int = 0
    error: str | None = None
    # Health metrics (None = the connector did not report it).
    unique_jobs: int = 0
    jobs_with_description: int = 0
    detail_attempted: int | None = None
    detail_succeeded: int | None = None
    # Change tracking (live sync only).
    unchanged: int = 0
    reactivated: int = 0
    removed: int = 0
    removal_note: str | None = None


def load_registry(path: Path = REGISTRY_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    companies = payload.get("companies")
    if not isinstance(companies, list) or len(companies) < 30:
        raise ValueError("target_companies.json must contain at least the original 30 companies")
    ids = [item.get("id") for item in companies]
    if len(ids) != len(set(ids)):
        raise ValueError("Target company IDs must be unique")
    names = [str(item.get("name") or "").casefold() for item in companies]
    if len(names) != len(set(names)):
        raise ValueError("Target company names must be unique")
    return payload


class _CompositeCollector:
    """Combine keyword searches, deduplicate cards, then enrich each job once."""

    def __init__(
        self,
        collectors: list[Any],
        *,
        fetch_details: bool = True,
        search_workers: int = 3,
    ) -> None:
        self.collectors = collectors
        self.fetch_details = fetch_details
        # Search batches are independent and each Google collector owns its
        # own requests.Session. Keep concurrency bounded to avoid request bursts.
        self.search_workers = max(1, min(int(search_workers), 4))

    def collect(self) -> list[dict[str, Any]]:
        # Query batches overlap heavily. Run independent batches concurrently,
        # while executor.map preserves configured query order in the merged set.
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        if self.collectors:
            print(
                f"Running {len(self.collectors)} Google search batches "
                f"with {min(self.search_workers, len(self.collectors))} workers..."
            )
            with ThreadPoolExecutor(
                max_workers=min(self.search_workers, len(self.collectors))
            ) as executor:
                batches = list(executor.map(lambda collector: collector.collect(), self.collectors))
        else:
            batches = []

        for batch_index, (collector, batch) in enumerate(
            zip(self.collectors, batches), start=1
        ):
            new_unique = 0
            for job in batch:
                identity = str(job.get("external_id") or job.get("url") or "").strip()
                if not identity or identity in seen:
                    continue
                seen.add(identity)
                results.append(job)
                new_unique += 1
            query_label = str(getattr(collector, "query", "") or "(unlabelled query)")
            print(
                f"Google batch {batch_index}/{len(batches)} "
                f"[{query_label}]: {len(batch)} cards, {new_unique} new unique jobs."
            )

        print(
            f"Google search batches produced {len(results)} unique jobs "
            "after cross-query deduplication."
        )

        if self.fetch_details and results:
            # A full job description cannot turn a title rejected by the same
            # title-only role policy into a target software role. The precheck
            # therefore avoids detail requests for clearly out-of-scope titles,
            # but keeps every original card for the complete CSV audit. Titles
            # with ambiguous/target software families (including Engineer III)
            # remain in the detail-fetch set for the full qualification check.
            detail_candidates = [
                job for job in results
                if is_target_software_role(str(job.get("title") or ""), "")[0]
            ]
            detail_candidate_ids = {
                str(job.get("external_id") or job.get("url") or "").strip()
                for job in detail_candidates
            }
            for job in results:
                job["_jobpilot_detail_fetch_status"] = (
                    "pending" if str(job.get("external_id") or job.get("url") or "").strip()
                    in detail_candidate_ids else "skipped_title_prefilter"
                )
            skipped_details = len(results) - len(detail_candidates)
            print(
                f"Google title prefilter retained {len(detail_candidates)} of "
                f"{len(results)} cards for detail enrichment; "
                f"{skipped_details} out-of-scope titles need no detail request."
            )

            detail_collector = next(
                (collector for collector in self.collectors
                 if hasattr(collector, "enrich_jobs")),
                None,
            )
            if detail_collector is not None and detail_candidates:
                enriched = detail_collector.enrich_jobs(detail_candidates)
                enriched_by_identity = {
                    str(job.get("external_id") or job.get("url") or "").strip(): job
                    for job in enriched
                    if str(job.get("external_id") or job.get("url") or "").strip()
                }
                # Preserve all cards and their original order for audit rows.
                # Cards outside the title policy intentionally keep no JD.
                results = [
                    enriched_by_identity.get(
                        str(job.get("external_id") or job.get("url") or "").strip(),
                        job,
                    )
                    for job in results
                ]
                for job in results:
                    if job.get("_jobpilot_detail_fetch_status") == "pending":
                        job["_jobpilot_detail_fetch_status"] = "attempted"
            elif detail_candidates:
                for job in results:
                    if job.get("_jobpilot_detail_fetch_status") == "pending":
                        job["_jobpilot_detail_fetch_status"] = "detail_collector_unavailable"
        return results


def _make_collector(company: dict[str, Any]) -> Any:
    integration = company.get("integration") or {}
    provider = integration.get("provider")
    settings = integration.get("settings") or {}
    name = str(company["name"])
    website = company.get("website")
    careers_url = company.get("careers_url")

    if provider == "oracle_hcm":
        return OracleHCMCollector(
            base_url=str(settings["base_url"]),
            site_number=str(settings["site_number"]),
            company_name=name,
            language=str(settings.get("language") or "en"),
            country_code=str(settings.get("country_code") or "IN"),
            page_size=int(settings.get("page_size", 100)),
            max_pages=int(settings.get("max_pages", 20)),
            fetch_details=bool(settings.get("fetch_details", False)),
            max_detail_fetch=int(settings.get("max_detail_fetch", 100)),
        )
    if provider == "atlassian_careers":
        return AtlassianCareersCollector(company_name=name)
    if provider == "amazon_jobs":
        return AmazonJobsCollector(
            company_name=name,
            max_pages_per_band=int(settings.get("max_pages_per_band", 4)),
            page_size=int(settings.get("page_size", 100)),
            fetch_details=bool(settings.get("fetch_details", True)),
            max_detail_fetch=int(settings.get("max_detail_fetch", 200)),
            experience_bands=tuple(settings.get("experience_bands") or ()),
        )
    if provider == "google_careers":
        queries = settings.get("queries")
        if not isinstance(queries, list) or not queries:
            queries = [str(settings.get("query") or "software engineer")]
        # Detail fetching is deliberately deferred until all keyword results
        # have been deduplicated by _CompositeCollector.
        collectors = [
            GoogleCareersCollector(
                query=str(query),
                location=str(settings.get("location") or "India"),
                max_pages=int(settings.get("max_pages_per_query", settings.get("max_pages", 5))),
                fetch_details=False,
                detail_workers=int(settings.get("detail_workers", 3)),
            )
            for query in queries
            if str(query).strip()
        ]
        return _CompositeCollector(
            collectors,
            fetch_details=bool(settings.get("fetch_details", True)),
            search_workers=int(settings.get("search_workers", 3)),
        )
    if provider == "greenhouse":
        return GreenhouseCollector(
            board_token=str(settings["board_token"]),
            company_name=name,
            website=website,
            careers_url=careers_url,
        )
    if provider == "lever":
        return LeverCollector(
            site=str(settings["site"]),
            company_name=name,
            region=str(settings.get("region") or "global"),
            website=website,
            careers_url=careers_url,
        )
    if provider == "ashby":
        return AshbyCollector(
            board_name=str(settings["board_name"]),
            company_name=name,
            website=website,
            careers_url=careers_url,
        )
    if provider == "smartrecruiters":
        return SmartRecruitersCollector(
            company_identifier=str(settings["company_identifier"]),
            company_name=name,
            website=website,
            careers_url=careers_url,
            page_size=int(settings.get("page_size", 100)),
            max_pages=int(settings.get("max_pages", 20)),
            fetch_details=bool(settings.get("fetch_details", False)),
            max_detail_fetch=int(settings.get("max_detail_fetch", 300)),
        )
    if provider == "workday":
        return WorkdayCollector(
            tenant=str(settings["tenant"]),
            site=str(settings["site"]),
            company_name=name,
            host=str(settings["host"]),
            locale=str(settings.get("locale") or "en-US"),
            website=website,
            careers_url=careers_url,
            page_size=int(settings.get("page_size", 20)),
            max_pages=int(settings.get("max_pages", 25)),
            fetch_details=bool(settings.get("fetch_details", True)),
            applied_facets=settings.get("applied_facets"),
            facet_match=settings.get("facet_match"),
        )
    raise ValueError(f"No configured public API connector for provider: {provider!r}")


AUDIT_FIELDS = [
    "company_id", "company", "provider", "mapping_status", "mapping_verified",
    "external_id", "title", "url", "locations", "workplace_type", "employment_type",
    "posted_at", "experience_level", "minimum_required_years", "experience_screen",
    "role_eligible", "role_reason", "location_eligible", "location_reason",
    "final_eligible", "auto_sync_eligible", "audit_status", "review_flags",
    "possible_duplicate_group_size", "description_present", "description_length",
    "description_preview", "minimum_qualification_excerpt", "detail_fetch_status",
]


def _location_values(job: dict[str, Any]) -> list[str]:
    value = job.get("location") or []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _minimum_qualification_excerpt(description: str, limit: int = 1200) -> str:
    """Return a bounded excerpt from the JD's minimum/basic qualifications."""
    start_re = re.compile(
        r"(?:minimum qualifications|required qualifications|basic qualifications|minimum requirements|"
        r"required experience|requirements)",
        re.IGNORECASE,
    )
    end_re = re.compile(
        r"(?:preferred qualifications|nice to have|preferred skills|bonus points|"
        r"about the team|responsibilities|what you'll do|what you will do)",
        re.IGNORECASE,
    )
    start = start_re.search(description or "")
    if not start:
        return ""
    tail = (description or "")[start.end():]
    end = end_re.search(tail)
    section = tail[:end.start()] if end else tail
    return re.sub(r"\s+", " ", section).strip()[:limit]


def _normalize_duplicate_text(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold())).strip()


def _mark_possible_duplicates(rows: list[dict[str, Any]]) -> None:
    """Flag, but never delete, candidate postings with the same title/location/JD prefix."""
    groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
    for row in rows:
        if not row.get("final_eligible"):
            continue
        description_key = _normalize_duplicate_text(str(row.get("description_preview") or ""))
        if not description_key:
            continue
        key = (
            str(row.get("company") or "").casefold(),
            _normalize_duplicate_text(str(row.get("title") or "")),
            _normalize_duplicate_text(str(row.get("locations") or "")),
            description_key,
        )
        groups.setdefault(key, []).append(row)

    for group in groups.values():
        if len(group) < 2:
            continue
        for row in group:
            existing = [flag for flag in str(row.get("review_flags") or "").split(";") if flag]
            if "possible_duplicate_posting_review" not in existing:
                existing.append("possible_duplicate_posting_review")
            row["review_flags"] = ";".join(existing)
            row["possible_duplicate_group_size"] = len(group)
            row["audit_status"] = "eligible_needs_review"
            row["auto_sync_eligible"] = False


def _make_audit_row(
    company: dict[str, Any], job: dict[str, Any], maximum_required_years: float
) -> dict[str, Any]:
    integration = company.get("integration") or {}
    provider = str(integration.get("provider") or "unconfigured")
    title = str(job.get("title") or "").strip()
    description = str(job.get("description") or "")
    mapping_verified = bool(integration.get("verified")) and integration.get("status") == "active"
    decision = evaluate_eligibility(
        job,
        source_verified=mapping_verified,
        maximum_required_years=maximum_required_years,
    )
    minimum_years = decision.minimum_years
    role_ok, role_reason = decision.role_ok, decision.role_reason
    location_ok, location_reason = decision.location_ok, decision.location_reason
    flags = list(decision.flags)
    final_ok = decision.passes_filters
    # The CSV keeps its original vocabulary: excluded -> "filtered", and a job
    # from an unverified source stays "eligible_needs_review" (never auto-synced).
    status = {
        EXCLUDED: "filtered",
        SOURCE_UNVERIFIED: ELIGIBLE_NEEDS_REVIEW,
    }.get(decision.status, decision.status)
    preview = re.sub(r"\s+", " ", description).strip()[:280]
    return {
        "company_id": str(company.get("id") or ""),
        "company": str(company.get("name") or ""),
        "provider": provider,
        "mapping_status": str(integration.get("status") or ""),
        "mapping_verified": bool(integration.get("verified")),
        "external_id": str(job.get("external_id") or ""),
        "title": title,
        "url": str(job.get("url") or ""),
        "locations": " | ".join(_location_values(job)),
        "workplace_type": str(job.get("workplace_type") or ""),
        "employment_type": str(job.get("employment_type") or ""),
        "posted_at": str(job.get("posted_at") or job.get("date_posted") or ""),
        "experience_level": str(job.get("experience_level") or ""),
        "minimum_required_years": minimum_years if minimum_years is not None else "",
        "experience_screen": (
            "not_found_review" if minimum_years is None
            else "within_limit" if minimum_years <= maximum_required_years
            else "above_limit"
        ),
        "role_eligible": role_ok,
        "role_reason": role_reason,
        "location_eligible": location_ok,
        "location_reason": location_reason,
        "final_eligible": final_ok,
        "auto_sync_eligible": bool(final_ok and status == "eligible" and mapping_verified),
        "audit_status": status,
        "review_flags": ";".join(flags),
        "possible_duplicate_group_size": 1,
        "description_present": bool(description.strip()),
        "description_length": len(description),
        "description_preview": preview,
        "minimum_qualification_excerpt": _minimum_qualification_excerpt(description),
        "detail_fetch_status": str(
            job.get("_jobpilot_detail_fetch_status")
            or (
                "not_applicable" if provider != "google_careers"
                else "description_available" if description.strip()
                else "not_reported"
            )
        ),
    }


def write_audit_report(rows: list[dict[str, Any]], destination: Path) -> Path:
    """Write a compact per-job CSV audit without changing the application database."""
    destination = destination.expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=AUDIT_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return destination


_DETAIL_ATTEMPTED_STATUSES = {"fetched", "fetched_without_description", "failed"}


def _fill_health_metrics(result: SyncResult, jobs: list[dict[str, Any]]) -> None:
    """Derive source-health counts from the raw collector output."""
    keys = {
        str(job.get("external_id") or job.get("url") or job.get("title") or id(job))
        for job in jobs
    }
    result.unique_jobs = len(keys)
    result.jobs_with_description = sum(
        1 for job in jobs if str(job.get("description") or "").strip()
    )
    statuses = [job.get("_jobpilot_detail_fetch_status") for job in jobs]
    if any(status is not None for status in statuses):
        result.detail_attempted = sum(1 for s in statuses if s in _DETAIL_ATTEMPTED_STATUSES)
        result.detail_succeeded = sum(1 for s in statuses if s == "fetched")


def _record_health(company: dict[str, Any], result: SyncResult) -> None:
    """Persist the fetch outcome; a recording problem must never stop the sync."""
    try:
        db = SessionLocal()
        try:
            success = result.status != "failed" and result.error is None
            record_fetch(
                db,
                company_id=str(company["id"]),
                company_name=str(company["name"]),
                provider=result.provider,
                success=success,
                counts={
                    "raw_jobs": result.collected,
                    "unique_jobs": result.unique_jobs,
                    "eligible_jobs": result.eligible,
                    "review_jobs": result.review_required,
                    "jobs_with_description": result.jobs_with_description,
                    "detail_attempted": result.detail_attempted,
                    "detail_succeeded": result.detail_succeeded,
                },
                error=result.error,
                exclusion_reasons=result.exclusions if success else None,
            )
            db.commit()
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001
        print(f"  WARNING: could not record source health for {company.get('name')}: {type(exc).__name__}: {exc}")


def _collector_company(company: dict[str, Any], fast_google_scan: bool) -> dict[str, Any]:
    """Company entry a collector is built from (FAST trims Google's low-yield queries)."""
    integration = company.get("integration") or {}
    provider = str(integration.get("provider") or "unconfigured")
    collector_company = company
    if fast_google_scan and provider == "google_careers":
        # Work from a shallow copy so the in-memory registry stays unchanged.
        collector_company = dict(company)
        collector_integration = dict(integration)
        collector_settings = dict(integration.get("settings") or {})
        configured_queries = collector_settings.get("queries")
        if not isinstance(configured_queries, list) or not configured_queries:
            configured_queries = [str(collector_settings.get("query") or "software engineer")]
        configured_count = len([q for q in configured_queries if str(q).strip()])
        collector_settings["queries"] = google_query_plan(configured_queries, fast_scan=True)
        collector_integration["settings"] = collector_settings
        collector_company["integration"] = collector_integration
        print(
            f"Google FAST query plan: {len(collector_settings['queries'])} primary batches; "
            f"{configured_count - len(collector_settings['queries'])} observed low-yield fallback batches omitted."
        )
    return collector_company


def _build_collector(
    company: dict[str, Any],
    *,
    fast_google_scan: bool = False,
    known_descriptions: dict[str, str] | None = None,
) -> Any:
    collector = _make_collector(_collector_company(company, fast_google_scan))
    if known_descriptions and hasattr(collector, "known_descriptions"):
        collector.known_descriptions = dict(known_descriptions)
    return collector


def _load_known_descriptions(company: dict[str, Any]) -> dict[str, str]:
    """Read-only: descriptions already stored for this company's active jobs.

    FAST mode reuses them instead of fetching every detail page again.
    """
    db = SessionLocal()
    try:
        rows = db.execute(
            select(Job.external_id, Job.description)
            .join(Company, Company.id == Job.company_id)
            .where(Company.name == str(company["name"]), Job.is_active.is_(True))
        ).all()
        return {str(ext): desc for ext, desc in rows if ext and desc and desc.strip()}
    except Exception:  # noqa: BLE001 - a DB without these tables simply has nothing to reuse
        return {}
    finally:
        db.close()


def sync_company(
    company: dict[str, Any],
    *,
    dry_run: bool,
    maximum_required_years: float,
    allow_unverified: bool = False,
    audit_rows: list[dict[str, Any]] | None = None,
    fast_google_scan: bool = False,
    known_descriptions: dict[str, str] | None = None,
    prefetched_jobs: Any = None,
    detect_removals: bool = True,
) -> SyncResult:
    integration = company.get("integration") or {}
    provider = str(integration.get("provider") or "unconfigured")
    result = SyncResult(company=str(company["name"]), provider=provider, status="pending")
    is_active = bool(integration.get("verified")) and integration.get("status") == "active"
    is_configured = bool(provider and integration.get("settings"))
    if not is_active and not (allow_unverified and is_configured):
        result.status = str(integration.get("status") or "source_not_verified")
        return result

    if isinstance(prefetched_jobs, BaseException):
        raise prefetched_jobs
    if prefetched_jobs is not None:
        jobs = prefetched_jobs
    else:
        jobs = _build_collector(
            company, fast_google_scan=fast_google_scan, known_descriptions=known_descriptions
        ).collect()
    result.collected = len(jobs)
    raw_ids = {str(j.get("external_id")) for j in jobs if j.get("external_id") not in (None, "")}
    raw_sources = {str(j.get("source") or provider) for j in jobs} or {provider}
    _fill_health_metrics(result, jobs)

    # Build the audit rows as a batch so probable duplicate postings can be
    # flagged before any records are considered for database upsert.
    company_audits = [
        _make_audit_row(company, job, maximum_required_years)
        for job in jobs
    ]
    _mark_possible_duplicates(company_audits)
    if audit_rows is not None:
        audit_rows.extend(company_audits)
    for audit in company_audits:
        if not audit["final_eligible"]:
            reason = str(audit["role_reason"] if not audit["role_eligible"] else audit["location_reason"]) or "excluded"
            result.exclusions[reason] = result.exclusions.get(reason, 0) + 1

    # Jobs that pass role and location but are ambiguous (for example the years of experience are
    # not stated) are stored too, marked "needs review", so they are not silently lost. They stay out
    # of the normal job list until you accept them. Only a verified, active source is ever written.
    eligible_jobs = []
    review_jobs: list[tuple[dict[str, Any], list[str]]] = []
    for job, audit in zip(jobs, company_audits):
        if audit["final_eligible"]:
            result.eligible += 1
            if audit["auto_sync_eligible"]:
                result.auto_sync_eligible += 1
                job["jobpilot_location_screen"] = audit["location_reason"]
                eligible_jobs.append(job)
            else:
                result.review_required += 1
                if is_active:
                    job["jobpilot_location_screen"] = audit["location_reason"]
                    flags = [flag for flag in str(audit["review_flags"]).split(";") if flag]
                    review_jobs.append((job, flags or ["needs_review"]))
        else:
            result.skipped += 1

    if dry_run:
        result.status = "dry_run" if is_active else "dry_run_unverified"
        return result

    db = SessionLocal()
    try:
        repository = JobRepository(db)
        queued = [(record, None) for record in eligible_jobs] + review_jobs
        for record, review_flags in queued:
            external_id = str(record.get("external_id") or "").strip()
            url = str(record.get("url") or "").strip()
            title = str(record.get("title") or "").strip()
            if not external_id or not url or not title:
                result.skipped += 1
                continue
            company_obj = repository.get_or_create_company(
                name=str(company["name"]),
                website=company.get("website"),
                careers_url=company.get("careers_url"),
                source_type=provider,
            )
            record["source"] = str(record.get("source") or provider)
            record["company"] = str(company["name"])
            # Internal audit metadata must never be sent to the ORM/repository.
            record.pop("_jobpilot_detail_fetch_status", None)
            outcome = repository.upsert_job_detailed(company=company_obj, job_data=record)
            if review_flags is None:
                repository.clear_pending_review(outcome.job)
            else:
                repository.set_review(outcome.job, review_flags)
                result.stored_for_review += 1
            if outcome.status == "created":
                result.inserted += 1
            elif outcome.status == "reactivated":
                result.reactivated += 1
                result.updated += 1
            elif outcome.status == "updated":
                result.updated += 1
            else:
                result.unchanged += 1

        # Removal detection: only after a complete FULL fetch, and never when the
        # fetch looks partial (so a flaky source cannot wipe the stored jobs).
        partial_note = getattr(jobs, "partial_note", None)
        if partial_note:
            result.removal_note = f"INCOMPLETE: {partial_note}; no stored job was closed"
        if detect_removals and not fast_google_scan and not partial_note and result.collected > 0:
            existing_company = repository.get_company(str(company["name"]))
            if existing_company is not None:
                active_now = repository.active_job_count(existing_company, raw_sources)
                if active_now and result.collected < active_now * 0.5:
                    result.removal_note = (
                        f"removal skipped: fetch looks partial ({result.collected} collected vs {active_now} stored active)"
                    )
                else:
                    result.removed = len(
                        repository.mark_missing_inactive(existing_company, raw_sources, raw_ids)
                    )
        db.commit()
        result.status = "success"
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync verified public job feeds for JobPilot's 30 target companies.")
    parser.add_argument("--only", action="append", default=[], help="Company ID (for example google, nvidia, cred); repeatable.")
    parser.add_argument("--dry-run", action="store_true", help="Fetch and filter jobs without writing to SQLite.")
    parser.add_argument("--max-years", type=float, default=2.0, help="Maximum required experience years (default: 2).")
    parser.add_argument("--include-unverified", action="store_true", help="Try configured but not yet live-verified source mappings. Requires --dry-run.")
    parser.add_argument("--audit-report", type=Path, help="Write a per-job CSV eligibility audit; requires --dry-run.")
    parser.add_argument(
        "--fast-google-scan", action="store_true",
        help=("Opt-in Google scan omitting the three low-yield query batches observed in v6. "
              "The default runs the complete 12-query plan."),
    )
    parser.add_argument(
        "--mode", choices=("full", "fast"), default="full",
        help=("FULL (default) refetches every detail page and checks for removed jobs. "
              "FAST reuses descriptions already stored for known jobs and trims Google's low-yield queries; "
              "it can miss an edited description on an existing job until the next FULL run, and skips removal detection."),
    )
    parser.add_argument(
        "--concurrency", type=int, default=1,
        help="Companies fetched in parallel (default 1). Database writes always stay sequential.",
    )
    parser.add_argument(
        "--no-removal-detection", action="store_true",
        help="Do not mark jobs that disappeared from a source as inactive.",
    )
    parser.add_argument(
        "--record-health", action="store_true",
        help=("Also record fetch results in the source_health table during a dry run "
              "(job tables are still never written). Live syncs always record health."),
    )
    args = parser.parse_args(argv)
    if args.concurrency < 1 or args.concurrency > 8:
        parser.error("--concurrency must be between 1 and 8")
    fast = args.mode == "fast"
    fast_google = args.fast_google_scan or fast
    record_health = (not args.dry_run) or args.record_health
    if args.include_unverified and not args.dry_run:
        parser.error("--include-unverified is read-only and can only be used together with --dry-run")
    if args.audit_report and not args.dry_run:
        parser.error("--audit-report is read-only and can only be used together with --dry-run")

    try:
        registry = load_registry()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"REGISTRY ERROR: {type(exc).__name__}: {exc}")
        return 2

    companies = registry["companies"]
    if args.only:
        requested = set(args.only)
        known = {str(item["id"]) for item in companies}
        unknown = requested - known
        if unknown:
            print("Unknown company ID(s): " + ", ".join(sorted(unknown)))
            return 2
        companies = [item for item in companies if item["id"] in requested]

    print("JobPilot — 30-company target source sync")
    print(f"Mode: {'DRY RUN' if args.dry_run else 'DATABASE UPSERT'}")
    print(f"Candidate experience start: {registry['candidate']['experience_start_date']}")
    print(f"Maximum required experience: {args.max_years:g} years")
    print("Salary disclosure is NOT required for discovery. Compensation estimates are a separate layer.")
    print("Location: India roles + remote listings (country eligibility unverified remains flagged for review).")
    if args.include_unverified:
        print("WARNING: Trying configured-but-unverified sources in read-only DRY RUN; no database writes will occur.")
    if args.fast_google_scan:
        print("Google query mode: FAST (9 primary queries; 3 low-yield queries retained for full-coverage runs).")
    else:
        print("Google query mode: FULL (all configured query batches).")
    print()

    if fast:
        print("Mode: FAST - reuses stored descriptions for known jobs; an edited description on an existing job is picked up on the next FULL run; removal detection is skipped.")
    else:
        print("Mode: FULL - every detail page is refetched and removed jobs are detected.")

    def _runnable(item: dict[str, Any]) -> bool:
        integ = item.get("integration") or {}
        active = bool(integ.get("verified")) and integ.get("status") == "active"
        configured = bool(integ.get("provider") and integ.get("settings"))
        return active or (args.include_unverified and configured)

    known_map: dict[str, dict[str, str]] = {}
    if fast:
        for item in companies:
            if _runnable(item):
                known_map[item["id"]] = _load_known_descriptions(item)

    prefetched: dict[str, Any] = {}
    if args.concurrency > 1:
        from concurrent.futures import ThreadPoolExecutor

        def _prefetch(item: dict[str, Any]) -> Any:
            try:
                return _build_collector(
                    item, fast_google_scan=fast_google, known_descriptions=known_map.get(item["id"])
                ).collect()
            except Exception as exc:  # noqa: BLE001 - reported per company by sync_company
                return exc

        to_fetch = [item for item in companies if _runnable(item)]
        print(f"Fetching {len(to_fetch)} sources with up to {args.concurrency} in parallel...")
        with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            for item, outcome in zip(to_fetch, pool.map(_prefetch, to_fetch)):
                prefetched[item["id"]] = outcome

    results: list[SyncResult] = []
    audit_rows: list[dict[str, Any]] = []
    for company in companies:
        integration = company.get("integration") or {}
        is_active = bool(integration.get("verified")) and integration.get("status") == "active"
        is_configured_unverified = bool(integration.get("provider") and integration.get("settings"))
        if not is_active and not (args.include_unverified and is_configured_unverified):
            results.append(SyncResult(
                company=company["name"],
                provider=str(integration.get("provider") or "not_mapped"),
                status=str(integration.get("status") or "pending_ats_discovery"),
            ))
            continue
        provider = str(integration.get("provider") or "unknown")
        print(f"[{company['name']}] {provider}: collecting...")
        try:
            row = sync_company(
                company,
                dry_run=args.dry_run,
                maximum_required_years=args.max_years,
                allow_unverified=args.include_unverified,
                audit_rows=audit_rows if args.audit_report else None,
                fast_google_scan=fast_google,
                known_descriptions=known_map.get(company["id"]),
                prefetched_jobs=prefetched.get(company["id"]),
                detect_removals=not args.no_removal_detection,
            )
            results.append(row)
            print(f"  {row.status}: raw={row.collected}, candidates={row.eligible}, auto_sync_eligible={row.auto_sync_eligible}, review_required={row.review_required}, inserted={row.inserted}, updated={row.updated}, unchanged={row.unchanged}, removed={row.removed}, filtered={row.skipped}")
            if row.removal_note:
                print(f"  NOTE: {row.removal_note}")
        except Exception as exc:
            row = SyncResult(company=company["name"], provider=provider, status="failed", error=f"{type(exc).__name__}: {exc}")
            results.append(row)
            print(f"  FAILED: {row.error}")
        # Live syncs always record health; dry runs only when explicitly asked,
        # so a plain dry run never writes anything to the database.
        if record_health:
            _record_health(company, row)

    print("\nSummary")
    print("-" * 88)
    print(f"Companies in registry : {len(registry['companies'])}")
    print(f"Companies requested   : {len(companies)}")
    print(f"Verified API sources  : {sum(r.status in {'success','dry_run'} for r in results)}")
    print(f"Unverified dry-runs   : {sum(r.status == 'dry_run_unverified' for r in results)}")
    print(f"Awaiting source mapping: {sum(r.status not in {'success','dry_run','dry_run_unverified','failed'} for r in results)}")
    print(f"Failed API sources    : {sum(r.status == 'failed' for r in results)}")
    print(f"Raw jobs collected    : {sum(r.collected for r in results)}")
    print(f"Role/location candidates: {sum(r.eligible for r in results)}")
    print(f"Auto-sync eligible jobs : {sum(r.auto_sync_eligible for r in results)}")
    print(f"Eligible needing review : {sum(r.review_required for r in results)}")
    print(f"New database records    : {sum(r.inserted for r in results)}")
    print(f"Updated records       : {sum(r.updated for r in results)}")
    print(f"Unchanged records     : {sum(r.unchanged for r in results)}")
    print(f"Reactivated records   : {sum(r.reactivated for r in results)}")
    print(f"Removed from source   : {sum(r.removed for r in results)}")
    if args.audit_report:
        try:
            report_path = write_audit_report(audit_rows, args.audit_report)
            print(f"Per-job audit report  : {report_path}")
            print(f"Audit rows written    : {len(audit_rows)}")
        except OSError as exc:
            print(f"AUDIT REPORT ERROR: {type(exc).__name__}: {exc}")
            return 2
    print("\nUnmapped company career pages are listed in data/target_companies.json. Run scripts/discover_company_ats.py from Windows, then verify candidate board IDs before enabling them.")
    return 1 if any(r.status == "failed" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
