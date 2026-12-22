import { API_BASE } from "./config";
import { type ApiError, type JobMatch } from "./types";

const numberFormat = new Intl.NumberFormat("en-IN");

export function formatNumber(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }

  return numberFormat.format(value);
}

export function compactText(value: string | null | undefined): string {
  return (value || "").replace(/\s+/g, " ").trim();
}

function parseSkills(value: string): string[] {
  return Array.from(
    new Set(
      value
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean),
    ),
  );
}

export function errorText(error: unknown): string {
  if (error instanceof Error) {
    return error.message;
  }

  return "An unexpected error occurred.";
}

export function categoryLabel(category: string): string {
  return category.replaceAll("_", " ");
}

export function makeResumeRequest(
  jobTitle: string,
  jobDescription: string,
  requiredSkills: string,
  preferredSkills: string,
  choices?: { jobId?: number | null; confirmedSkills?: string[]; includeReviewEvidenceIds?: string[] },
) {
  return {
    job_title: jobTitle.trim(),
    job_description: jobDescription.trim(),
    required_skills: parseSkills(requiredSkills),
    preferred_skills: parseSkills(preferredSkills),
    max_projects: 3,
    // Explicit, per-resume choices the user made on the resume screen.
    job_id: choices?.jobId ?? undefined,
    confirmed_skills: choices?.confirmedSkills ?? [],
    include_review_evidence_ids: choices?.includeReviewEvidenceIds ?? [],
  };
}

export async function apiRequest<T>(
  path: string,
  init?: RequestInit,
): Promise<T> {
  const headers = new Headers(init?.headers);

  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  let response: Response;

  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers,
    });
  } catch {
    throw new Error(
      `Unable to reach JobPilot${API_BASE ? ` at ${API_BASE}` : ""}. Make sure it is running (double-click Start JobPilot.bat).`,
    );
  }

  const rawText = await response.text();
  let data: unknown = {};

  if (rawText) {
    try {
      data = JSON.parse(rawText);
    } catch {
      data = { detail: rawText };
    }
  }

  if (!response.ok) {
    const detail = (data as ApiError)?.detail;

    throw new Error(
      typeof detail === "string"
        ? detail
        : `API request failed with HTTP ${response.status}.`,
    );
  }

  return data as T;
}

export function recommendationTone(
  recommendation: JobMatch["recommendation"],
): string {
  switch (recommendation) {
    case "strong_match":
      return "border-emerald-400/20 bg-emerald-400/[0.08] text-emerald-200";
    case "good_match":
      return "border-blue-400/20 bg-blue-400/[0.08] text-blue-200";
    case "review":
      return "border-amber-300/20 bg-amber-300/[0.08] text-amber-100";
    default:
      return "border-rose-400/20 bg-rose-400/[0.08] text-rose-200";
  }
}

const KNOWN_SOURCE_NAMES: Record<string, string> = {
  aristanetworks: "Arista Networks",
  razorpaysoftwareprivatelimited: "Razorpay",
  knowbe4: "KnowBe4",
  mongodb: "MongoDB",
  inmobi: "InMobi",
  gitlab: "GitLab",
  cred: "CRED",
  servicenow: "ServiceNow",
  browserstack: "BrowserStack",
  "cx_45001": "Oracle",
  "india_software_development": "Amazon",
  ycombinator: "Y Combinator",
  weworkremotely: "We Work Remotely",
  remoteok: "Remote OK",
  workingnomads: "Working Nomads",
};

// "greenhouse:coinbase" becomes "Coinbase", "remote_board:himalayas" becomes "Himalayas (remote board)".
export function sourceLabel(source: string): string {
  if (!source) return "Unknown";
  if (source === "email_application") return "From your email";
  if (source === "imported_link") return "Added by link";
  if (source === "google_careers") return "Google";
  if (source === "atlassian_careers") return "Atlassian";
  const [kind, ...rest] = source.split(":");
  const key = kind === "workday" || kind === "greenhouse" || kind === "smartrecruiters" ? rest[0] : rest[rest.length - 1];
  const name = KNOWN_SOURCE_NAMES[key ?? ""] ?? (key ? key.replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase()) : kind);
  return kind === "remote_board" ? `${name} (remote board)` : kind === "amazon_jobs" ? "Amazon" : name;
}

// Ten days without any reply is the point where a short, polite follow-up is normal and useful.
export const FOLLOW_UP_AFTER_DAYS = 10;

// Days since you applied, when the application is still just "Applied" (no reply of any kind) and that is
// long enough to follow up. Null otherwise. Any email that moved the stage would have changed the status.
export function daysWithoutReply(application: { status: string; applied_at: string | null }, now: Date = new Date()): number | null {
  if (application.status !== "applied" || !application.applied_at) return null;
  const days = Math.floor((now.getTime() - new Date(application.applied_at).getTime()) / 86_400_000);
  return days >= FOLLOW_UP_AFTER_DAYS ? days : null;
}
