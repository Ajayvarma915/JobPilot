"""The ranking quality figures, on invented labels. Offline.

Run: python -m scripts.test_ranking_eval
"""
from __future__ import annotations

from app.services.ranking_eval import evaluate_ranking
from scripts.label_jobs import merge


def check(value: bool, message: str) -> None:
    if not value:
        raise AssertionError(message)


def main() -> None:
    perfect = evaluate_ranking([("apply", 90), ("stretch", 60), ("no", 30)])
    check(perfect["order_agreement"] == 1.0 and perfect["average_score"]["apply"] == 90.0, str(perfect))
    check(evaluate_ranking([("apply", 20), ("no", 80)])["order_agreement"] == 0.0, "the wrong way round")
    check(evaluate_ranking([("Apply ", 50), ("no", 50), ("", 99)])["order_agreement"] == 0.5, "a tie counts half, blanks ignored")
    check(evaluate_ranking([("apply", 50), ("apply", 60)])["order_agreement"] is None, "one kind of label cannot be ordered")
    kept = merge([{"job_id": "1", "label": "apply"}], [{"job_id": "1", "label": ""}, {"job_id": "2", "label": ""}])
    check([(row["job_id"], row["label"]) for row in kept] == [("1", "apply"), ("2", "")], str(kept))
    print("PASS ranking quality figures")


if __name__ == "__main__":
    main()
