import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { StageBars } from "../components/charts";
import { ErrorBoundary } from "../components/error-boundary";
import { ScoreRing } from "../components/ui/score-ring";
import { tasksFrom, type Facts } from "../lib/tasks";
import { type Job } from "../types";
import { SkillEvidence } from "../views/JobsView";

afterEach(cleanup);

function Broken(): never {
  throw new Error("broken on purpose");
}

describe("ErrorBoundary", () => {
  it("shows a message instead of a blank page", () => {
    const quiet = vi.spyOn(console, "error").mockImplementation(() => {});
    render(<ErrorBoundary><Broken /></ErrorBoundary>);
    expect(screen.getByRole("alert").textContent).toContain("This screen could not be shown");
    quiet.mockRestore();
  });
});

describe("ScoreRing", () => {
  it("names the score for screen readers", () => {
    render(<ScoreRing score={61.6} />);
    expect(screen.getByRole("img").getAttribute("aria-label")).toBe("Match 62 out of 100");
  });
});

describe("StageBars", () => {
  it("opens the list when a stage is pressed", () => {
    const onSelect = vi.fn();
    render(<StageBars bars={[{ label: "Applied", value: 3 }]} onSelect={onSelect} />);
    fireEvent.click(screen.getByRole("button"));
    expect(onSelect).toHaveBeenCalledOnce();
  });
});

describe("tasksFrom", () => {
  it("does not tell you to apply to a posting that was taken down", () => {
    const application = (id: number, is_active: boolean) => ({ id, status: "ready_to_apply", applied_at: null, job: { title: `Role ${id}`, company: "Acme", is_active } });
    const facts = { applications: [application(1, false), application(2, true)], gmail: null, fit: 0, remote: 0, review: 0, pendingStatements: 0, waitingEmails: 0 } as unknown as Facts;
    const titles = tasksFrom(facts).map((task) => task.title);
    expect(titles[0]).toBe("Apply to Role 2 at Acme");
    expect(titles).toContain("Posting closed: Role 1 at Acme");
  });
});

describe("SkillEvidence", () => {
  const job = {
    match: {
      required_skills: ["React", "Python", "Go"],
      matched_required_skills: ["React", "Python"],
      preferred_skills: [],
      matched_preferred_skills: [],
      unconfirmed_skills: ["Python"],
    },
  } as unknown as Job;

  it("tells confirmed, unconfirmed and missing skills apart", () => {
    render(<SkillEvidence job={job} />);
    expect(screen.getByLabelText("Found").parentElement?.textContent).toContain("React");
    expect(screen.getByLabelText("Not confirmed").parentElement?.textContent).toContain("Python");
    expect(screen.getByLabelText("Not found").parentElement?.textContent).toContain("Go");
  });
});
