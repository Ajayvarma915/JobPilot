"""How well the match score agrees with your own judgement.

You label real jobs "apply", "stretch" or "no"; these figures say whether the score puts them in that order.
"""
from __future__ import annotations

from typing import Iterable

LABELS = {"apply": 2, "stretch": 1, "no": 0}
TOP = 10


def evaluate_ranking(rows: Iterable[tuple[str, float]]) -> dict[str, object]:
    """rows: (your label, score). Unknown or empty labels are ignored."""
    labelled = [(label.strip().lower(), float(score)) for label, score in rows]
    labelled = [(label, score) for label, score in labelled if label in LABELS]

    # Of every two jobs you judged differently, how often the better one scored higher (a tie counts half).
    pairs = agreed = 0.0
    for index, (first, first_score) in enumerate(labelled):
        for second, second_score in labelled[index + 1:]:
            if LABELS[first] == LABELS[second]:
                continue
            better, worse = ((first_score, second_score) if LABELS[first] > LABELS[second] else (second_score, first_score))
            pairs += 1
            agreed += 1.0 if better > worse else 0.5 if better == worse else 0.0

    top = sorted(labelled, key=lambda row: row[1], reverse=True)[:TOP]
    averages = {}
    for name in LABELS:
        scores = [score for label, score in labelled if label == name]
        averages[name] = round(sum(scores) / len(scores), 1) if scores else None
    return {
        "labelled": len(labelled),
        "order_agreement": round(agreed / pairs, 3) if pairs else None,
        "top_count": len(top),
        "top_worth_applying": sum(label == "apply" for label, _ in top),
        "top_not_worth_it": sum(label == "no" for label, _ in top),
        "average_score": averages,
    }
