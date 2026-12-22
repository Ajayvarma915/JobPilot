from __future__ import annotations

import ast
import hashlib
import copy
import hmac
import json
import logging
import math
import os
import re
import sqlite3
from collections.abc import Generator
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from app.applications.tracker import router as applications_router
from app.email.gmail_integration import router as email_router
from app.email.untracked import router as untracked_email_router
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import case, create_engine, func, inspect, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.db.database import resolve_database_path
from app.ai.fit_analysis import (
    FIT_SCHEMA,
    PROMPT_VERSION as FIT_PROMPT_VERSION,
    SYSTEM_PROMPT as FIT_SYSTEM_PROMPT,
    build_prompt as build_fit_prompt,
    make_validator as make_fit_validator,
    merge_fit,
)
from app.ai.providers import get_provider
from app.ai.runner import run_structured
from app.services.sync_summary import build_change_summary
from app.services.job_status import CLOSED as JOB_CLOSED, OPEN as JOB_OPEN, UNKNOWN as JOB_UNKNOWN, classify_google_page, classify_job_page, decide as decide_job_status, list_only as job_list_only
from app.db.job_repository import JobRepository, ensure_support_tables
from app.services import job_review, sync_runner
from app.services.job_import import ImportError_, fetch_job
from app.services.job_compare import build_comparison
from app.resume.tailoring_report import FabricationError, build_tailoring_report, fabrication_check
from app.applications.answers import (
    QUESTION_KEYS as ANSWER_QUESTION_KEYS,
    approval_blockers as answer_approval_blockers,
    classify_question,
    draft_answer,
    unresolved_placeholders as unresolved_answer_placeholders,
)
from app.applications.cover_letters import cover_letter_docx, cover_letter_pdf, generate_cover_letter
from app.applications.crm import build_interview_plan, build_outreach_draft
from app.applications.profile_facts import load_profile_facts
from app.services.analytics import build_funnel
from app.services.opportunities import ACTIONS as OPPORTUNITY_ACTIONS, score_opportunity, skill_gap_report
from app.services.source_health import (
    build_health_report,
    load_health_rows,
    load_registry_companies,
)
from app.services.target_role_policy import (
    early_career_title_exclusion,
    extract_minimum_experience_years,
    required_experience_years,
    is_india_or_remote_eligible,
    matches_software_role_family,
    requires_phd,
)
from app.db.models import (
    Company,
    Contact,
    ContactInteraction,
    CoverLetterVersion,
    EmployerAnswer,
    InterviewPrepItem,
    Job,
    JobReview,
    ResumeVersion,
)
from app.profile.candidate_profile import CANDIDATE_PROFILE
from app.ai.jd_insights import analyze_job_description_with_ollama
from app.config import OLLAMA_MODEL, USER_DATA_DIR
from app.ai.ollama_client import (
    OllamaError,
    OllamaModelNotFoundError,
    OllamaUnavailableError,
    get_status as get_ollama_status,
)
from app.services.jd_analyzer import analyze_job_description as analyze_job_description_rules
from app.resume.evidence_selector import ResumeEvidenceSelector
from app.resume.evidence_store import (
    DEFAULT_STORE_PATH,
    MasterResumeEvidenceStore,
)
from app.resume.resume_builder import (
    ResumeBuildError,
    build_tailored_resume,
)
from app.services.job_match_cache import (
    ensure_match_cache_table,
    load_cached_matches,
    profile_fingerprint,
    save_cached_match,
)
from app.services.job_matcher import JobMatcher
from app.services import apply_check


logger = logging.getLogger(__name__)

from app.resume.resume_pdf_builder import build_tailored_resume_pdf
from app.resume.resume_evaluator import evaluate_generated_resume


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATABASE_PATH = resolve_database_path()

EVIDENCE_STORE_PATH = DEFAULT_STORE_PATH
GENERATED_RESUMES_DIR = USER_DATA_DIR / "generated_resumes"

engine = create_engine(
    f"sqlite:///{DATABASE_PATH.as_posix()}",
    connect_args={"check_same_thread": False},
)
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)

CANDIDATE_START_DATE = date(2025, 9, 18)

CITY_ALIASES = {
    "bangalore": "bengaluru",
    "bengaluru": "bengaluru",
    "hyderabad": "hyderabad",
}
CITY_DISPLAY_NAMES = {
    "bengaluru": "Bengaluru",
    "hyderabad": "Hyderabad",
}

# Role-family, seniority, PhD and experience rules live in
# app/services/target_role_policy.py (single source of truth).

TARGET_COMPENSATION_FLOOR_LPA = 25.0
_LPA_UNIT = r"(?:lpa|lakhs?\s*(?:per\s+annum|p\.?a\.?|pa))"
_LPA_RANGE_PATTERN = re.compile(
    rf"(?:₹|inr\s*)?\s*(\d{{1,3}}(?:\.\d+)?)\s*(?:-|–|to)\s*"
    rf"(?:₹|inr\s*)?\s*(\d{{1,3}}(?:\.\d+)?)\s*{_LPA_UNIT}",
    re.IGNORECASE,
)
_LPA_SINGLE_PATTERN = re.compile(
    rf"(?:₹|inr\s*)?\s*(\d{{1,3}}(?:\.\d+)?)\s*{_LPA_UNIT}",
    re.IGNORECASE,
)
RECOMMENDATION_LABELS = {
    "strong_match": "Strong match",
    "good_match": "Good match",
    "review": "Review",
    "low_match": "Low match",
}


def _candidate_experience_years() -> float:
    elapsed_days = max(0, (date.today() - CANDIDATE_START_DATE).days)
    return round(elapsed_days / 365.25, 3)


def _maximum_early_career_years() -> int:
    return max(1, math.floor(_candidate_experience_years()) + 1)


def _unique_strings(values: Any) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)):
        return ()
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            continue
        cleaned = value.strip()
        key = cleaned.casefold()
        if cleaned and key not in seen:
            seen.add(key)
            result.append(cleaned)
    return tuple(result)


def _candidate_profile() -> Any:
    """Use parsed facts from the reusable local profile when available.

    The code-based profile remains the fallback for older databases or when
    the user has not imported a master resume yet.
    """
    base_profile = replace(
        CANDIDATE_PROFILE,
        years_of_experience=_candidate_experience_years(),
    )

    if not DATABASE_PATH.is_file():
        return base_profile

    connection: sqlite3.Connection | None = None
    try:
        # sqlite3.Connection's context manager commits or rolls back; it does
        # not close the connection. Close explicitly so Windows can release
        # temporary SQLite files immediately after profile matching tests.
        connection = sqlite3.connect(str(DATABASE_PATH), timeout=1)
        row = connection.execute(
            "SELECT resume_facts_json FROM candidate_profile_vault WHERE id = 1"
        ).fetchone()
    except (sqlite3.Error, OSError):
        return base_profile
    finally:
        if connection is not None:
            connection.close()

    if not row or not row[0]:
        return base_profile

    try:
        facts = json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return base_profile
    if not isinstance(facts, dict):
        return base_profile

    skills = _unique_strings(facts.get("skills")) or base_profile.technical_skills
    programming_languages = (
        _unique_strings(facts.get("programming_languages"))
        or base_profile.programming_languages
    )
    frameworks = _unique_strings(facts.get("frameworks")) or base_profile.frameworks
    tools = _unique_strings(facts.get("tools")) or base_profile.tools
    concepts = _unique_strings(facts.get("concepts")) or base_profile.concepts

    education_items: list[str] = []
    for item in facts.get("education", []) if isinstance(facts.get("education"), list) else []:
        if not isinstance(item, dict):
            continue
        text = " — ".join(
            value.strip()
            for value in (item.get("degree"), item.get("field_of_study"), item.get("institution"))
            if isinstance(value, str) and value.strip()
        )
        if not text and isinstance(item.get("raw_text"), str):
            text = item["raw_text"].strip()
        if text:
            education_items.append(text)

    certifications = _unique_strings([
        item.get("name", "")
        for item in facts.get("certifications", [])
        if isinstance(item, dict)
    ]) if isinstance(facts.get("certifications"), list) else ()

    project_skills: list[str] = []
    if isinstance(facts.get("projects"), list):
        for project in facts["projects"]:
            if isinstance(project, dict):
                project_skills.extend(
                    value for value in project.get("technologies", [])
                    if isinstance(value, str)
                )
    project_skills = list(_unique_strings(project_skills))

    experience = facts.get("experience", [])
    has_internship = any(
        isinstance(item, dict)
        and "intern" in str(item.get("role") or "").casefold()
        for item in experience
    ) if isinstance(experience, list) else False

    frontend_base = set(value.casefold() for value in base_profile.frontend_skills)
    frontend_skills = tuple(skill for skill in skills if skill.casefold() in frontend_base)
    if not frontend_skills:
        frontend_skills = base_profile.frontend_skills

    return replace(
        base_profile,
        education=_unique_strings(education_items) or base_profile.education,
        technical_skills=skills,
        programming_languages=programming_languages,
        frontend_skills=frontend_skills,
        frameworks=frameworks,
        tools=tools,
        concepts=concepts,
        project_skills=tuple(project_skills) or base_profile.project_skills,
        certifications=certifications or base_profile.certifications,
        internship_experience=has_internship or base_profile.internship_experience,
    )


def get_db() -> Generator[Session, None, None]:
    if not DATABASE_PATH.is_file():
        raise HTTPException(
            status_code=503,
            detail=(
                f"JobPilot database was not found at {DATABASE_PATH}. "
                "Check JOBPILOT_DATABASE_PATH or restore jobpilot.db."
            ),
        )

    db = SessionLocal()
    try:
        ensure_support_tables(db.get_bind())
        yield db
    except SQLAlchemyError:
        db.rollback()
        raise
    finally:
        db.close()


app = FastAPI(
    title="JobPilot API",
    description=(
        "Local API for job discovery, candidate-job matching, "
        "resume evidence, and tailored resume generation."
    ),
    version="0.5.3",
)

app.include_router(applications_router)
app.include_router(email_router)
app.include_router(untracked_email_router)

# Optional API token. When JOBPILOT_API_TOKEN is set, every /api request must send it as
# "Authorization: Bearer <token>" (or "X-JobPilot-Token"). Unset = local single-user mode,
# unchanged. The health check and the Gmail OAuth redirect (a browser redirect from Google that
# cannot carry a header) stay open. This middleware is registered BEFORE CORS so that CORS wraps
# it and a rejected browser request still gets its CORS headers (a clear 401, not a CORS error).
API_TOKEN_ENV = "JOBPILOT_API_TOKEN"
_AUTH_EXEMPT_PREFIXES = ("/api/health", "/api/email/oauth/callback")


@app.middleware("http")
async def require_api_token(request: Request, call_next):
    token = os.getenv(API_TOKEN_ENV, "").strip()
    path = request.url.path
    if not token or request.method == "OPTIONS" or not path.startswith("/api/") or path.startswith(_AUTH_EXEMPT_PREFIXES):
        return await call_next(request)
    supplied = request.headers.get("authorization", "")
    candidate = supplied[7:].strip() if supplied.lower().startswith("bearer ") else request.headers.get("x-jobpilot-token", "").strip()
    if candidate and hmac.compare_digest(candidate.encode("utf-8"), token.encode("utf-8")):
        return await call_next(request)
    return JSONResponse(
        status_code=401,
        content={"detail": "A valid API token is required (Authorization: Bearer <token>)."},
        headers={"WWW-Authenticate": "Bearer"},
    )


@app.middleware("http")
async def explain_unexpected_errors(request: Request, call_next):
    """Turn an unexpected server error into a readable JSON 500.

    Without this the browser only saw "Unable to reach the API" for a bug on the server (the error page
    carries no CORS headers). Registered before CORS, so CORS wraps it and the message reaches the screen.
    """
    try:
        return await call_next(request)
    except Exception as exc:  # noqa: BLE001 - last line of defence; the full traceback is logged
        logger.exception("Unhandled error in %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": f"The server hit an unexpected error ({type(exc).__name__}: {str(exc)[:160]}). The terminal running the API has the full details."},
        )


def _cors_origins() -> list[str]:
    configured = os.getenv("JOBPILOT_CORS_ORIGINS", "")
    origins = [item.strip().rstrip("/") for item in configured.split(",") if item.strip()]
    return origins or ["http://localhost:5173", "http://127.0.0.1:5173"]


# Text answers and the page's script and styles shrink to about a quarter, which is most of the first-load time.
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization", "X-JobPilot-Token"],
)


class EvidenceSelectionRequest(BaseModel):
    job_title: str = Field(min_length=1, max_length=255)
    job_description: str = Field(min_length=20, max_length=80000)
    required_skills: list[str] = Field(default_factory=list, max_length=100)
    preferred_skills: list[str] = Field(default_factory=list, max_length=100)
    max_projects: int = Field(default=3, ge=0, le=10)
    job_id: int | None = Field(default=None, description="Stored job this resume is generated for (links the version to it).")
    confirmed_skills: list[str] = Field(
        default_factory=list, max_length=50,
        description="Job skills the user explicitly confirms they have, although no verified evidence exists. Added to THIS resume only.")
    include_review_evidence_ids: list[str] = Field(
        default_factory=list, max_length=50,
        description="Evidence awaiting review that the user confirms is true; included in THIS resume only.")


# ---------------------------------------------------------------------
# Location and role filtering
# ---------------------------------------------------------------------

def _normalize_city(value: str | None) -> str:
    if not value:
        return ""

    city = value.split(",", maxsplit=1)[0]
    city = re.sub(r"\s+", " ", city).strip().casefold()
    city = city.strip(" []'\"")
    return CITY_ALIASES.get(city, city)


def _location_entries(stored_location: str | None) -> list[str]:
    if not stored_location or not stored_location.strip():
        return []

    raw = stored_location.strip()

    if raw.startswith("[") and raw.endswith("]"):
        try:
            parsed = ast.literal_eval(raw)
            if isinstance(parsed, (list, tuple)):
                entries = [
                    str(item).strip()
                    for item in parsed
                    if str(item).strip()
                ]
                if entries:
                    return entries
        except (ValueError, SyntaxError):
            pass

    return [
        re.sub(r"\s+", " ", part).strip()
        for part in re.split(r"[;|\r\n]+", raw)
        if part.strip()
    ]


def _location_display_name(entry: str) -> str:
    city_key = _normalize_city(entry)
    if city_key in CITY_DISPLAY_NAMES:
        return CITY_DISPLAY_NAMES[city_key]
    return entry.split(",", maxsplit=1)[0].strip() or entry.strip()


def _location_contains_country(
    stored_location: str | None,
    country: str,
) -> bool:
    """Return true only when a listing explicitly names this country.

    This deliberately does not treat an unqualified "Remote" role as
    India-eligible; the listing must state India somewhere in its location.
    """
    if not stored_location or not country.strip():
        return False

    country_pattern = re.compile(
        rf"\b{re.escape(country.strip())}\b",
        re.IGNORECASE,
    )
    return any(
        bool(country_pattern.search(entry))
        for entry in _location_entries(stored_location)
    )


_REMOTE_ENTRY_RE = re.compile(r"\bremote\b|work\s+from\s+anywhere|\bdistributed\b|anywhere\s+in\s+the\s+world", re.IGNORECASE)


def _is_remote_only(stored_location: str | None) -> bool:
    """True when every listed location is a remote one (a job also listing a city is not remote-only)."""
    entries = _location_entries(stored_location)
    return bool(entries) and all(_REMOTE_ENTRY_RE.search(entry) for entry in entries)


def _find_matching_location(
    stored_location: str | None,
    requested_location: str,
) -> str | None:
    requested_city = _normalize_city(requested_location)
    if not requested_city:
        return None

    # The India default includes locations explicitly in India and clearly
    # country-unrestricted remote labels. Remote roles naming another country
    # (for example, "Remote - Brazil" or "Remote, US") remain excluded.
    # This lets users see generic Remote roles, while employer-specific country
    # restrictions still need to be checked before applying.
    if requested_city == "india":
        entries = _location_entries(stored_location)

        for entry in entries:
            if re.search(r"\bindia\b", entry, re.IGNORECASE):
                return entry

        # Feeds that name a city or use a country code ("IN, TS, Hyderabad", "bengaluru") are India
        # too. Use the same rule the sync uses, so a stored job is never invisible to the filter.
        for entry in entries:
            if is_india_or_remote_eligible({"location": [entry]})[1] == "india_location":
                return entry

        unrestricted_remote_pattern = re.compile(
            r"^(?:(?:fully\s+)?remote(?:\s+(?:worldwide|globally|anywhere))?"
            r"|work\s+from\s+anywhere|anywhere\s+in\s+the\s+world)$",
            re.IGNORECASE,
        )
        if entries and all(
            unrestricted_remote_pattern.fullmatch(entry.strip())
            for entry in entries
        ):
            return entries[0]

        return None

    for entry in _location_entries(stored_location):
        if _normalize_city(entry) == requested_city:
            return entry

    return None


def _matches_requested_city(
    stored_location: str | None,
    requested_location: str,
) -> bool:
    """Compatibility helper for tests and callers that need a boolean."""
    return _find_matching_location(stored_location, requested_location) is not None


def _extract_required_experience_years(
    description: str,
) -> float | None:
    """Minimum years stated in the JD (lower bound of ranges); None if unstated."""
    return extract_minimum_experience_years(description)


def _requires_phd(description: str) -> bool:
    return requires_phd(description)


def _is_target_software_role(title: str) -> bool:
    """Return true for software-engineering title families in the default feed."""
    return matches_software_role_family(title)


def _extract_salary_lpa(description: str) -> tuple[float, float] | None:
    """Extract an explicitly stated INR LPA range; never infer undisclosed pay."""
    text = description or ""
    range_match = _LPA_RANGE_PATTERN.search(text)
    if range_match:
        low, high = (float(range_match.group(1)), float(range_match.group(2)))
        return (min(low, high), max(low, high))
    single_match = _LPA_SINGLE_PATTERN.search(text)
    if single_match:
        value = float(single_match.group(1))
        return (value, value)
    return None


def _compensation_signal(description: str) -> dict[str, Any]:
    salary = _extract_salary_lpa(description)
    if salary is None:
        return {
            "min_lpa": None,
            "max_lpa": None,
            "status": "not_disclosed",
            "target_floor_lpa": TARGET_COMPENSATION_FLOOR_LPA,
        }
    low, high = salary
    if low >= 30.0:
        signal = "target_30_plus"
    elif low >= TARGET_COMPENSATION_FLOOR_LPA:
        signal = "target_25_plus"
    elif high >= TARGET_COMPENSATION_FLOOR_LPA:
        signal = "target_possible"
    else:
        signal = "below_target"
    return {
        "min_lpa": low,
        "max_lpa": high,
        "status": signal,
        "target_floor_lpa": TARGET_COMPENSATION_FLOOR_LPA,
    }


def _is_early_career_suitable(
    title: str,
    description: str,
) -> bool:
    """Shared eligibility rule for normal search and autocomplete."""
    if early_career_title_exclusion(title) is not None:
        return False
    if _requires_phd(description):
        return False

    required_years = required_experience_years(title, description)
    if (
        required_years is not None
        and required_years > _maximum_early_career_years()
    ):
        return False

    return True


# ---------------------------------------------------------------------
# Match serialization and background cache warm-up
# ---------------------------------------------------------------------

def _serialize_match(result: Any) -> dict[str, Any]:
    return {
        "score": result.score,
        "recommendation": result.recommendation,
        "recommendation_label": RECOMMENDATION_LABELS.get(
            result.recommendation,
            "Review",
        ),
        "role_family": result.role_family,
        "seniority": result.seniority,
        "required_years": result.required_years,
        "analysis_confidence": result.analysis_confidence,
        "score_breakdown": {
            "role": result.role_score,
            "seniority": result.seniority_score,
            "experience": result.experience_score,
            "skills": result.skills_score,
            "education": result.education_score,
            "location": result.location_score,
        },
        "matched_required_skills": list(result.matched_skills),
        "missing_required_skills": list(result.missing_required_skills),
        "required_skills": list(result.required_skills),
        "matched_preferred_skills": list(result.matched_preferred_skills),
        "preferred_skills": list(result.preferred_skills),
        "required_education": list(result.required_education),
        "hard_constraints": list(result.hard_constraints),
        "reasons": list(result.reasons),
        "concerns": list(result.concerns),
        # Transparency fields (older cached rows may not have them).
        "mismatches": {k: list(v) for k, v in (getattr(result, "mismatches", None) or {}).items()},
        "weights": dict(getattr(result, "weights_used", None) or {}),
        "eligibility": {
            "status": getattr(result, "eligibility_status", None),
            "reasons": list(getattr(result, "eligibility_reasons", None) or []),
            "capped": bool(getattr(result, "eligibility_capped", False)),
        },
    }


# ---------------------------------------------------------------------
# Resume evidence helpers
# ---------------------------------------------------------------------

def _relative_display_path(path: Path) -> str:
    resolved = path.resolve()
    try:
        return str(resolved.relative_to(PROJECT_ROOT.resolve()))
    except ValueError:
        return resolved.name


def _load_evidence_store() -> dict[str, Any]:
    try:
        return MasterResumeEvidenceStore(EVIDENCE_STORE_PATH).load()
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=409,
            detail=(
                "Master resume evidence store has not been created. "
                "Run: python -m scripts.build_master_resume_store"
            ),
        ) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not read the master resume evidence store: {exc}",
        ) from exc


def _enrich_selection(selection: dict[str, Any]) -> dict[str, Any]:
    """Add preferred-skill coverage next to the selector's required-skill coverage."""
    preferred = list((selection.get("signals") or {}).get("preferred_skills") or [])
    selected_keys = {str(k).casefold() for item in selection.get("selected_evidence", []) for k in item.get("matched_preferred_skills") or []}
    review_keys = {str(k).casefold() for item in selection.get("review_queue", []) for k in item.get("matched_preferred_skills") or []}
    coverage = selection.setdefault("coverage", {})
    coverage["preferred_skills"] = len(preferred)
    coverage["preferred_verified_covered"] = [x for x in preferred if x.casefold() in selected_keys]
    coverage["preferred_awaiting_evidence_review"] = [x for x in preferred if x.casefold() not in selected_keys and x.casefold() in review_keys]
    coverage["preferred_not_found_in_evidence"] = [x for x in preferred if x.casefold() not in selected_keys and x.casefold() not in review_keys]
    return selection


def _apply_resume_choices(
    selection: dict[str, Any],
    store: dict[str, Any],
    request: "EvidenceSelectionRequest",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply the explicit per-resume choices made by the user. Works on copies; the master is never changed.

    - confirmed_skills: skills the job lists that the user says they really have. They become
      user-confirmed skill entries on THIS resume only and are labelled as added by the user.
    - include_review_evidence_ids: unverified evidence the user confirms is true.
    """
    job_skills = {skill.casefold(): skill for skill in list(request.required_skills) + list(request.preferred_skills)}
    unknown = [skill for skill in request.confirmed_skills if skill.casefold() not in job_skills]
    if unknown:
        raise HTTPException(status_code=422, detail="You can only confirm skills the job lists: " + ", ".join(unknown))
    if not request.confirmed_skills and not request.include_review_evidence_ids:
        return selection, store

    selection = copy.deepcopy(selection)
    store = copy.deepcopy(store)
    coverage = selection.setdefault("coverage", {})
    required_keys = {skill.casefold() for skill in request.required_skills}
    covered_keys = {x.casefold() for x in coverage.get("verified_covered", [])} | {x.casefold() for x in coverage.get("preferred_verified_covered", [])}

    def mark_covered(skill: str) -> None:
        required = skill.casefold() in required_keys
        key = "verified_covered" if required else "preferred_verified_covered"
        if skill.casefold() not in {x.casefold() for x in coverage.get(key, [])}:
            coverage.setdefault(key, []).append(skill)
        pending = ("awaiting_evidence_review", "not_found_in_evidence") if required else ("preferred_awaiting_evidence_review", "preferred_not_found_in_evidence")
        for list_name in pending:
            coverage[list_name] = [x for x in coverage.get(list_name, []) if x.casefold() != skill.casefold()]

    for skill in request.confirmed_skills:
        original = job_skills[skill.casefold()]
        if original.casefold() in covered_keys:
            continue  # already backed by verified evidence
        # The id must be unique per skill: stripping symbols alone turned both "C++" and "C#" into "c", the second
        # record replaced the first, and generation failed with "selection report is stale". A short hash of the
        # exact name keeps every skill apart.
        evidence_id = ("user-confirmed-skill-" + re.sub(r"[^a-z0-9]+", "-", original.casefold()).strip("-") + "-"
                       + hashlib.sha1(original.casefold().encode("utf-8")).hexdigest()[:8])
        record = {
            "evidence_id": evidence_id, "category": "skill", "title": original,
            "statement": f"Listed skill {original}",
            "source": {"file": "your confirmation for this resume", "section": "skills", "text": original},
            "metadata": {}, "review": {"status": "verified", "user_verified": True},
        }
        store.setdefault("evidence", []).append(record)
        required = original.casefold() in required_keys
        selection.setdefault("selected_evidence", []).append({
            **record, "score": 5, "reason": ["You confirmed you have this skill (added to this resume only)"],
            "matched_required_skills": [original] if required else [],
            "matched_preferred_skills": [] if required else [original],
            "user_verified": True, "eligible_for_resume": True, "user_confirmed": True,
        })
        mark_covered(original)

    queue = {item.get("evidence_id"): item for item in selection.get("review_queue", [])}
    store_records = {item.get("evidence_id"): item for item in store.get("evidence", [])}
    for evidence_id in request.include_review_evidence_ids:
        item, record = queue.get(evidence_id), store_records.get(evidence_id)
        if item is None or record is None:
            raise HTTPException(status_code=422, detail=f"Evidence {evidence_id} is not awaiting review for this job.")
        record["review"] = {**(record.get("review") or {}), "status": "verified", "user_verified": True}
        selection["selected_evidence"].append({**item, "user_verified": True, "eligible_for_resume": True, "user_confirmed": True})
        selection["review_queue"] = [x for x in selection["review_queue"] if x.get("evidence_id") != evidence_id]
        for skill in list(item.get("matched_required_skills") or []) + list(item.get("matched_preferred_skills") or []):
            mark_covered(skill)

    selection["counts"] = {**selection.get("counts", {}), "verified_selected": len(selection["selected_evidence"]),
                           "unverified_relevant_for_review": len(selection.get("review_queue", []))}
    return selection, store


def _select_evidence(
    request: EvidenceSelectionRequest,
) -> dict[str, Any]:
    try:
        selector = ResumeEvidenceSelector(EVIDENCE_STORE_PATH)
        return _enrich_selection(selector.select_for_job(
            job_title=request.job_title,
            job_description=request.job_description,
            required_skills=request.required_skills,
            preferred_skills=request.preferred_skills,
            max_projects=request.max_projects,
        ))
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=409,
            detail=(
                "Master resume evidence store is missing. "
                "Build it before selecting evidence."
            ),
        ) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Could not select resume evidence: {exc}",
        ) from exc


# ---------------------------------------------------------------------
# Root, health and dashboard
# ---------------------------------------------------------------------

# The web page. After `npm run build` (done by Start JobPilot.bat) the API serves it, so the whole app
# is one program at one address. Without a build, the root only describes the API.
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


def _frontend_built() -> bool:
    return (FRONTEND_DIST / "index.html").is_file()


@app.get("/", response_model=None)
def root(request: Request) -> Response | dict[str, str]:
    if _frontend_built() and "text/html" in request.headers.get("accept", ""):
        return FileResponse(FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-cache"})  # always check for a new build
    return {
        "application": "JobPilot",
        "status": "running",
        "docs": "/docs",
        "health": "/api/health",
    }


@app.get("/api/health")
def health(db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        db.execute(select(1))
        jobs_count = int(
            db.scalar(select(func.count()).select_from(Job)) or 0
        )
        companies_count = int(
            db.scalar(select(func.count()).select_from(Company)) or 0
        )
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail="The API cannot query the JobPilot database.",
        ) from exc

    return {
        "status": "ok",
        "database": "connected",
        "jobs_available": jobs_count,
        "companies_available": companies_count,
        "demo": os.getenv("JOBPILOT_DEMO") == "1",
    }


@app.get("/api/sources/health")
def source_health(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Read-only coverage view: every registry company with its source state.

    States come from data/target_companies.json (what is configured and
    verified) combined with recorded fetch history. Nothing is written here.
    """
    try:
        companies = load_registry_companies()
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail="The company source registry could not be read.",
        ) from exc
    try:
        rows = load_health_rows(db)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail="The API cannot read source health history.",
        ) from exc
    return build_health_report(companies, rows)


@app.get("/api/sync/summary")
def sync_summary(
    days: int = Query(7, ge=1, le=90, description="Look-back window in days (7 = weekly, 1 = daily)."),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """What changed in the stored jobs recently: new, updated, reactivated and removed.

    Read-only, computed from the job version history so each event is reported once.
    """
    try:
        return build_change_summary(db, days=days, limit=limit)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail="The API cannot read the job change history.",
        ) from exc


@app.get("/api/dashboard/stats")
def dashboard_stats(db: Session = Depends(get_db)) -> dict[str, Any]:
    total_jobs = int(
        db.scalar(select(func.count()).select_from(Job)) or 0
    )
    active_jobs = int(
        db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.is_active.is_(True), job_review.not_hidden_clause())
        ) or 0
    )
    needs_review = int(
        db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.is_active.is_(True), job_review.scope_clause("review"))
        ) or 0
    )
    total_companies = int(
        db.scalar(select(func.count()).select_from(Company)) or 0
    )

    source_rows = db.execute(
        select(Job.source, func.count(Job.id))
        .group_by(Job.source)
        .order_by(func.count(Job.id).desc())
    ).all()

    experience_rows = db.execute(
        select(Job.experience_level, func.count(Job.id))
        .group_by(Job.experience_level)
        .order_by(func.count(Job.id).desc())
    ).all()

    return {
        "total_jobs": total_jobs,
        "active_jobs": active_jobs,
        "needs_review_jobs": needs_review,
        "inactive_jobs": total_jobs - active_jobs - needs_review,
        "total_companies": total_companies,
        "jobs_by_source": [
            {"source": source or "unknown", "count": int(count)}
            for source, count in source_rows
        ],
        "jobs_by_experience_level": [
            {
                "experience_level": level or "unknown",
                "count": int(count),
            }
            for level, count in experience_rows
        ],
    }


# ---------------------------------------------------------------------
# Searchable company directory
# ---------------------------------------------------------------------

@app.get("/api/companies/coverage")
def company_coverage(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Every company JobPilot knows (all registry companies plus any with stored jobs), with an honest line
    on what you can expect: how many jobs show, how many wait for review, or why there are none.

    This feeds the Company filter, so a company never silently disappears from the list.
    """
    counts: dict[str, dict[str, int]] = {}
    rows = db.execute(
        select(Company.name, func.count(Job.id), func.sum(case((job_review.scope_clause("review"), 1), else_=0)))
        .join(Job, Job.company_id == Company.id)
        .where(Job.is_active.is_(True), job_review.confirmed_clause(db),  # the same "seen recently" rule as the job list
               job_review.not_hidden_clause() | job_review.scope_clause("review"))
        .group_by(Company.name)
    ).all()
    for name, total, review in rows:
        review = int(review or 0)
        counts[name] = {"shown": int(total or 0) - review, "review": review}

    try:
        health = {item["name"]: item for item in build_health_report(load_registry_companies(), load_health_rows(db))["items"]}
    except (OSError, ValueError, SQLAlchemyError):
        health = {}
    if os.getenv("JOBPILOT_DEMO") == "1":
        health = {}  # the demo lists only its own invented companies, not the real company list

    def note_for(name: str, shown: int, review: int) -> str:
        info = health.get(name)
        if shown or review:
            parts = [f"{shown} job{'s' if shown != 1 else ''}"]
            if review:
                parts.append(f"{review} to review")
            return ", ".join(parts)
        if info is None:
            return "No jobs stored"
        state = info["state"]
        if state == "active":
            if info["never_fetched"]:
                return "Not read yet: press Update jobs now"
            raw = info.get("raw_jobs")
            why = ", ".join(f"{item['count']} {item['label']}" for item in (info.get("why_excluded") or [])[:3])
            if raw is None:
                return "Read, but no job fits your rules"
            return f"{raw} jobs read, none fit your rules" + (f" ({why})" if why else "")
        if state in ("discovered", "awaiting_validation", "configured", "verified"):
            return "No public job list JobPilot can read yet (use Add a job by link)"
        return "Source unavailable right now"

    names = set(counts) | set(health)
    items = []
    for name in sorted(names, key=str.casefold):
        c = counts.get(name, {"shown": 0, "review": 0})
        info = health.get(name) or {}
        items.append({"name": name, "shown": c["shown"], "review": c["review"], "state": info.get("state"),
                      "in_registry": name in health, "note": note_for(name, c["shown"], c["review"]),
                      "why_excluded": info.get("why_excluded") or [], "raw_jobs": info.get("raw_jobs")})
    items.sort(key=lambda item: (-(item["shown"] + item["review"]), item["name"].casefold()))
    return {"items": items}


@app.get("/api/companies")
def list_companies(
    q: str | None = Query(default=None, max_length=200),
    active_only: bool = True,
    limit: int = Query(default=500, ge=1, le=1000),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    active_count = func.sum(
        case((Job.is_active.is_(True), 1), else_=0)
    )

    statement = (
        select(
            Company.id,
            Company.name,
            Company.website,
            Company.careers_url,
            func.count(Job.id).label("job_count"),
            active_count.label("active_job_count"),
            func.group_concat(func.distinct(Job.source)).label("sources"),
        )
        .outerjoin(Job, Job.company_id == Company.id)
        .group_by(
            Company.id,
            Company.name,
            Company.website,
            Company.careers_url,
        )
        .order_by(Company.name.asc())
    )

    if q and q.strip():
        statement = statement.where(
            Company.name.ilike(f"%{q.strip()}%")
        )

    items: list[dict[str, Any]] = []

    for row in db.execute(statement).all():
        job_count = int(row.job_count or 0)
        active_job_count = int(row.active_job_count or 0)

        if job_count == 0 or (active_only and active_job_count == 0):
            continue

        items.append(
            {
                "id": row.id,
                "name": row.name,
                "website": row.website,
                "careers_url": row.careers_url,
                "job_count": job_count,
                "active_job_count": active_job_count,
                "source_types": sorted(
                    part.strip()
                    for part in (row.sources or "").split(",")
                    if part.strip()
                ),
            }
        )

    return {
        "items": items[:limit],
        "total": len(items),
        "limit": limit,
        "active_only": active_only,
    }


# ---------------------------------------------------------------------
# Searchable location directory
# ---------------------------------------------------------------------

@app.get("/api/locations")
def list_locations(
    q: str | None = Query(default=None, max_length=200),
    active_only: bool = True,
    limit: int = Query(default=500, ge=1, le=1000),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    statement = select(Job.id, Job.location).where(job_review.not_hidden_clause())
    if active_only:
        statement = statement.where(Job.is_active.is_(True))

    rows = db.execute(statement).all()
    job_ids_by_city: dict[str, set[int]] = {}
    display_by_city: dict[str, str] = {}
    india_job_ids: set[int] = set()

    for job_id, stored_location in rows:
        if _location_contains_country(stored_location, "India"):
            india_job_ids.add(int(job_id))

        for entry in _location_entries(stored_location):
            city_key = _normalize_city(entry)
            if not city_key:
                continue

            display = CITY_DISPLAY_NAMES.get(
                city_key,
                _location_display_name(entry),
            )
            display_by_city.setdefault(city_key, display)
            job_ids_by_city.setdefault(city_key, set()).add(int(job_id))

    items: list[dict[str, Any]] = []
    for city_key, job_ids in job_ids_by_city.items():
        name = display_by_city[city_key]

        if q and q.strip():
            needle = q.strip().casefold()
            if needle not in name.casefold() and needle not in city_key:
                continue

        items.append(
            {
                "city": name,
                "value": name,
                "job_count": len(job_ids),
            }
        )

    # Offer a country-level India option so the UI can default to India while
    # retaining the explicit "All locations" option for global searches.
    # Respect text search for directory queries such as ?q=hyderabad.
    if india_job_ids and (
        not q
        or not q.strip()
        or q.strip().casefold() in "india"
    ):
        items.append(
            {
                "city": "India",
                "value": "India",
                "job_count": len(india_job_ids),
            }
        )

    items.sort(
        key=lambda item: (
            0 if item["city"].casefold() == "india" else 1,
            -item["job_count"],
            item["city"].casefold(),
        )
    )

    return {
        "items": items[:limit],
        "total": len(items),
        "active_only": active_only,
    }


# ---------------------------------------------------------------------
# Company-aware, filter-aware job autocomplete
# ---------------------------------------------------------------------

@app.get("/api/job-suggestions")
def job_suggestions(
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=8, ge=1, le=20),
    career_level: Literal["early", "all"] = Query(default="early"),
    role_scope: Literal["software_engineering", "all"] = Query(default="software_engineering"),
    company: str | None = Query(default=None, max_length=200),
    location: str | None = Query(default=None, max_length=200),
    source: str | None = Query(default=None, max_length=100),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    Suggest job titles by searching both job titles and company names.

    The selected company, location, source and career-level filters are
    applied before a title is presented, so autocomplete does not
    recommend a role that the corresponding filtered search will exclude.
    """
    query = q.strip()

    if len(query) < 2:
        return {"query": query, "items": []}

    pattern = f"%{query}%"
    filters = [
        Job.is_active.is_(True),
        job_review.not_hidden_clause(),
        job_review.confirmed_clause(db),
        or_(
            Job.title.ilike(pattern),
            Company.name.ilike(pattern),
        ),
    ]

    if company and company.strip():
        filters.append(Company.name.ilike(f"%{company.strip()}%"))

    if source and source.strip():
        filters.append(Job.source == source.strip())

    statement = (
        select(Job, Company)
        .join(Company, Job.company_id == Company.id)
        .where(*filters)
        .order_by(Job.title.asc(), Company.name.asc())
        .limit(5000)
    )

    grouped: dict[str, dict[str, Any]] = {}
    query_lower = query.casefold()

    for job, company_obj in db.execute(statement).all():
        if location and location.strip():
            if _find_matching_location(job.location, location) is None:
                continue

        if career_level == "early" and not _is_early_career_suitable(
            job.title,
            job.description or "",
        ):
            continue

        if role_scope == "software_engineering" and not _is_target_software_role(job.title):
            continue

        clean_title = (job.title or "").strip()
        clean_company = (company_obj.name or "").strip()

        if not clean_title:
            continue

        key = clean_title.casefold()

        if key not in grouped:
            grouped[key] = {
                "title": clean_title,
                "count": 0,
                "companies": set(),
                "matched_by": set(),
            }

        item = grouped[key]
        item["count"] += 1

        if clean_company:
            item["companies"].add(clean_company)

        # Track whether the query matched the title or company name.
        # The frontend uses this to preserve company-search intent.
        if query_lower in clean_title.casefold():
            item["matched_by"].add("title")

        if query_lower in clean_company.casefold():
            item["matched_by"].add("company")

    results = list(grouped.values())

    results.sort(
        key=lambda item: (
            not item["title"].casefold().startswith(query_lower),
            query_lower not in item["title"].casefold(),
            -item["count"],
            item["title"].casefold(),
        )
    )

    return {
        "query": query,
        "items": [
            {
                "title": item["title"],
                "count": item["count"],
                "companies": sorted(item["companies"]),
                "matched_by": sorted(item["matched_by"]),
            }
            for item in results[:limit]
        ],
    }


# ---------------------------------------------------------------------
# Job search and persistent match cache
# ---------------------------------------------------------------------

# A job counts as "new" when JobPilot first saw it in the last few days.
NEW_JOB_DAYS = 3


@app.get("/api/jobs")
def list_jobs(
    q: str | None = Query(default=None, max_length=200),
    company: str | None = Query(default=None, max_length=200),
    location: str | None = Query(default=None, max_length=200),
    source: str | None = Query(default=None, max_length=100),
    active_only: bool = True,
    career_level: Literal["early", "all"] = Query(default="early"),
    role_scope: Literal["software_engineering", "all"] = Query(default="software_engineering"),
    compensation_filter: Literal["target_or_unknown", "target_only", "all"] = Query(
        default="all", description="Optional. Pay is information only, so the default shows every salary level."),
    new_only: bool = Query(default=False, description="Only jobs first seen in the last NEW_JOB_DAYS days."),
    review_scope: Literal["main", "remote", "review", "dismissed"] = Query(
        default="main",
        description=("main = office and hybrid jobs, remote = remote-only jobs you could work from India, "
                     "review = jobs waiting for your Accept/Dismiss, dismissed = jobs you dismissed."),
    ),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    # Use the engine attached to this request's session; tests may override it.
    request_engine = db.get_bind()
    ensure_match_cache_table(request_engine)

    filters = [job_review.scope_clause(review_scope)]

    if active_only:
        filters.append(Job.is_active.is_(True))
        filters.append(job_review.confirmed_clause(db))

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Job.title.ilike(pattern),
                Job.description.ilike(pattern),
                Company.name.ilike(pattern),
            )
        )

    if company and company.strip():
        filters.append(Company.name.ilike(f"%{company.strip()}%"))

    if source and source.strip():
        filters.append(Job.source == source.strip())

    if new_only:
        filters.append(Job.first_seen_at >= datetime.utcnow() - timedelta(days=NEW_JOB_DAYS))

    statement = (
        select(Job, Company)
        .join(Company, Job.company_id == Company.id)
        .where(*filters)
        .order_by(Job.last_seen_at.desc(), Job.id.desc())
    )

    candidates: list[tuple[Job, Company, str | None, int]] = []

    for job, company_obj in db.execute(statement).all():
        matched_location = None

        remote_only = _is_remote_only(job.location)
        if review_scope == "remote":
            # Remote jobs have their own section: they are not tied to a city, so the location
            # filter does not apply, but foreign-only remote jobs ("Remote US") never show.
            posting = {"location": _location_entries(job.location), "title": job.title, "description": job.description}
            if not remote_only or not is_india_or_remote_eligible(posting)[0]:
                continue
            matched_location = job.location
        elif remote_only:
            continue  # kept out of the office/hybrid lists on purpose
        elif location and location.strip():
            matched_location = _find_matching_location(
                job.location,
                location,
            )
            if matched_location is None:
                continue

        if career_level == "early" and not _is_early_career_suitable(
            job.title,
            job.description or "",
        ):
            continue

        if role_scope == "software_engineering" and not _is_target_software_role(job.title):
            continue

        compensation = _compensation_signal(job.description or "")
        if compensation_filter == "target_only" and compensation["status"] not in {"target_25_to_30", "target_30_plus"}:
            continue
        if compensation_filter == "target_or_unknown" and compensation["status"] == "below_target":
            continue

        direct_title_match = int(
            bool(
                q
                and q.strip()
                and q.strip().casefold() in job.title.casefold()
            )
        )

        candidates.append(
            (job, company_obj, matched_location, direct_title_match)
        )

    total = len(candidates)
    profile = _candidate_profile()
    profile_hash = profile_fingerprint(profile)

    cached_matches = load_cached_matches(
        db,
        (row[0] for row in candidates),
        profile_hash,
    )

    # Score every job before cutting pages. Ordering page 1 by date and page 2 by score showed some jobs
    # twice and never showed others. Scores are cached, so this costs time only for new or changed jobs.
    matcher: JobMatcher | None = None
    for job, _, _, _ in candidates:
        job_id = int(job.id)
        if job_id not in cached_matches:
            matcher = matcher or JobMatcher(candidate_profile=profile)
            cached_matches[job_id] = _serialize_match(matcher.match(job))
            save_cached_match(db, job, profile_hash, cached_matches[job_id])
    if matcher is not None:
        db.commit()

    ranked = [
        (job, company_obj, matched_location, title_match, cached_matches[int(job.id)])
        for job, company_obj, matched_location, title_match in candidates
    ]
    ranked.sort(
        key=lambda row: (
            float(row[4].get("score", 0)),
            row[3],
            row[0].last_seen_at.isoformat() if row[0].last_seen_at else "",
            row[0].id or 0,
        ),
        reverse=True,
    )
    page_results = ranked[offset:offset + limit]

    items: list[dict[str, Any]] = []
    review_rows = {
        row.job_id: row
        for row in db.scalars(
            select(JobReview).where(JobReview.job_id.in_([int(row[0].id) for row in page_results]))
        ).all()
    } if page_results else {}

    for job, company_obj, matched_location, _, match_data in page_results:
        items.append(
            {
                "review": job_review.describe(review_rows.get(job.id)),
                "is_new": bool(job.first_seen_at and job.first_seen_at.replace(tzinfo=None) >= datetime.utcnow() - timedelta(days=NEW_JOB_DAYS)),
                "id": job.id,
                "external_id": job.external_id,
                "title": job.title,
                "company": {
                    "id": company_obj.id,
                    "name": company_obj.name,
                },
                "location": matched_location or job.location,
                "all_locations": job.location,
                "url": job.url,
                "description": job.description,
                "source": job.source,
                "experience_level": job.experience_level,
                "employment_type": job.employment_type,
                "compensation": _compensation_signal(job.description or ""),
                "posted_at": (
                    job.posted_at.isoformat() if job.posted_at else None
                ),
                "first_seen_at": (
                    job.first_seen_at.isoformat()
                    if job.first_seen_at
                    else None
                ),
                "last_seen_at": (
                    job.last_seen_at.isoformat()
                    if job.last_seen_at
                    else None
                ),
                "is_active": job.is_active,
                "match": match_data,
            }
        )

    return {
        "items": items,
        "pagination": {
            "limit": limit,
            "offset": offset,
            "total": total,
            "has_more": offset + len(items) < total,
        },
        "filters": {
            "q": q,
            "company": company,
            "location": location,
            "location_mode": (
                (
                    "explicit_country_match"
                    if _normalize_city(location) == "india"
                    else "match_any_listed_city"
                )
                if location and location.strip()
                else None
            ),
            "source": source,
            "active_only": active_only,
            "career_level": career_level,
            "role_scope": role_scope,
            "compensation_filter": compensation_filter,
            "review_scope": review_scope,
            "target_compensation_floor_lpa": TARGET_COMPENSATION_FLOOR_LPA,
            "maximum_required_years": (
                _maximum_early_career_years()
                if career_level == "early"
                else None
            ),
            "candidate_experience_years": _candidate_experience_years(),
            "sort": "candidate_match_score_descending",
        },
        "match_cache": {"ready": True, "pending_jobs": 0, "scheduled_jobs": 0},
    }


@app.get("/api/recommendations")
def recommendations(
    limit: int = Query(20, ge=1, le=50, description="How many opportunities to return."),
    sort: Literal["opportunity", "score", "newest", "company", "location", "experience", "salary"] = "opportunity",
    include_skip: bool = Query(False, description="Also list jobs whose next action is Skip."),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The best current opportunities with a next action, plus the skill gaps they share.

    Candidates are active software jobs in India that fit the early-career policy. The rule-based
    match and eligibility decide the action; freshness, company priority and disclosed pay only rank.
    """
    ensure_match_cache_table(db.get_bind())
    rows = db.execute(
        select(Job, Company).join(Company, Company.id == Job.company_id).where(
            Job.is_active.is_(True), job_review.not_hidden_clause(), job_review.confirmed_clause(db)
        )
    ).all()
    candidates = [
        (job, company_obj, _find_matching_location(job.location, "India"))
        for job, company_obj in rows
        if _is_target_software_role(job.title)
        and _is_early_career_suitable(job.title, job.description or "")
        and _find_matching_location(job.location, "India") is not None
    ]

    profile = _candidate_profile()
    profile_hash = profile_fingerprint(profile)
    cached = load_cached_matches(db, [job for job, _, _ in candidates], profile_hash)
    matcher: JobMatcher | None = None
    try:
        priorities = {str(c.get("name")): c.get("priority") for c in load_registry_companies()}
    except (OSError, ValueError):
        priorities = {}

    items: list[dict[str, Any]] = []
    for job, company_obj, matched_location in candidates:
        match_data = cached.get(int(job.id))
        if match_data is None:
            matcher = matcher or JobMatcher(candidate_profile=profile)
            match_data = _serialize_match(matcher.match(job))
            save_cached_match(db, job, profile_hash, match_data)
        compensation = _compensation_signal(job.description or "")
        opportunity = score_opportunity(
            match=match_data,
            posted_at=job.posted_at,
            first_seen_at=job.first_seen_at,
            company_priority=priorities.get(company_obj.name),
            compensation=compensation,
        )
        items.append({
            "id": job.id,
            "title": job.title,
            "company": company_obj.name,
            "location": matched_location,
            "url": job.url,
            "posted_at": job.posted_at.isoformat() if job.posted_at else None,
            "first_seen_at": job.first_seen_at.isoformat() if job.first_seen_at else None,
            "match_score": match_data.get("score"),
            "match_recommendation": match_data.get("recommendation_label"),
            "required_years": match_data.get("required_years"),
            "missing_required_skills": list(match_data.get("missing_required_skills") or []),
            "matched_required_skills": list(match_data.get("matched_required_skills") or []),
            "mismatches": match_data.get("mismatches") or {},
            "eligibility": match_data.get("eligibility") or {},
            "compensation": compensation,
            **opportunity,
        })
    db.commit()

    by_action = {action: 0 for action in OPPORTUNITY_ACTIONS}
    for item in items:
        by_action[item["action"]] += 1
    gap = skill_gap_report(items)

    visible = items if include_skip else [item for item in items if item["action"] != "skip"]
    sort_keys: dict[str, Any] = {
        "opportunity": lambda i: (-i["opportunity_score"], i["id"]),
        "score": lambda i: (-(i["match_score"] or 0), i["id"]),
        "newest": lambda i: (i["posted_at"] or i["first_seen_at"] or "", i["id"]),
        "company": lambda i: (i["company"].lower(), -i["opportunity_score"]),
        "location": lambda i: ((i["location"] or "").lower(), -i["opportunity_score"]),
        "experience": lambda i: (i["required_years"] is None, i["required_years"] or 0, -i["opportunity_score"]),
        "salary": lambda i: (i["compensation"].get("min_lpa") is None, -(i["compensation"].get("min_lpa") or 0), -i["opportunity_score"]),
    }
    visible.sort(key=sort_keys[sort], reverse=(sort == "newest"))
    return {
        "items": visible[:limit],
        "sort": sort,
        "summary": {"considered": len(items), "by_action": by_action, "shown": min(limit, len(visible))},
        "skill_gap": gap,
    }


@app.get("/api/jobs/compare")
def compare_jobs(
    ids: str = Query(..., description="Comma-separated job ids, 2 to 4 (for example 12,15,40)."),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Compare several jobs side by side using their match data (computed and cached if missing)."""
    try:
        job_ids = list(dict.fromkeys(int(part) for part in ids.split(",") if part.strip()))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="ids must be comma-separated integers.") from exc
    if not 2 <= len(job_ids) <= 4:
        raise HTTPException(status_code=422, detail="Choose between 2 and 4 different jobs to compare.")

    ensure_match_cache_table(db.get_bind())
    jobs = {job.id: job for job in db.scalars(select(Job).where(Job.id.in_(job_ids))).all()}
    missing = [job_id for job_id in job_ids if job_id not in jobs]
    if missing:
        raise HTTPException(status_code=404, detail=f"Job(s) not found: {', '.join(map(str, missing))}.")

    profile = _candidate_profile()
    profile_hash = profile_fingerprint(profile)
    cached = load_cached_matches(db, list(jobs.values()), profile_hash)
    matcher: JobMatcher | None = None
    entries: list[dict[str, Any]] = []
    for job_id in job_ids:
        job = jobs[job_id]
        match_data = cached.get(job_id)
        if match_data is None:
            matcher = matcher or JobMatcher(candidate_profile=profile)
            match_data = _serialize_match(matcher.match(job))
            save_cached_match(db, job, profile_hash, match_data)
        company_obj = db.get(Company, job.company_id)
        entries.append({
            "id": job.id,
            "title": job.title,
            "company": company_obj.name if company_obj else None,
            "location": job.location,
            "url": job.url,
            "compensation": _compensation_signal(job.description or ""),
            "match": match_data,
        })
    db.commit()
    return build_comparison(entries)


@app.post("/api/jobs/{job_id}/verify-open")
def verify_job_open(job_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Check against the employer's own career source whether this job is still listed.

    Re-reads the job's source (list only). A job is closed only when the source answered
    normally and no longer lists it; any failure or doubtful answer leaves the job untouched.
    """
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job with ID {job_id} was not found.")
    company_obj = db.get(Company, job.company_id)
    entry = next((c for c in load_registry_companies() if c.get("name") == (company_obj.name if company_obj else None)), None)
    integration = (entry or {}).get("integration") or {}

    def answer(status: str, reason: str) -> dict[str, Any]:
        return {"job_id": job.id, "status": status, "reason": reason, "is_active": job.is_active,
                "last_seen_at": job.last_seen_at.isoformat() if job.last_seen_at else None,
                "checked_at": datetime.utcnow().isoformat()}

    def settle(status: str, reason: str) -> dict[str, Any]:
        repository = JobRepository(db)
        if status == JOB_OPEN:
            repository.confirm_open(job)
        elif status == JOB_CLOSED:
            repository.mark_closed(job)
        db.commit()
        return answer(status, reason)

    source = job.source or ""

    # 1. A job from a remote job board is checked against THAT board, never against the company's own career
    #    page (it is not listed there, which used to make every such job look closed).
    if source.startswith("remote_board:"):
        from app.collectors.remote_boards import COLLECTORS

        board = source.split(":", 1)[1]
        if board not in COLLECTORS:
            return answer(JOB_UNKNOWN, f"JobPilot does not know the job board '{board}', so it cannot be checked there.")
        try:
            collector = COLLECTORS[board](fetch_details=False)
            listed = collector.collect()
            found = bool(job.external_id) and any(str(item.get("external_id")) == job.external_id for item in listed)
            if not found and job.external_id and hasattr(collector, "find_listed"):
                found = collector.find_listed(job.title, job.external_id)
        except Exception as exc:  # noqa: BLE001 - any source problem must leave the job untouched
            return answer(JOB_UNKNOWN, f"The job board could not be read right now ({type(exc).__name__}: {str(exc)[:120]}); the job was left unchanged.")
        if found:
            return settle(JOB_OPEN, f"The job is still listed on {board}.")
        # A board feed holds only recent postings, so "not found" is never proof that the job closed.
        return answer(JOB_UNKNOWN, f"{board} did not show this job just now. Its feed holds only recent postings, "
                                   "so this does not prove the job closed. Open the original posting to check.")

    # 2. Google has no per-job lookup in its list feed, so read the job's own page instead.
    if source == "google_careers":
        from urllib.parse import urlparse

        import requests

        if urlparse(job.url or "").hostname not in {"www.google.com", "google.com", "careers.google.com"}:
            return answer(JOB_UNKNOWN, "This job's link is not a Google careers page, so it cannot be checked.")
        try:
            page = requests.get(job.url, timeout=30, headers={"User-Agent": "Mozilla/5.0 (JobPilot personal job check)"})
        except requests.RequestException as exc:
            return answer(JOB_UNKNOWN, f"Google's career site could not be reached ({type(exc).__name__}); the job was left unchanged.")
        return settle(*classify_google_page(page.status_code, page.text))

    # 3. A company connector, but only when it is the connector that produced this job.
    if entry is not None and integration.get("provider") and integration.get("settings"):
        from scripts.sync_target_companies import _build_collector  # lazy: keeps the API importable without the scripts folder

        try:
            fetched = _build_collector(job_list_only(entry)).collect()
        except Exception as exc:  # noqa: BLE001
            return answer(JOB_UNKNOWN, f"The source could not be read right now ({type(exc).__name__}: {str(exc)[:120]}); the job was left unchanged.")
        fetched_sources = {str(item.get("source") or integration.get("provider")) for item in fetched}
        if source in fetched_sources:
            fetched_ids = {str(item.get("external_id")) for item in fetched if item.get("external_id") not in (None, "")}
            stored_active = int(db.scalar(select(func.count()).select_from(Job).where(
                Job.company_id == job.company_id, Job.source == job.source, Job.is_active.is_(True))) or 0)
            return settle(*decide_job_status(external_id=job.external_id, fetched_ids=fetched_ids, stored_active_count=stored_active))
        # Otherwise this job did not come from the company's career connector; fall through to its own page.

    # 4. Anything else (a saved link, a job added from an email, a company with no connector): read the job's own page.
    from app.services.job_import import ImportError_, check_public_https

    import requests

    try:
        url = check_public_https(job.url or "")
        page = _page_get(url, headers={"User-Agent": "Mozilla/5.0 (JobPilot personal job check)"}, timeout=30)
    except ImportError_ as exc:
        return answer(JOB_UNKNOWN, f"This job's link cannot be checked ({exc}). Open the original posting to check.")
    except requests.RequestException as exc:
        return answer(JOB_UNKNOWN, f"The job's page could not be reached ({type(exc).__name__}); the job was left unchanged.")
    return settle(*classify_job_page(page.status_code, page.text, job.title or ""))


# Replaced in tests so no real page is fetched.
def _page_get(url: str, **kwargs: Any) -> Any:
    import requests

    return requests.get(url, **kwargs)


@app.post("/api/sync/start", status_code=202)
def start_job_update() -> dict[str, Any]:
    """Update jobs now: every company career page (closing jobs that were taken down), then the remote boards.

    Runs in the background; poll GET /api/sync/status. Only one update runs at a time.
    """
    if not sync_runner.start():
        raise HTTPException(status_code=409, detail="A job update is already running.")
    return sync_runner.status()


@app.get("/api/sync/status")
def job_update_status() -> dict[str, Any]:
    return sync_runner.status()


class ImportLinkRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2000)


@app.post("/api/jobs/import-link", status_code=201)
def import_job_from_link(request: ImportLinkRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Add one job from its page link (for a referral at a company with no public job list).

    Reads only that page. Returns 422 with a readable reason when the page cannot be read.
    """
    try:
        details = fetch_job(request.url)
    except ImportError_ as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _store_imported_job(db, details)


def _store_imported_job(db: Session, details: dict[str, Any]) -> dict[str, Any]:
    repository = JobRepository(db)
    company = repository.get_or_create_company(details["company"], source_type="imported_link")
    outcome = repository.upsert_job_detailed(company, {
        "source": "imported_link", "external_id": details["external_id"], "title": details["title"],
        "location": details["location"], "url": details["url"], "description": details["description"] or details["title"],
        "employment_type": details.get("employment_type"), "posted_at": details.get("posted_at"),
    })
    db.commit()
    return {"job_id": outcome.job.id, "created": outcome.created, "title": details["title"], "company": details["company"],
            "location": details["location"], "url": details["url"]}


class ImportPageRequest(BaseModel):
    """A job read by the browser extension from the page you are viewing."""

    url: str = Field(min_length=8, max_length=2000)
    title: str = Field(min_length=2, max_length=255)
    company: str = Field(min_length=1, max_length=255)
    location: list[str] = Field(default_factory=list, max_length=20)
    description: str = Field(default="", max_length=20000)
    external_id: str | None = Field(default=None, max_length=255)
    confidence: Literal["structured", "page_text"] = "structured"


@app.post("/api/jobs/import-page", status_code=201)
def import_job_from_page(request: ImportPageRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Save a job the extension read from your open tab (works behind logins and script-rendered pages).

    Only https pages on a public host are accepted. Nothing is fetched here: the details come from the extension.
    """
    from urllib.parse import urlparse

    parsed = urlparse(request.url.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host or host in {"localhost"} or host.endswith(".local") or host.replace(".", "").isdigit():
        raise HTTPException(status_code=422, detail="Only an https job page on a public website can be saved.")
    import hashlib

    from app.services.job_import import clean_company

    company = clean_company(request.company) or request.company.strip()
    external_id = (request.external_id or "").strip() or hashlib.sha1(request.url.strip().encode("utf-8")).hexdigest()[:16]
    locations = [place.strip() for place in request.location if place.strip()]
    return _store_imported_job(db, {
        "title": request.title.strip(), "company": company, "location": locations, "url": request.url.strip(),
        "description": request.description.strip(), "external_id": external_id,
    })


class ReviewDecisionRequest(BaseModel):
    decision: Literal["accept", "dismiss", "reset"]


@app.post("/api/jobs/{job_id}/review-decision")
def decide_job_review(job_id: int, request: ReviewDecisionRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Accept a held job into the normal list, dismiss it, or put it back to waiting.

    Only jobs the sync flagged for review can be decided. Your decision survives later syncs.
    """
    row = db.get(JobReview, job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="This job was not held for review, so there is nothing to decide.")
    row.status = job_review.DECISIONS[request.decision]
    row.decided_at = None if request.decision == "reset" else datetime.utcnow()
    db.commit()
    return {"job_id": job_id, "review": job_review.describe(row)}


@app.get("/api/jobs/{job_id}/apply-check")
def job_apply_check(job_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """'Can I really apply?': an explainable check of the posting's hard requirements against what you have."""
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job with ID {job_id} was not found.")
    ensure_match_cache_table(db.get_bind())
    profile = _candidate_profile()
    profile_hash = profile_fingerprint(profile)
    cached = load_cached_matches(db, [job], profile_hash)
    match_data = cached.get(job_id) or _serialize_match(JobMatcher(candidate_profile=profile).match(job))
    try:  # only what you have confirmed counts as something you have
        records = [r for r in MasterResumeEvidenceStore(EVIDENCE_STORE_PATH).load().get("evidence", [])
                   if (r.get("review") or {}).get("status") == "verified"]
    except (OSError, ValueError):
        records = []
    evidence_text = " ".join(f"{r.get('title', '')} {r.get('statement', '')}" for r in records)
    result = apply_check.evaluate(
        title=job.title, description=job.description or "", location=job.location or "", evidence_text=evidence_text,
        missing_required=match_data.get("missing_required_skills") or [],
        required_total=len(match_data.get("required_skills") or []),
        years=round(_candidate_experience_years(), 1),
    )
    return {"job_id": job_id, **result.as_dict(), "based_on_confirmed_statements": len(records)}


@app.get("/api/jobs/{job_id}")
def get_job(
    job_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ensure_match_cache_table(db.get_bind())

    job = db.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        raise HTTPException(
            status_code=404,
            detail=f"Job with ID {job_id} was not found.",
        )

    company_obj = db.get(Company, job.company_id)
    if company_obj is None:
        raise HTTPException(
            status_code=500,
            detail="The job refers to a missing company record.",
        )

    profile = _candidate_profile()
    profile_hash = profile_fingerprint(profile)
    cached = load_cached_matches(db, [job], profile_hash)

    if job_id in cached:
        match_data = cached[job_id]
    else:
        matcher = JobMatcher(candidate_profile=profile)
        match_data = _serialize_match(matcher.match(job))
        save_cached_match(db, job, profile_hash, match_data)
        db.commit()

    return {
        "id": job.id,
        "external_id": job.external_id,
        "title": job.title,
        "company": {"id": company_obj.id, "name": company_obj.name},
        "location": job.location,
        "all_locations": job.location,
        "url": job.url,
        "description": job.description,
        "source": job.source,
        "experience_level": job.experience_level,
        "employment_type": job.employment_type,
        "posted_at": job.posted_at.isoformat() if job.posted_at else None,
        "first_seen_at": (
            job.first_seen_at.isoformat() if job.first_seen_at else None
        ),
        "last_seen_at": (
            job.last_seen_at.isoformat() if job.last_seen_at else None
        ),
        "is_active": job.is_active,
        "match": match_data,
    }


# ---------------------------------------------------------------------
# Optional local-AI job-description analysis
# ---------------------------------------------------------------------

@app.get("/api/ai/status")
def ai_status() -> dict[str, Any]:
    """Report which AI provider is selected and whether it is usable (non-throwing)."""
    try:
        return get_provider().status()
    except ValueError as exc:
        return {"provider": None, "available": False, "message": str(exc)}


@app.post("/api/jobs/{job_id}/ai-fit")
def ai_job_fit(
    job_id: int,
    refresh: bool = Query(False, description="Ignore the cached AI answer and ask the model again."),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Explain how the candidate fits this job.

    The rule-based match and eligibility are authoritative. A local model, when available,
    adds a validated opinion; without one the same structure is built from the rules alone.
    """
    ensure_match_cache_table(db.get_bind())
    job = db.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job with ID {job_id} was not found.")
    company_obj = db.get(Company, job.company_id)

    profile = _candidate_profile()
    profile_hash = profile_fingerprint(profile)
    matcher = JobMatcher(candidate_profile=profile)
    cached = load_cached_matches(db, [job], profile_hash)
    if job_id in cached:
        match_data = cached[job_id]
    else:
        match_data = _serialize_match(matcher.match(job))
        save_cached_match(db, job, profile_hash, match_data)
        db.commit()

    description = job.description or ""
    ai_info: dict[str, Any]
    ai_fit: dict[str, Any] | None = None
    if len(description.strip()) < 40:
        ai_info = {"status": "skipped", "error": "The job description is too short for AI analysis."}
    else:
        try:
            provider = get_provider()
        except ValueError as exc:
            provider = None
            ai_info = {"status": "unavailable", "error": str(exc)}
        if provider is not None:
            skills = matcher.candidate_skill_set()
            job_text = job.title + chr(10) + description
            run = run_structured(
                task="candidate_fit",
                prompt_version=FIT_PROMPT_VERSION,
                prompt=build_fit_prompt(
                    title=job.title, company=company_obj.name if company_obj else None, description=description,
                    profile_skills=skills, candidate_years=_candidate_experience_years(), match=match_data,
                ),
                schema=FIT_SCHEMA,
                system=FIT_SYSTEM_PROMPT,
                validate=make_fit_validator(job_text=job_text, profile_skills=skills),
                cache_parts={"job": job_text, "profile": profile_hash},
                session=db,
                use_cache=not refresh,
            )
            ai_fit = run.result
            ai_info = {"status": run.status, "cached": run.cached, "provider": run.provider, "model": run.model,
                       "prompt_version": run.prompt_version, "attempts": run.attempts, "error": run.error}

    return {"job_id": job.id, "fit": merge_fit(ai_fit, match_data), "ai": ai_info}


@app.post("/api/jobs/{job_id}/ai-analysis")
def analyze_job_with_local_ai(
    job_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Run on-demand LLM extraction beside the deterministic JD analysis.

    This endpoint does not alter the job, candidate profile, match cache, or
    resume. The deterministic analyzer remains the baseline/source of truth.
    """
    job = db.scalar(select(Job).where(Job.id == job_id))
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job with ID {job_id} was not found.")
    company_obj = db.get(Company, job.company_id)
    if company_obj is None:
        raise HTTPException(status_code=500, detail="The job refers to a missing company record.")
    if not job.description or len(job.description.strip()) < 40:
        raise HTTPException(status_code=422, detail="This job does not have enough description text for AI analysis.")

    deterministic = analyze_job_description_rules(
        title=job.title,
        description=job.description,
        location=job.location,
        employment_type=job.employment_type,
    )
    try:
        ai_result = analyze_job_description_with_ollama(
            title=job.title,
            description=job.description,
            location=job.location,
            employment_type=job.employment_type,
            required_years_evidence=deterministic.required_years_min,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OllamaModelNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except OllamaUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except OllamaError as exc:
        logger.exception("Local AI job analysis failed for job %s", job_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "job": {
            "id": job.id,
            "title": job.title,
            "company": company_obj.name,
            "location": job.location,
            "source": job.source,
        },
        "provider": "ollama",
        "model": OLLAMA_MODEL,
        "deterministic_analysis": deterministic.to_dict(),
        "ai_analysis": ai_result["insights"],
        "input": {
            "source_characters": ai_result["source_characters"],
            "truncated": ai_result["input_truncated"],
        },
        "grounding_note": ai_result["grounding_note"],
        "persisted": False,
    }


# ---------------------------------------------------------------------
# Resume evidence endpoints
# ---------------------------------------------------------------------

@app.get("/api/evidence/summary")
def evidence_summary() -> dict[str, Any]:
    if not EVIDENCE_STORE_PATH.exists():
        return {
            "status": "not_ready",
            "record_count": 0,
            "verified_count": 0,
            "pending_count": 0,
            "counts_by_category": {},
        }

    data = _load_evidence_store()
    evidence = data.get("evidence", [])

    verified_count = sum(
        1
        for item in evidence
        if item.get("review", {}).get("user_verified") is True
    )

    counts_by_category: dict[str, int] = {}
    for item in evidence:
        category = str(item.get("category", "unknown"))
        counts_by_category[category] = (
            counts_by_category.get(category, 0) + 1
        )

    return {
        "status": "ready",
        "record_count": len(evidence),
        "verified_count": verified_count,
        "pending_count": len(evidence) - verified_count,
        "counts_by_category": dict(sorted(counts_by_category.items())),
        "source_resume": {
            "file": data.get("source_resume", {}).get("file"),
            "sha256": data.get("source_resume", {}).get("sha256"),
        },
    }


class EvidenceReviewRequest(BaseModel):
    evidence_ids: list[str] = Field(min_length=1, max_length=500)
    verified: bool = True


@app.get("/api/evidence/records")
def list_evidence_records(
    review: Literal["pending", "verified", "all"] = Query("pending"),
) -> dict[str, Any]:
    """Your resume's evidence records and whether you have confirmed each one is accurate.

    Only confirmed records can be used in a tailored resume.
    """
    if not EVIDENCE_STORE_PATH.exists():
        return {"items": [], "pending_count": 0, "verified_count": 0}
    records = _load_evidence_store().get("evidence", [])

    def verified(item: dict[str, Any]) -> bool:
        return (item.get("review") or {}).get("user_verified") is True

    chosen = [r for r in records if review == "all" or (verified(r) if review == "verified" else not verified(r))]
    return {
        "items": [
            {
                "evidence_id": r.get("evidence_id"),
                "category": r.get("category"),
                "title": r.get("title"),
                "statement": r.get("statement"),
                "verified": verified(r),
            }
            for r in chosen
        ],
        "pending_count": sum(1 for r in records if not verified(r)),
        "verified_count": sum(1 for r in records if verified(r)),
    }


@app.post("/api/evidence/review")
def review_evidence_records(request: EvidenceReviewRequest) -> dict[str, Any]:
    """Confirm (or withdraw confirmation of) the listed evidence records. Nothing is verified automatically."""
    from app.resume.evidence_store import MasterResumeEvidenceStore

    store = MasterResumeEvidenceStore(EVIDENCE_STORE_PATH)
    known = {item.get("evidence_id") for item in _load_evidence_store().get("evidence", [])}
    missing = [evidence_id for evidence_id in request.evidence_ids if evidence_id not in known]
    if missing:
        raise HTTPException(status_code=404, detail=f"Unknown evidence record(s): {', '.join(missing[:5])}")
    for evidence_id in request.evidence_ids:
        store.set_verified(evidence_id, request.verified, note="Confirmed in the app by you." if request.verified else None)
    return list_evidence_records(review="all")


@app.post("/api/evidence/select")
def select_evidence(
    request: EvidenceSelectionRequest,
) -> dict[str, Any]:
    return _select_evidence(request)


# ---------------------------------------------------------------------
# Resume generation and download
# ---------------------------------------------------------------------

@app.post("/api/resumes/generate", status_code=201)
def generate_resume(
    request: EvidenceSelectionRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    company_name: str | None = None
    if request.job_id is not None:
        linked_job = db.get(Job, request.job_id)
        if linked_job is None:
            raise HTTPException(status_code=404, detail=f"Job with ID {request.job_id} was not found.")
        linked_company = db.get(Company, linked_job.company_id)
        company_name = linked_company.name if linked_company else None

    selection = _select_evidence(request)

    if not selection.get("selected_evidence"):
        raise HTTPException(
            status_code=409,
            detail=(
                "No verified evidence was selected for this job. "
                "Review the evidence queue or select a different job "
                "before generating a resume."
            ),
        )

    store_data = _load_evidence_store()
    selection, store_data = _apply_resume_choices(selection, store_data, request)
    slug = (
        re.sub(r"[^A-Za-z0-9]+", "_", request.job_title).strip("_")[:60]
        or "Job"
    )
    # Seconds alone are not unique: two generations in the same second would share a name, and
    # cleaning up a refused one would delete the other's files. A random suffix prevents that.
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + os.urandom(3).hex()
    filename = f"Tailored_{slug}_{timestamp}.docx"
    pdf_filename = f"Tailored_{slug}_{timestamp}.pdf"

    GENERATED_RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    output_path = GENERATED_RESUMES_DIR / filename
    pdf_output_path = GENERATED_RESUMES_DIR / pdf_filename
    audit_path = output_path.with_suffix(".audit.json")

    try:
        build_tailored_resume(
            selection,
            store_data,
            output_path,
            audit_path=audit_path,
        )
        build_tailored_resume_pdf(
            selection,
            store_data,
            pdf_output_path,
        )
        evaluation = evaluate_generated_resume(
            docx_path=output_path,
            pdf_path=pdf_output_path,
            selection=selection,
            store=store_data,
        )
        # Fail closed: every bullet must be text of a verified, selected evidence record.
        fabrication = fabrication_check(output_path, store_data, selection)
        if not fabrication["ok"]:
            raise FabricationError(
                "the document contains text that is not backed by your verified evidence: "
                + "; ".join(fabrication["violations"][:3])
            )
    except Exception as exc:
        # Do not leave partial or unchecked outputs presented as successful files.
        for generated_path in (output_path, pdf_output_path, audit_path):
            try:
                generated_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise HTTPException(
            status_code=422,
            detail=f"Could not generate and validate the tailored resume: {exc}",
        ) from exc

    report = build_tailoring_report(selection, store_data)
    ResumeVersion.__table__.create(bind=db.get_bind(), checkfirst=True)
    version = ResumeVersion(
        job_id=request.job_id,
        job_title=request.job_title,
        company_name=company_name,
        docx_filename=filename,
        pdf_filename=pdf_filename,
        audit_filename=audit_path.name,
        evidence_count=len(selection["selected_evidence"]),
        report_json=json.dumps(report, ensure_ascii=False),
        evaluation_json=json.dumps(evaluation, ensure_ascii=False, default=str),
        fabrication_json=json.dumps(fabrication, ensure_ascii=False),
    )
    db.add(version)
    db.commit()

    return {
        "status": "created",
        "version_id": version.id,
        "report": report,
        "fabrication_check": fabrication,
        "job_title": request.job_title,
        "resume_filename": filename,
        "resume_path": _relative_display_path(output_path),
        "audit_path": _relative_display_path(audit_path),
        "selected_evidence_count": len(selection["selected_evidence"]),
        "download_url": f"/api/resumes/{filename}/download",
        "pdf_filename": pdf_filename,
        "pdf_download_url": f"/api/resumes/{pdf_filename}/download",
        "evaluation": evaluation,
        "safety": {
            "verified_evidence_required": True,
            "claims_invented": False,
        },
    }


# ---------------------------------------------------------------------
# Cover letters and employer-answer library (verified facts only)
# ---------------------------------------------------------------------

class CoverLetterGenerateRequest(BaseModel):
    job_id: int = Field(gt=0)


class CoverLetterEditRequest(BaseModel):
    body: str = Field(min_length=1, max_length=20000)


class AnswerDraftRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    question_key: str | None = Field(default=None, description="Skip detection and force a question type.")
    job_id: int | None = Field(default=None, gt=0)
    technology: str | None = Field(default=None, max_length=80)


class AnswerEditRequest(BaseModel):
    answer: str = Field(max_length=5000)


class AnswerApproveRequest(BaseModel):
    confirm: bool = Field(default=False, description="Required for sensitive and company-specific answers.")


def _ensure_document_tables(db: Session) -> None:
    for table in (CoverLetterVersion.__table__, EmployerAnswer.__table__):
        table.create(bind=db.get_bind(), checkfirst=True)


def _job_context(db: Session, job_id: int) -> tuple[Job, str | None, dict[str, Any] | None, list[str]]:
    """Job, its company name, verified-evidence selection (None if unavailable) and required skills."""
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job with ID {job_id} was not found.")
    company_obj = db.get(Company, job.company_id)
    company_name = company_obj.name if company_obj else None
    required: list[str] = []
    try:
        required = list(_serialize_match(JobMatcher(candidate_profile=_candidate_profile()).match(job)).get("required_skills") or [])
    except Exception:  # noqa: BLE001 - a matcher problem must not block a draft
        required = []
    selection: dict[str, Any] | None = None
    description = job.description or ""
    if len(description.strip()) >= 20:
        try:
            selection = _select_evidence(EvidenceSelectionRequest(
                job_title=job.title, job_description=description[:80000], required_skills=required[:100]))
        except HTTPException:
            selection = None  # evidence store missing: the draft then makes no skill or project claims
    return job, company_name, selection, required


def _cover_letter_dict(version: CoverLetterVersion, *, include_body: bool = True) -> dict[str, Any]:
    data = {
        "id": version.id,
        "job_id": version.job_id,
        "version_no": version.version_no,
        "source": version.source,
        "based_on_version_id": version.based_on_version_id,
        "job_title": version.job_title,
        "company_name": version.company_name,
        "saved_filename": version.saved_filename,
        "created_at": version.created_at.isoformat(),
        "report": json.loads(version.facts_json or "{}"),
    }
    if include_body:
        data["body"] = version.body
    return data


def _next_cover_letter_version(db: Session, job_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.max(CoverLetterVersion.version_no), 0)).where(CoverLetterVersion.job_id == job_id)) or 0) + 1


@app.post("/api/cover-letters/generate", status_code=201)
def generate_cover_letter_endpoint(request: CoverLetterGenerateRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Draft a cover letter from verified facts only; edit it afterwards (each edit is a new version)."""
    _ensure_document_tables(db)
    job, company_name, selection, required = _job_context(db, request.job_id)
    letter = generate_cover_letter(
        job={"title": job.title, "company": company_name},
        facts=load_profile_facts(db),
        selection=selection,
        required_skills=required,
    )
    version = CoverLetterVersion(
        job_id=job.id, version_no=_next_cover_letter_version(db, job.id), source="template", job_title=job.title,
        company_name=company_name, body=letter["body"],
        facts_json=json.dumps({k: letter[k] for k in ("facts_used", "evidence_used", "not_claimed", "warnings")}, ensure_ascii=False),
    )
    db.add(version)
    db.commit()
    return _cover_letter_dict(version)


@app.get("/api/cover-letters")
def list_cover_letters(job_id: int | None = Query(None), db: Session = Depends(get_db)) -> dict[str, Any]:
    _ensure_document_tables(db)
    statement = select(CoverLetterVersion).order_by(CoverLetterVersion.created_at.desc(), CoverLetterVersion.id.desc()).limit(100)
    if job_id is not None:
        statement = statement.where(CoverLetterVersion.job_id == job_id)
    return {"items": [_cover_letter_dict(v, include_body=False) for v in db.scalars(statement).all()]}


def _get_cover_letter(db: Session, version_id: int) -> CoverLetterVersion:
    _ensure_document_tables(db)
    version = db.get(CoverLetterVersion, version_id)
    if version is None:
        raise HTTPException(status_code=404, detail=f"Cover letter version {version_id} was not found.")
    return version


@app.get("/api/cover-letters/{version_id}")
def get_cover_letter(version_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    return _cover_letter_dict(_get_cover_letter(db, version_id))


@app.post("/api/cover-letters/{version_id}/edit", status_code=201)
def edit_cover_letter(version_id: int, request: CoverLetterEditRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Save the user's edit as a NEW version; earlier versions are kept."""
    base = _get_cover_letter(db, version_id)
    body = request.body.strip()
    if not body:
        raise HTTPException(status_code=422, detail="The cover letter cannot be empty.")
    version = CoverLetterVersion(
        job_id=base.job_id, version_no=_next_cover_letter_version(db, base.job_id), source="user_edit",
        based_on_version_id=base.id, job_title=base.job_title, company_name=base.company_name, body=body,
        facts_json=base.facts_json,
    )
    db.add(version)
    db.commit()
    return _cover_letter_dict(version)


@app.get("/api/cover-letters/{version_id}/download")
def download_cover_letter(version_id: int, format: Literal["docx", "pdf"] = "docx", db: Session = Depends(get_db)) -> Response:
    version = _get_cover_letter(db, version_id)
    title = f"Cover letter - {version.job_title}"
    if format == "pdf":
        content, media = cover_letter_pdf(version.body, title), "application/pdf"
    else:
        content = cover_letter_docx(version.body, title)
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    slug = re.sub(r"[^A-Za-z0-9]+", "_", version.job_title).strip("_")[:50] or "Job"
    return Response(content=content, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="CoverLetter_{slug}_v{version.version_no}.{format}"'})


@app.post("/api/cover-letters/{version_id}/save-file")
def save_cover_letter_file(version_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Write the DOCX next to the generated resumes so an application can reference it."""
    version = _get_cover_letter(db, version_id)
    slug = re.sub(r"[^A-Za-z0-9]+", "_", version.job_title).strip("_")[:50] or "Job"
    filename = f"CoverLetter_{slug}_v{version.version_no}_{version.id}.docx"
    GENERATED_RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    (GENERATED_RESUMES_DIR / filename).write_bytes(cover_letter_docx(version.body, f"Cover letter - {version.job_title}"))
    version.saved_filename = filename
    db.commit()
    return {"filename": filename, "usable_as_application_cover_letter": True}


def _answer_dict(answer: EmployerAnswer) -> dict[str, Any]:
    return {
        "id": answer.id, "question_key": answer.question_key, "question": answer.question, "answer": answer.answer,
        "status": answer.status, "sensitive": answer.sensitive, "company_specific": answer.company_specific,
        "job_id": answer.job_id, "company_name": answer.company_name, "facts_used": json.loads(answer.facts_used or "[]"),
        "message": answer.message, "approved_at": answer.approved_at.isoformat() if answer.approved_at else None,
        "created_at": answer.created_at.isoformat(), "updated_at": answer.updated_at.isoformat(),
    }


def _get_answer(db: Session, answer_id: int) -> EmployerAnswer:
    _ensure_document_tables(db)
    answer = db.get(EmployerAnswer, answer_id)
    if answer is None:
        raise HTTPException(status_code=404, detail=f"Answer {answer_id} was not found.")
    return answer


@app.post("/api/answers/draft", status_code=201)
def draft_employer_answer(request: AnswerDraftRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Draft an answer from verified facts. Missing facts are reported, never invented."""
    _ensure_document_tables(db)
    key = request.question_key or classify_question(request.question)
    if key not in ANSWER_QUESTION_KEYS:
        raise HTTPException(status_code=422, detail=f"question_key must be one of: {', '.join(ANSWER_QUESTION_KEYS)}.")
    job_info: dict[str, Any] | None = None
    selection: dict[str, Any] | None = None
    company_name: str | None = None
    if request.job_id is not None:
        job, company_name, selection, _ = _job_context(db, request.job_id)
        job_info = {"title": job.title, "company": company_name}
    try:
        evidence = [r for r in _load_evidence_store().get("evidence", []) if (r.get("review") or {}).get("user_verified") is True]
    except HTTPException:
        evidence = []
    matched = list(((selection or {}).get("coverage") or {}).get("verified_covered") or [])
    draft = draft_answer(key, facts=load_profile_facts(db), job=job_info, evidence=evidence,
                         technology=request.technology, matched_skills=matched)
    now = datetime.utcnow()
    row = EmployerAnswer(
        question_key=key, question=request.question.strip(), answer=draft["answer"], status=draft["status"],
        sensitive=draft["sensitive"], company_specific=draft["company_specific"], job_id=request.job_id,
        company_name=company_name, facts_used=json.dumps(draft["facts_used"]), message=draft["message"],
        created_at=now, updated_at=now,
    )
    db.add(row)
    db.commit()
    return _answer_dict(row)


@app.get("/api/answers")
def list_employer_answers(
    status: Literal["needs_input", "draft", "approved"] | None = None,
    question_key: str | None = None,
    job_id: int | None = None,
    reusable: bool = Query(False, description="Only approved answers that are not tied to one job."),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _ensure_document_tables(db)
    statement = select(EmployerAnswer).order_by(EmployerAnswer.updated_at.desc(), EmployerAnswer.id.desc()).limit(200)
    if reusable:
        statement = statement.where(EmployerAnswer.status == "approved", EmployerAnswer.job_id.is_(None))
    if status:
        statement = statement.where(EmployerAnswer.status == status)
    if question_key:
        statement = statement.where(EmployerAnswer.question_key == question_key)
    if job_id is not None:
        statement = statement.where(EmployerAnswer.job_id == job_id)
    return {"items": [_answer_dict(a) for a in db.scalars(statement).all()]}


@app.patch("/api/answers/{answer_id}")
def edit_employer_answer(answer_id: int, request: AnswerEditRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Edit the text. Any edit withdraws a previous approval; approve again afterwards."""
    answer = _get_answer(db, answer_id)
    answer.answer = request.answer.strip()
    answer.status = "needs_input" if (not answer.answer or unresolved_answer_placeholders(answer.answer)) else "draft"
    answer.approved_at = None
    answer.updated_at = datetime.utcnow()
    db.commit()
    return _answer_dict(answer)


@app.post("/api/answers/{answer_id}/approve")
def approve_employer_answer(answer_id: int, request: AnswerApproveRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    answer = _get_answer(db, answer_id)
    blockers = answer_approval_blockers(answer=answer.answer, sensitive=answer.sensitive,
                                        company_specific=answer.company_specific, confirm=request.confirm)
    if blockers:
        raise HTTPException(status_code=409, detail=" ".join(blockers))
    answer.status = "approved"
    answer.approved_at = datetime.utcnow()
    answer.updated_at = answer.approved_at
    db.commit()
    return _answer_dict(answer)


@app.delete("/api/answers/{answer_id}", status_code=204)
def delete_employer_answer(answer_id: int, db: Session = Depends(get_db)) -> None:
    db.delete(_get_answer(db, answer_id))
    db.commit()


# ---------------------------------------------------------------------
# Analytics, recruiter/referral contacts and interview preparation
# ---------------------------------------------------------------------

@app.get("/api/analytics/funnel")
def analytics_funnel(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Application funnel from your own records. Rates stay hidden while the sample is too small."""
    try:
        return build_funnel(db)
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="The API cannot read application analytics.") from exc


class ContactCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: Literal["recruiter", "referral", "other"] = "recruiter"
    role_title: str | None = Field(default=None, max_length=200)
    company_name: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=320)
    linkedin_url: str | None = Field(default=None, max_length=500)
    referral_status: Literal["none", "asked", "agreed", "declined", "submitted"] = "none"
    follow_up_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str | None) -> str | None:
        cleaned = (value or "").strip()
        if cleaned and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", cleaned):
            raise ValueError("Enter a valid email address.")
        return cleaned or None

    @field_validator("linkedin_url")
    @classmethod
    def _valid_url(cls, value: str | None) -> str | None:
        cleaned = (value or "").strip()
        if cleaned and not re.match(r"^https?://", cleaned, re.IGNORECASE):
            raise ValueError("Profile links must be http(s) URLs.")
        return cleaned or None


class ContactUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    kind: Literal["recruiter", "referral", "other"] | None = None
    role_title: str | None = Field(default=None, max_length=200)
    company_name: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=320)
    linkedin_url: str | None = Field(default=None, max_length=500)
    referral_status: Literal["none", "asked", "agreed", "declined", "submitted"] | None = None
    follow_up_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    notes: str | None = Field(default=None, max_length=5000)


class InteractionCreate(BaseModel):
    kind: Literal["note", "call", "meeting"] = "note"
    body: str = Field(min_length=1, max_length=5000)
    job_id: int | None = Field(default=None, gt=0)


class OutreachDraftRequest(BaseModel):
    job_id: int | None = Field(default=None, gt=0)


class PrepItemUpdate(BaseModel):
    done: bool


def _ensure_crm_tables(db: Session) -> None:
    for table in (Contact.__table__, ContactInteraction.__table__, InterviewPrepItem.__table__):
        table.create(bind=db.get_bind(), checkfirst=True)


def _contact_dict(contact: Contact) -> dict[str, Any]:
    return {
        "id": contact.id, "name": contact.name, "kind": contact.kind, "role_title": contact.role_title,
        "company_name": contact.company_name, "email": contact.email, "linkedin_url": contact.linkedin_url,
        "referral_status": contact.referral_status, "follow_up_date": contact.follow_up_date, "notes": contact.notes,
        "created_at": contact.created_at.isoformat(), "updated_at": contact.updated_at.isoformat(),
    }


def _interaction_dict(item: ContactInteraction) -> dict[str, Any]:
    return {"id": item.id, "contact_id": item.contact_id, "kind": item.kind, "body": item.body, "job_id": item.job_id,
            "status": item.status, "occurred_at": item.occurred_at.isoformat()}


def _get_contact(db: Session, contact_id: int) -> Contact:
    _ensure_crm_tables(db)
    contact = db.get(Contact, contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail=f"Contact {contact_id} was not found.")
    return contact


@app.post("/api/contacts", status_code=201)
def create_contact(request: ContactCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    _ensure_crm_tables(db)
    now = datetime.utcnow()
    contact = Contact(**request.model_dump(), created_at=now, updated_at=now)
    db.add(contact)
    db.commit()
    return _contact_dict(contact)


@app.get("/api/contacts")
def list_contacts(
    kind: Literal["recruiter", "referral", "other"] | None = None,
    company: str | None = Query(None, max_length=255),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _ensure_crm_tables(db)
    statement = select(Contact).order_by(Contact.name).limit(500)
    if kind:
        statement = statement.where(Contact.kind == kind)
    if company:
        statement = statement.where(func.lower(Contact.company_name) == company.strip().lower())
    return {"items": [_contact_dict(c) for c in db.scalars(statement).all()]}


@app.get("/api/contacts/{contact_id}")
def get_contact(contact_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    contact = _get_contact(db, contact_id)
    history = db.scalars(select(ContactInteraction).where(ContactInteraction.contact_id == contact_id)
                         .order_by(ContactInteraction.occurred_at.desc(), ContactInteraction.id.desc())).all()
    return {**_contact_dict(contact), "interactions": [_interaction_dict(i) for i in history]}


@app.patch("/api/contacts/{contact_id}")
def update_contact(contact_id: int, request: ContactUpdate, db: Session = Depends(get_db)) -> dict[str, Any]:
    contact = _get_contact(db, contact_id)
    for field_name, value in request.model_dump(exclude_unset=True).items():
        setattr(contact, field_name, value)
    contact.updated_at = datetime.utcnow()
    db.commit()
    return _contact_dict(contact)


@app.delete("/api/contacts/{contact_id}", status_code=204)
def delete_contact(contact_id: int, db: Session = Depends(get_db)) -> None:
    contact = _get_contact(db, contact_id)
    for item in db.scalars(select(ContactInteraction).where(ContactInteraction.contact_id == contact_id)).all():
        db.delete(item)
    db.delete(contact)
    db.commit()


@app.post("/api/contacts/{contact_id}/interactions", status_code=201)
def add_contact_interaction(contact_id: int, request: InteractionCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    _get_contact(db, contact_id)
    item = ContactInteraction(contact_id=contact_id, kind=request.kind, body=request.body.strip(), job_id=request.job_id, status="recorded")
    db.add(item)
    db.commit()
    return _interaction_dict(item)


@app.post("/api/contacts/{contact_id}/outreach-draft", status_code=201)
def draft_outreach(contact_id: int, request: OutreachDraftRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Draft a message for the user to read, edit and send THEMSELVES. JobPilot never sends anything."""
    contact = _get_contact(db, contact_id)
    job_info: dict[str, Any] | None = None
    verified: list[str] = []
    if request.job_id is not None:
        job, company_name, selection, _ = _job_context(db, request.job_id)
        job_info = {"title": job.title, "company": company_name}
        verified = list(((selection or {}).get("coverage") or {}).get("verified_covered") or [])
    draft = build_outreach_draft(contact=_contact_dict(contact), facts=load_profile_facts(db), job=job_info, verified_skills=verified)
    item = ContactInteraction(contact_id=contact_id, kind="outreach_draft", body=draft["body"], job_id=request.job_id, status="draft")
    db.add(item)
    db.commit()
    return {**_interaction_dict(item), "facts_used": draft["facts_used"], "warnings": draft["warnings"],
            "sent": False, "note": "This is only a draft. JobPilot does not send messages; copy it, edit it and send it yourself."}


@app.post("/api/interactions/{interaction_id}/mark-sent")
def mark_outreach_sent(interaction_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Record that YOU sent a drafted message yourself (this does not send anything)."""
    _ensure_crm_tables(db)
    item = db.get(ContactInteraction, interaction_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Interaction {interaction_id} was not found.")
    if item.kind != "outreach_draft":
        raise HTTPException(status_code=409, detail="Only an outreach draft can be marked as sent.")
    item.status = "sent_by_user"
    item.kind = "message_sent"
    item.occurred_at = datetime.utcnow()
    db.commit()
    return _interaction_dict(item)


def _prep_progress(items: list[InterviewPrepItem]) -> dict[str, Any]:
    done = sum(1 for item in items if item.done)
    return {"done": done, "total": len(items), "percent": round(100.0 * done / len(items), 1) if items else 0.0}


def _prep_response(db: Session, application_id: int) -> dict[str, Any]:
    items = db.scalars(select(InterviewPrepItem).where(InterviewPrepItem.application_id == application_id)
                       .order_by(InterviewPrepItem.id)).all()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        grouped.setdefault(item.category, []).append({"id": item.id, "text": item.text, "done": item.done})
    return {"application_id": application_id, "progress": _prep_progress(list(items)), "categories": grouped}


def _tracked_application(db: Session, application_id: int) -> dict[str, Any]:
    if "applications" not in set(inspect(db.get_bind()).get_table_names()):
        raise HTTPException(status_code=404, detail=f"Application {application_id} was not found.")
    row = db.execute(text("SELECT id, job_id, status FROM applications WHERE id = :id"), {"id": application_id}).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Application {application_id} was not found.")
    return dict(row)


@app.post("/api/applications/{application_id}/interview-prep", status_code=201)
def create_interview_prep(application_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Build a preparation plan from the real job. Existing progress is kept: only new items are added."""
    _ensure_crm_tables(db)
    application = _tracked_application(db, application_id)
    job = db.get(Job, application["job_id"])
    if job is None:
        raise HTTPException(status_code=404, detail="The job for this application no longer exists.")
    company_obj = db.get(Company, job.company_id)
    match = _serialize_match(JobMatcher(candidate_profile=_candidate_profile()).match(job))
    plan = build_interview_plan(
        title=job.title, company=company_obj.name if company_obj else None,
        required_skills=list(match.get("required_skills") or []), missing_skills=list(match.get("missing_required_skills") or []),
        role_family=str(match.get("role_family") or "default"), stage=application["status"],
    )
    existing = {(i.category, i.text) for i in db.scalars(select(InterviewPrepItem).where(InterviewPrepItem.application_id == application_id)).all()}
    for entry in plan:
        if (entry["category"], entry["text"]) not in existing:
            db.add(InterviewPrepItem(application_id=application_id, category=entry["category"], text=entry["text"]))
    db.commit()
    return _prep_response(db, application_id)


@app.get("/api/applications/{application_id}/interview-prep")
def get_interview_prep(application_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    _ensure_crm_tables(db)
    _tracked_application(db, application_id)
    return _prep_response(db, application_id)


@app.patch("/api/interview-prep/{item_id}")
def update_interview_prep_item(item_id: int, request: PrepItemUpdate, db: Session = Depends(get_db)) -> dict[str, Any]:
    _ensure_crm_tables(db)
    item = db.get(InterviewPrepItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Preparation item {item_id} was not found.")
    item.done = request.done
    db.commit()
    return _prep_response(db, item.application_id)


def _resume_version_summary(version: ResumeVersion) -> dict[str, Any]:
    evaluation = json.loads(version.evaluation_json or "{}")
    return {
        "id": version.id,
        "job_id": version.job_id,
        "job_title": version.job_title,
        "company_name": version.company_name,
        "created_at": version.created_at.isoformat(),
        "evidence_count": version.evidence_count,
        "readiness_label": evaluation.get("readiness_label"),
        "docx_filename": version.docx_filename,
        "pdf_filename": version.pdf_filename,
        "download_url": f"/api/resumes/{version.docx_filename}/download",
        "pdf_download_url": f"/api/resumes/{version.pdf_filename}/download",
        "files_present": {
            "docx": (GENERATED_RESUMES_DIR / version.docx_filename).is_file(),
            "pdf": (GENERATED_RESUMES_DIR / version.pdf_filename).is_file(),
        },
    }


@app.get("/api/resume-versions")
def list_resume_versions(
    job_id: int | None = Query(None, description="Only versions generated for this job."),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Generated tailored resumes, newest first (the master resume is never listed or changed)."""
    ResumeVersion.__table__.create(bind=db.get_bind(), checkfirst=True)
    statement = select(ResumeVersion).order_by(ResumeVersion.created_at.desc(), ResumeVersion.id.desc()).limit(limit)
    if job_id is not None:
        statement = statement.where(ResumeVersion.job_id == job_id)
    versions = db.scalars(statement).all()
    return {"items": [_resume_version_summary(version) for version in versions], "total": len(versions)}


@app.get("/api/resume-versions/{version_id}")
def get_resume_version(version_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """One version with its tailoring report, quality checks and no-fabrication result."""
    ResumeVersion.__table__.create(bind=db.get_bind(), checkfirst=True)
    version = db.get(ResumeVersion, version_id)
    if version is None:
        raise HTTPException(status_code=404, detail=f"Resume version {version_id} was not found.")
    return {
        **_resume_version_summary(version),
        "report": json.loads(version.report_json),
        "evaluation": json.loads(version.evaluation_json),
        "fabrication_check": json.loads(version.fabrication_json),
    }


@app.get("/api/resumes/{filename}/download")
def download_resume(filename: str) -> FileResponse:
    suffix = Path(filename).suffix.lower()
    if (
        filename in {".", ".."}
        or Path(filename).name != filename
        or suffix not in {".docx", ".pdf"}
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid resume filename. Only generated DOCX and PDF files can be downloaded.",
        )

    output_directory = GENERATED_RESUMES_DIR.resolve()
    output_path = (output_directory / filename).resolve()

    if output_path.parent != output_directory:
        raise HTTPException(
            status_code=400,
            detail="Invalid resume path.",
        )

    if not output_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Generated resume was not found.",
        )

    media_type = (
        "application/pdf"
        if suffix == ".pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return FileResponse(path=output_path, filename=filename, media_type=media_type)


# ---------------------------------------------------------------------
# Web page files (last, so no API address can be shadowed)
# ---------------------------------------------------------------------

class _LongCachedFiles(StaticFiles):
    """The built files have a fingerprint in their name, so a changed file always has a new name and the
    browser can keep the old one for good instead of asking for it again on every visit."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


if (FRONTEND_DIST / "assets").is_dir():
    app.mount("/assets", _LongCachedFiles(directory=FRONTEND_DIST / "assets"), name="frontend-assets")


@app.get("/{filename}", include_in_schema=False, response_model=None)
def frontend_file(filename: str) -> Response:
    """A top-level file of the built page, such as the icon. Nothing else is served from here."""
    target = FRONTEND_DIST / filename
    if _frontend_built() and filename not in {"", ".", ".."} and "/" not in filename and "\\" not in filename and target.is_file():
        return FileResponse(target, headers={"Cache-Control": "public, max-age=86400"})
    raise HTTPException(status_code=404, detail="Not Found")
