from __future__ import annotations

import json
import os
from dataclasses import dataclass, fields
from datetime import date
from pathlib import Path
from typing import Tuple

from app.config import DATA_DIR, USER_DATA_DIR


@dataclass(frozen=True)
class CandidateProfile:
    """
    Structured representation of the candidate's resume.

    This profile contains only information supported by the
    current resume. It is intentionally deterministic so that
    later scoring can be audited.
    """

    education: Tuple[str, ...]
    degrees: Tuple[str, ...]
    technical_skills: Tuple[str, ...]
    programming_languages: Tuple[str, ...]
    frontend_skills: Tuple[str, ...]
    frameworks: Tuple[str, ...]
    tools: Tuple[str, ...]
    concepts: Tuple[str, ...]
    project_skills: Tuple[str, ...]
    internship_skills: Tuple[str, ...]
    certifications: Tuple[str, ...]
    target_role_families: Tuple[str, ...]
    target_seniority: Tuple[str, ...]
    target_locations: Tuple[str, ...]
    years_of_experience: float
    internship_experience: bool


# Your facts live in a private file, not in the code: data/candidate.json (never committed).
# data/candidate.example.json shows the shape, with an invented person; the demo and the tests use it.
# An imported master resume replaces the skills and education read from this file.
CANDIDATE_FILE_ENV = "JOBPILOT_CANDIDATE_FILE"
EXAMPLE_CANDIDATE_FILE = DATA_DIR / "candidate.example.json"

_LIST_FIELDS = tuple(f.name for f in fields(CandidateProfile) if f.name not in ("years_of_experience", "internship_experience"))


def candidate_file() -> Path:
    configured = os.getenv(CANDIDATE_FILE_ENV)
    if configured:
        return Path(configured).expanduser()
    if os.getenv("JOBPILOT_DEMO") == "1":
        return EXAMPLE_CANDIDATE_FILE
    return USER_DATA_DIR / "candidate.json"


def _read() -> dict:
    try:
        data = json.loads(candidate_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}  # a new install: nothing is assumed about you until you add the file or a resume
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"{candidate_file().name} could not be read: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{candidate_file().name} must hold one JSON object.")
    return data


def load_candidate_profile() -> CandidateProfile:
    data = _read()
    values = {name: tuple(str(item) for item in data.get(name) or ()) for name in _LIST_FIELDS}
    values["target_role_families"] = values["target_role_families"] or ("software_engineering", "frontend", "full_stack")
    values["target_seniority"] = values["target_seniority"] or ("entry", "mid")
    return CandidateProfile(**values, years_of_experience=0.0, internship_experience=bool(data.get("internship_experience")))


def experience_started() -> date | None:
    """The day your first job began, from JOBPILOT_EXPERIENCE_STARTED or the candidate file."""
    value = os.getenv("JOBPILOT_EXPERIENCE_STARTED") or _read().get("experience_started")
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


CANDIDATE_PROFILE = load_candidate_profile()


def get_candidate_profile() -> CandidateProfile:
    """
    Return the application's candidate profile.
    """

    return CANDIDATE_PROFILE
