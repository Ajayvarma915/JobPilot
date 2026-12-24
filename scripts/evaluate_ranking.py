"""Scores your labelled jobs with the current code and says how well the score agrees with you.

Run: python -m scripts.evaluate_ranking   (after labelling data/job_labels.csv)
"""
from __future__ import annotations

from app.api.main import _candidate_profile
from app.db.database import SessionLocal
from app.db.models import Job
from app.services.job_matcher import JobMatcher
from app.services.ranking_eval import LABELS, TOP, evaluate_ranking
from scripts.label_jobs import LABELS_FILE, read_labels


def main() -> None:
    labelled = [row for row in read_labels() if row.get("label", "").strip().lower() in LABELS]
    if len(labelled) < TOP:
        print(f"Label at least {TOP} jobs in {LABELS_FILE} first ({len(labelled)} so far). Run: python -m scripts.label_jobs")
        return
    matcher = JobMatcher(candidate_profile=_candidate_profile())
    session = SessionLocal()
    try:
        rows = []
        for row in labelled:
            job = session.get(Job, int(row["job_id"]))
            if job is not None:
                rows.append((row["label"], matcher.match(job).score))
    finally:
        session.close()
    result = evaluate_ranking(rows)
    print(f"Jobs scored: {result['labelled']}")
    agreement = result["order_agreement"]
    print("Order agreement: " + ("not measurable (all labels are the same)" if agreement is None else f"{agreement:.0%} (50% is a coin toss, 100% is perfect)"))
    print(f"Top {result['top_count']} by score: {result['top_worth_applying']} you would apply to, {result['top_not_worth_it']} you would not")
    print("Average score by your label: " + ", ".join(f"{name} {value}" for name, value in result["average_score"].items() if value is not None))


if __name__ == "__main__":
    main()
