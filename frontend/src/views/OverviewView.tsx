import { useEffect, useState, type ReactNode } from "react";
import { ArrowRight, ArrowUpRight, ChevronRight, RefreshCw } from "lucide-react";
import { SectionHeading } from "../components";
import { Columns, StageBars } from "../components/charts";
import { CompanyTile } from "../components/ui/company-tile";
import { ScoreRing } from "../components/ui/score-ring";
import { apiRequest } from "../lib";
import { tasksFrom, type Facts } from "../lib/tasks";
import { type ApplicationStatus, type EvidenceSummary, type Job, type Screen, type TrackedApplication } from "../types";

async function safe<T>(path: string): Promise<T | null> {
  try {
    return await apiRequest<T>(path);
  } catch {
    return null; // one unavailable service must not hide the whole page
  }
}

function useFacts(reload: number): Facts | null {
  const [facts, setFacts] = useState<Facts | null>(null);
  const [counts, setCounts] = useState<Pick<Facts, "fit" | "remote" | "review">>({ fit: null, remote: null, review: null });

  // The quick answers draw the page at once; the job counts take longer and are filled in when they arrive.
  useEffect(() => {
    let cancelled = false;
    Promise.all([
      safe<{ items: TrackedApplication[] }>("/api/applications"),
      safe<{ connected: boolean; needs_reconnect?: boolean }>("/api/email/status"),
      safe<{ pending_count: number }>("/api/evidence/summary"),
      safe<{ items: unknown[] }>("/api/email/suggestions?review_status=pending"),
    ]).then(([applications, gmail, evidence, suggestions]) => {
      if (cancelled) return;
      setFacts({
        fit: null,
        remote: null,
        review: null,
        applications: applications?.items ?? [],
        gmail,
        pendingStatements: evidence ? evidence.pending_count : null,
        waitingEmails: suggestions ? suggestions.items.length : null,
      });
    });
    type Page = { pagination: { total: number } };
    // The same filters the Jobs screen starts with, so both show the same numbers (remote jobs ignore location).
    const count = (scope: string) => safe<Page>(`/api/jobs?review_scope=${scope}&limit=1${scope === "remote" ? "" : "&location=India"}`).then((page) => page?.pagination.total ?? null);
    Promise.all([count("main"), count("remote"), count("review")]).then(([fit, remote, review]) => {
      if (!cancelled) setCounts({ fit, remote, review });
    });
    return () => {
      cancelled = true;
    };
  }, [reload]);

  return facts && { ...facts, ...counts };
}

const STAGES: Array<{ label: string; statuses: ApplicationStatus[] }> = [
  { label: "To apply", statuses: ["saved", "preparing", "ready_to_apply"] },
  { label: "Applied", statuses: ["applied"] },
  { label: "In progress", statuses: ["assessment", "interview", "offer"] },
  { label: "Closed", statuses: ["rejected", "withdrawn"] },
];

const shortDate = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short" });
const longDate = new Intl.DateTimeFormat(undefined, { weekday: "long", day: "numeric", month: "long" });

// Applications sent in each of the last eight weeks (weeks start on Monday).
function sentByWeek(applications: TrackedApplication[]) {
  const monday = new Date();
  monday.setHours(0, 0, 0, 0);
  monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7));
  return Array.from({ length: 8 }, (_, index) => {
    const start = new Date(monday);
    start.setDate(start.getDate() - (7 - index) * 7);
    const end = new Date(start);
    end.setDate(end.getDate() + 7);
    const value = applications.filter((item) => {
      if (!item.applied_at) return false;
      const at = new Date(item.applied_at);
      return at >= start && at < end;
    }).length;
    return { label: shortDate.format(start), value };
  });
}

const link = "inline-flex items-center gap-1 text-[13px] font-semibold text-slate-400 hover:text-slate-100";

function CardHeader({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-3 border-b border-slate-800 px-5 py-3.5">
      <h2 className="section-title">{title}</h2>
      {children}
    </div>
  );
}

export function OverviewView({
  jobs,
  evidence,
  loading,
  onExplore,
  onRefresh,
  onTailor,
  onBuild,
  onNavigate,
  onOpenApplication,
}: {
  jobs: Job[];
  evidence: EvidenceSummary | null;
  loading: boolean;
  onExplore: () => void;
  onRefresh: () => void;
  onTailor: (job: Job) => void;
  onBuild: () => void;
  onNavigate: (screen: Screen) => void;
  onOpenApplication: (applicationId: number) => void;
}) {
  const [reload, setReload] = useState(0);
  const facts = useFacts(reload);
  const [next, ...later] = facts ? tasksFrom(facts) : [];
  const waiting = later.filter((task) => task.id !== "find").slice(0, 3);
  const applications = facts?.applications ?? [];
  const inStatus = (...statuses: ApplicationStatus[]) => applications.filter((item) => statuses.includes(item.status)).length;
  const sent = inStatus("applied", "assessment", "interview", "offer", "rejected");
  const replied = sent - inStatus("applied");
  const confirmed = evidence && evidence.record_count > 0 ? Math.round((evidence.verified_count / evidence.record_count) * 100) : null;
  const go = (task: { screen: Screen; applicationId?: number }) => (task.applicationId ? onOpenApplication(task.applicationId) : onNavigate(task.screen));
  const figures = [
    { label: "Sent", value: sent },
    { label: "Replies", value: replied },
    { label: "Interviews", value: inStatus("interview") },
    { label: "Offers", value: inStatus("offer") },
  ];

  return (
    <div className="space-y-5">
      <SectionHeading
        title="Today"
        description={longDate.format(new Date())}
        right={
          <button
            type="button"
            className="icon-button"
            onClick={() => {
              setReload((value) => value + 1);
              onRefresh();
            }}
            disabled={loading}
            aria-label="Reload this page"
            title="Reload"
          >
            <RefreshCw size={15} className={loading ? "loading-ring" : ""} aria-hidden="true" />
          </button>
        }
      />

      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-12">
        <section className="panel overflow-hidden rounded-2xl lg:col-span-8" aria-label="Your next step">
          <CardHeader title="Next up" />
          {next ? (
            <>
              <div className="border-l-4 border-mint bg-mint-soft/60 px-5 py-4">
                <h3 className="font-display text-xl font-bold leading-6 text-slate-100">{next.title}</h3>
                <p className="mt-1 max-w-2xl text-[13px] leading-5 text-slate-400">{next.detail}</p>
                <button type="button" className="primary-button mt-3" onClick={() => go(next)}>
                  {next.button} <ArrowRight size={14} aria-hidden="true" />
                </button>
              </div>
              {waiting.length > 0 && (
                <ul className="divide-y divide-slate-800 border-t border-slate-800" aria-label="Also waiting">
                  {waiting.map((task) => (
                    <li key={task.id}>
                      <button type="button" onClick={() => go(task)} className="flex w-full items-center gap-3 px-5 py-2.5 text-left text-[13px] font-medium text-slate-200 hover:bg-slate-900">
                        <span className="min-w-0 flex-1 truncate">{task.title}</span>
                        <ChevronRight size={15} className="shrink-0 text-slate-500" aria-hidden="true" />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          ) : (
            <p className="p-5 text-sm text-slate-500" role="status">Checking what needs your attention…</p>
          )}
        </section>

        <section className="panel overflow-hidden rounded-2xl lg:col-span-4" aria-label="Your search so far">
          <CardHeader title="Your search">
            <button type="button" className={link} onClick={() => onNavigate("insights")}>Progress <ArrowRight size={13} aria-hidden="true" /></button>
          </CardHeader>
          <dl className="grid grid-cols-4 divide-x divide-slate-800 border-b border-slate-800">
            {figures.map((figure) => (
              <div key={figure.label} className="flex flex-col-reverse px-2 py-3 text-center">
                <dt className="truncate text-xs text-slate-500">{figure.label}</dt>
                <dd className="font-display text-[28px] font-bold leading-8 tabular-nums text-slate-100">{facts ? figure.value : "–"}</dd>
              </div>
            ))}
          </dl>
          <div className="px-5 py-3">
            <Columns bars={sentByWeek(applications)} unit="sent" describe={(bar) => `Week of ${bar.label}: ${bar.value} sent`} />
          </div>
        </section>

        <section className="panel overflow-hidden rounded-2xl lg:col-span-8" aria-label="Best matches">
          <CardHeader title="Best matches for you">
            <button type="button" className={link} onClick={onExplore}>
              {facts?.fit != null ? `See all ${facts.fit} jobs` : "See all jobs"} <ArrowRight size={13} aria-hidden="true" />
            </button>
          </CardHeader>
          {jobs.length > 0 ? (
            <ul className="divide-y divide-slate-800">
              {jobs.slice(0, 6).map((job) => (
                <li key={job.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-5 py-3 sm:flex-nowrap">
                  <CompanyTile name={job.company?.name} size={38} />
                  <div className="min-w-0 flex-1">
                    <h3 className="truncate text-sm font-semibold text-slate-100" title={job.title}>{job.title}</h3>
                    <p className="truncate text-xs text-slate-500">{[job.company?.name, job.location].filter(Boolean).join(" · ")}</p>
                    <ul className="mt-1.5 flex flex-wrap gap-1.5" aria-label="Skills the job asks for">
                      {job.match?.matched_required_skills.slice(0, 3).map((skill) => (
                        job.match?.unconfirmed_skills?.includes(skill)
                          ? <li key={skill} className="chip chip-check" title="In your profile, but not confirmed on the Resume screen">Confirm {skill}</li>
                          : <li key={skill} className="chip chip-have">{skill}</li>
                      ))}
                      {job.match?.missing_required_skills.slice(0, 2).map((skill) => (
                        <li key={skill} className="chip chip-miss" title="Not found in your profile">Missing {skill}</li>
                      ))}
                    </ul>
                  </div>
                  <ScoreRing match={job.match} size={40} />
                  <button type="button" className="secondary-button" onClick={() => onTailor(job)}>Tailor resume</button>
                  <a className="icon-button" href={job.url} target="_blank" rel="noreferrer" aria-label={`Posting for ${job.title}`} title="Open the posting">
                    <ArrowUpRight size={15} aria-hidden="true" />
                  </a>
                </li>
              ))}
            </ul>
          ) : (
            <p className="p-5 text-sm text-slate-500">{loading ? "Loading jobs…" : "No jobs yet. Open Jobs and press Update jobs now."}</p>
          )}
          <ul className="grid grid-cols-3 divide-x divide-slate-800 border-t border-slate-800 bg-slate-900/60" aria-label="Jobs waiting for you">
            {[
              { label: "match your experience", value: facts?.fit },
              { label: "remote, open to India", value: facts?.remote },
              { label: "need your decision", value: facts?.review },
            ].map((tile) => (
              <li key={tile.label}>
                <button type="button" onClick={onExplore} className="block w-full px-4 py-2.5 text-center text-xs text-slate-500 hover:bg-slate-900">
                  <span className="mr-1.5 font-display text-base font-bold tabular-nums text-slate-100">{tile.value ?? "–"}</span>
                  {tile.label}
                </button>
              </li>
            ))}
          </ul>
        </section>

        <div className="space-y-4 lg:col-span-4">
          <section className="panel overflow-hidden rounded-2xl" aria-label="Pipeline">
            <CardHeader title="Pipeline">
              <button type="button" className={link} onClick={() => onNavigate("applications")}>Open board <ArrowRight size={13} aria-hidden="true" /></button>
            </CardHeader>
            <div className="p-5">
              <StageBars bars={STAGES.map((stage) => ({ label: stage.label, value: inStatus(...stage.statuses) }))} onSelect={() => onNavigate("applications")} />
            </div>
          </section>

          <section className="panel overflow-hidden rounded-2xl" aria-label="Resume evidence">
            <CardHeader title="Resume evidence">
              <button type="button" className={link} onClick={onBuild}>Open <ArrowRight size={13} aria-hidden="true" /></button>
            </CardHeader>
            <div className="p-5">
              <p className="font-display text-[28px] font-bold leading-8 tabular-nums text-slate-100">{confirmed === null ? "–" : `${confirmed}%`}</p>
              <div className="mt-2 h-2 rounded-r-[4px] bg-slate-900" aria-hidden="true">
                <div className="h-full rounded-r-[4px] bg-bar" style={{ width: `${confirmed ?? 0}%` }} />
              </div>
              <p className="mt-2 text-xs leading-5 text-slate-500">
                {evidence ? `${evidence.verified_count} of ${evidence.record_count} statements confirmed. Only these go into a tailored resume.` : "No resume statements yet."}
              </p>
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
