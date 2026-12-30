"""Likely pay by company, from the self-reported figures saved in the company registry.

It is a company-level guess for about 1-2 years' experience, not what a particular posting offers.
It labels jobs and can order them; it never hides a job or changes its match score.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.services.source_health import REGISTRY_PATH, load_registry_companies


def company_pay_lookup(path: Path = REGISTRY_PATH) -> dict[str, dict[str, Any]]:
    """Likely pay keyed by lower-cased company name. Companies without a figure are left out."""
    try:
        companies = load_registry_companies(path)
    except (OSError, ValueError):
        return {}
    return {str(company.get("name", "")).casefold(): company["pay"] for company in companies if company.get("pay")}


def pay_sort_value(compensation: dict[str, Any], expected: dict[str, Any] | None) -> float | None:
    """The middle of the pay range in LPA. Pay stated in the posting wins over the company guess."""
    if compensation.get("min_lpa") is not None:
        return (compensation["min_lpa"] + compensation["max_lpa"]) / 2
    if expected:
        return (expected["low_lpa"] + expected["high_lpa"]) / 2
    return None
