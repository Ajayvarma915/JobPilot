"""Likely pay by company: the registry figures are well formed, label jobs and order them."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.main import app
from app.services.company_pay import company_pay_lookup, pay_sort_value
from app.services.source_health import load_registry_companies


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def test_registry_figures_are_well_formed() -> None:
    for company in load_registry_companies():
        pay = company.get("pay")
        if pay is None:
            continue
        name = company["name"]
        check(0 < pay["low_lpa"] <= pay["high_lpa"] <= 200, f"{name}: the pay range is not sensible")
        check(pay["confidence"] in {"fair", "low"}, f"{name}: unknown confidence")
        check(pay["source"].startswith("https://"), f"{name}: the figure has no source")
        check(len(pay["checked"]) == 10, f"{name}: the figure has no check date")


def test_stated_pay_wins_over_the_company_guess() -> None:
    guess = {"low_lpa": 20, "high_lpa": 26}
    check(pay_sort_value({"min_lpa": 30.0, "max_lpa": 40.0}, guess) == 35, "Stated pay should be used")
    check(pay_sort_value({"min_lpa": None, "max_lpa": None}, guess) == 23, "The guess should fill a gap")
    check(pay_sort_value({"min_lpa": None, "max_lpa": None}, None) is None, "Unknown pay stays unknown")
    check(company_pay_lookup().get("google") is not None, "Companies are found by lower-cased name")


def test_job_list_labels_and_orders_by_pay(client: TestClient) -> None:
    by_match = client.get("/api/jobs", params={"limit": 100}).json()
    response = client.get("/api/jobs", params={"limit": 100, "sort": "pay"})
    check(response.status_code == 200, f"Sorting by pay failed: {response.text}")
    by_pay = response.json()

    check(by_pay["pagination"]["total"] == by_match["pagination"]["total"], "Sorting by pay must not hide jobs")
    check(all("expected_pay" in item for item in by_pay["items"]), "Every job should carry the likely pay field")
    values = [pay_sort_value(item["compensation"], item["expected_pay"]) or 0 for item in by_pay["items"]]
    check(values == sorted(values, reverse=True), "Jobs should run from highest to lowest pay")


TESTS = [
    test_registry_figures_are_well_formed,
    test_stated_pay_wins_over_the_company_guess,
    test_job_list_labels_and_orders_by_pay,
]


def main() -> None:
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    for test in TESTS:
        test(client) if "client" in test.__code__.co_varnames[: test.__code__.co_argcount] else test()
        print(f"PASS {test.__name__}")
    print(f"{len(TESTS)}/{len(TESTS)} company pay tests passed")


if __name__ == "__main__":
    main()
