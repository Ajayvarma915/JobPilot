"""Which jobs are listed and how they are described: cities, experience, pay and the match summary."""
from __future__ import annotations

import ast
import math
import re
from app.profile.candidate_profile import experience_started
from app.services.target_role_policy import early_career_title_exclusion, extract_minimum_experience_years, is_india_or_remote_eligible, matches_software_role_family, required_experience_years, requires_phd
from datetime import date
from sqlalchemy import text
from typing import Any


CITY_ALIASES = {
    "bangalore": "bengaluru",
    "bengaluru": "bengaluru",
    "hyderabad": "hyderabad",
}


CITY_DISPLAY_NAMES = {
    "bengaluru": "Bengaluru",
    "hyderabad": "Hyderabad",
}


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
    started = experience_started()
    elapsed_days = max(0, (date.today() - started).days) if started else 0
    return round(elapsed_days / 365.25, 3)


def _maximum_early_career_years() -> int:
    return max(1, math.floor(_candidate_experience_years()) + 1)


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
