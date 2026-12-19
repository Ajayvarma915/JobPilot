"""A git-style diff between your master resume and a tailored resume, as a PDF.

    python -m scripts.resume_diff Tailored_Software_Engineer_New_Grad_....pdf --job-id 452

Both documents are rebuilt from your structured resume content with the same steps the app uses, and each rebuild is
checked against its own PDF before the diff is trusted. Nothing is written except the diff PDF. Red lines (-) are in the
master resume only, green lines (+) are in the tailored resume only. A bullet that only changed place appears once in each
colour and is marked "moved". Contact details are left out.
"""
from __future__ import annotations

import argparse
import difflib
import re
import sys
from pathlib import Path
from typing import Any

import requests
from pypdf import PdfReader
from reportlab.lib.colors import Color
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas

PROJECT_ROOT = Path(__file__).resolve().parents[1]
API = "http://127.0.0.1:8000"


# ---- turning a layout into plain lines ("blocks") -------------------------------------------------------------
def blocks_of(layout: Any) -> list[tuple[str, str]]:
    """(section, text) per line of the resume, in print order. Bullets start with "• "."""
    from app.resume.resume_layout import Bullet

    blocks: list[tuple[str, str]] = []
    for section in layout.sections:
        blocks.append((section.title.upper(), section.title.upper()))
        for item in section.items:
            text = re.sub(r"\s+", " ", "".join(run.text for run in item.runs)).strip()
            if text:
                blocks.append((section.title.upper(), ("• " + text) if isinstance(item, Bullet) else text))
    return blocks


def master_blocks() -> list[tuple[str, str]]:
    from app.api import main as api_main
    from app.resume.resume_layout import build_layout

    store = api_main._load_evidence_store()
    return blocks_of(build_layout(list(store["evidence"]), store["candidate"], None))


def tailored_blocks(job: dict[str, Any]) -> list[tuple[str, str]]:
    """Rebuild the tailored resume exactly as the app generated it (no confirmed extras: pass them with --skill if used)."""
    from app.api import main as api_main
    from app.resume.resume_layout import build_layout
    from app.resume.tailoring_logic import tailor_for_job

    match = job.get("match") or {}
    required = list(dict.fromkeys((match.get("matched_required_skills") or []) + (match.get("missing_required_skills") or [])))
    request = api_main.EvidenceSelectionRequest(
        job_title=job["title"], job_description=job["description"], required_skills=required,
        preferred_skills=list(dict.fromkeys(match.get("matched_preferred_skills") or [])), job_id=job["id"])
    selection = api_main._select_evidence(request)
    store = api_main._load_evidence_store()
    selection, store = api_main._apply_resume_choices(selection, store, request)
    content = tailor_for_job(selection, store)
    return blocks_of(build_layout(content.records, store["candidate"], content.matches))


def squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def pdf_text(path: Path) -> str:
    return squash(" ".join((page.extract_text() or "") for page in PdfReader(str(path)).pages))


def verify(blocks: list[tuple[str, str]], pdf: Path) -> tuple[int, int]:
    """How many lines of the rebuild appear in the PDF's own text (spaces and punctuation ignored)."""
    haystack = pdf_text(pdf)
    texts = [squash(text.lstrip("• ")) for _, text in blocks]
    return sum(1 for text in texts if text in haystack), len(texts)


# ---- the diff ---------------------------------------------------------------------------------------------------
def build_diff(old: list[tuple[str, str]], new: list[tuple[str, str]], context: int = 2) -> dict[str, Any]:
    a, b = [text for _, text in old], [text for _, text in new]
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    removed = {a[i] for tag, i1, i2, _, _ in matcher.get_opcodes() if tag in ("replace", "delete") for i in range(i1, i2)}
    added = {b[j] for tag, _, _, j1, j2 in matcher.get_opcodes() if tag in ("replace", "insert") for j in range(j1, j2)}
    moved = removed & added
    hunks = []
    for group in matcher.get_grouped_opcodes(context):
        rows: list[tuple[str, int | None, int | None, str]] = []
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                rows += [(" ", i + 1, j + 1, a[i]) for i, j in zip(range(i1, i2), range(j1, j2))]
                continue
            rows += [("-", i + 1, None, a[i]) for i in range(i1, i2)] if tag in ("replace", "delete") else []
            rows += [("+", None, j + 1, b[j]) for j in range(j1, j2)] if tag in ("replace", "insert") else []
        first = group[0]
        section = old[first[1]][0] if first[1] < len(old) else new[first[3]][0]
        hunks.append({"old_start": group[0][1] + 1, "old_len": group[-1][2] - group[0][1], "new_start": group[0][3] + 1,
                      "new_len": group[-1][4] - group[0][3], "section": section, "rows": rows})
    stats = {
        "added": sum(1 for h in hunks for r in h["rows"] if r[0] == "+"),
        "removed": sum(1 for h in hunks for r in h["rows"] if r[0] == "-"),
        "moved": len(moved), "master_lines": len(a), "tailored_lines": len(b),
        "master_bullets": sum(1 for t in a if t.startswith("• ")), "tailored_bullets": sum(1 for t in b if t.startswith("• ")),
        "every_tailored_bullet_in_master": all(t in set(a) for t in b if t.startswith("• ")),
        "dropped_bullets": [t for t in a if t.startswith("• ") and t not in set(b)],
        "added_lines": [t for t in b if t not in set(a)],
        "removed_lines": [t for t in a if t not in set(b)],
    }
    return {"hunks": hunks, "moved": moved, "stats": stats}


# ---- drawing it like a git diff ---------------------------------------------------------------------------------
def _fit(text: str) -> str:
    return text.encode("cp1252", "replace").decode("cp1252")


def _wrap(text: str, width: int, indent: str) -> list[str]:
    words, lines, line = _fit(text).split(" "), [], ""
    for word in words:
        if len(line) + len(word) + (1 if line else 0) > width and line:
            lines.append(line)
            line = indent + word
        else:
            line = f"{line} {word}" if line else word
    lines.append(line)
    return lines


def render(diff: dict[str, Any], master_name: str, tailored_name: str, job_label: str, checks: dict[str, str], out: Path) -> None:
    page = landscape(A4)
    width, height = page
    margin, size, lead = 30, 7.4, 9.4
    char_w = size * 0.6
    columns = int((width - 2 * margin - 50 - 42) / char_w)  # keeps the right edge free for the "moved" tag
    c = canvas.Canvas(str(out), pagesize=page)
    c.setTitle(f"Resume diff: {tailored_name}")
    y = height - margin

    def new_page() -> None:
        nonlocal y
        c.showPage()
        y = height - margin

    def line(text: str, *, color=Color(0.15, 0.15, 0.15), bg=None, font="Courier", gutter: tuple[str, str] | None = None, tag: str = "") -> None:
        nonlocal y
        if y < margin + lead:
            new_page()
        if bg is not None:
            c.setFillColor(bg)
            c.rect(margin - 3, y - 2.2, width - 2 * margin + 6, lead, stroke=0, fill=1)
        if gutter is not None:
            c.setFillColor(Color(0.55, 0.55, 0.55))
            c.setFont("Courier", size)
            c.drawString(margin, y, f"{gutter[0]:>4} {gutter[1]:>4}")
        c.setFillColor(color)
        c.setFont(font, size)
        c.drawString(margin + 50, y, text)
        if tag:
            c.setFillColor(Color(0.55, 0.4, 0.05))
            c.setFont("Helvetica-Oblique", 6.2)
            c.drawRightString(width - margin, y, tag)
        y -= lead

    grey, red, green = Color(0.4, 0.4, 0.4), Color(0.6, 0.07, 0.07), Color(0.04, 0.38, 0.14)
    red_bg, green_bg, hunk_bg = Color(1, 0.92, 0.92), Color(0.9, 0.98, 0.91), Color(0.91, 0.94, 1)

    # ---- summary block ----
    stats = diff["stats"]
    c.setFillColor(Color(0.1, 0.1, 0.1))
    c.setFont("Helvetica-Bold", 13)
    c.drawString(margin, y, "Master resume vs tailored resume")
    y -= 17
    c.setFont("Helvetica", 8.6)
    summary = [
        f"Tailored for: {job_label}",
        f"Master: {master_name}      Tailored: {tailored_name}",
        f"{stats['removed']} lines only in the master (red -)   |   {stats['added']} lines only in the tailored resume (green +)   |   "
        f"{stats['moved']} bullet(s) only moved (marked 'moved')",
        f"Bullets: master {stats['master_bullets']}, tailored {stats['tailored_bullets']}. Every tailored bullet is word for word in the master: "
        f"{'YES' if stats['every_tailored_bullet_in_master'] else 'NO - see the green lines'}.",
        f"Bullets left out of the tailored resume: {len(stats['dropped_bullets'])}.",
        "Checked against the PDFs: " + "; ".join(f"{name} {text}" for name, text in checks.items()),
        "Not visible in a text diff: fonts, spacing and layout (the tailored resume copies the master's style). Contact details are not shown.",
    ]
    for text in summary:
        for part in _wrap(text, int((width - 2 * margin) / (8.6 * 0.5)), "   "):
            c.setFillColor(Color(0.2, 0.2, 0.2))
            c.drawString(margin, y, part)
            y -= 11.5
    y -= 6

    # ---- the git-style diff ----
    line(f"diff --git a/{master_name} b/{tailored_name}", font="Courier-Bold", color=Color(0.1, 0.1, 0.1))
    line(f"--- a/{master_name}", font="Courier-Bold", color=Color(0.1, 0.1, 0.1))
    line(f"+++ b/{tailored_name}", font="Courier-Bold", color=Color(0.1, 0.1, 0.1))
    for hunk in diff["hunks"]:
        y -= 2
        line(f"@@ -{hunk['old_start']},{hunk['old_len']} +{hunk['new_start']},{hunk['new_len']} @@ {hunk['section'].title()}",
             color=Color(0.15, 0.3, 0.6), bg=hunk_bg, font="Courier-Bold")
        for sign, old_no, new_no, text in hunk["rows"]:
            gutter = (str(old_no) if old_no else "", str(new_no) if new_no else "")
            color, bg = {"-": (red, red_bg), "+": (green, green_bg), " ": (grey, None)}[sign]
            moved_tag = "moved" if sign in "+-" and text in diff["moved"] else ""
            for number, part in enumerate(_wrap(f"{sign} {text}", columns, "    ")):
                line(part, color=color, bg=bg, gutter=gutter if number == 0 else ("", ""), tag=moved_tag if number == 0 else "")
    c.save()


# ---- command line -------------------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Git-style diff PDF between the master resume and a tailored resume.")
    parser.add_argument("tailored", help="file name of a tailored PDF in data/generated_resumes")
    parser.add_argument("--job-id", type=int, required=True, help="the job it was tailored for")
    parser.add_argument("--master", help="master resume PDF (default: the newest in data/master_resume)")
    args = parser.parse_args(argv)

    sys.path.insert(0, str(PROJECT_ROOT))
    tailored_pdf = PROJECT_ROOT / "data" / "generated_resumes" / Path(args.tailored).name
    master_pdf = Path(args.master) if args.master else max((PROJECT_ROOT / "data" / "master_resume").glob("*.pdf"), key=lambda p: p.stat().st_mtime)
    job = requests.get(f"{API}/api/jobs/{args.job_id}", timeout=120).json()
    company = job["company"]["name"] if isinstance(job.get("company"), dict) else job.get("company")

    old, new = master_blocks(), tailored_blocks(job)
    found_old, total_old = verify(old, master_pdf)
    found_new, total_new = verify(new, tailored_pdf)
    checks = {"master": f"{found_old}/{total_old} lines found in its PDF", "tailored": f"{found_new}/{total_new} lines found in its PDF"}
    print("rebuild check:", checks)
    diff = build_diff(old, new)
    out = PROJECT_ROOT / "data" / "generated_resumes" / f"Diff_{tailored_pdf.stem}.pdf"
    render(diff, master_pdf.name, tailored_pdf.name, f"{job['title']} at {company}", checks, out)
    print("diff written:", out)
    print({k: v for k, v in diff["stats"].items() if not isinstance(v, list)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
