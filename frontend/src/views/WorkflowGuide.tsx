import { useEffect, useState } from "react";
import { ArrowRight, CheckCircle2, ClipboardCheck, Mail, Search, Sparkles } from "lucide-react";
import { useReducedMotion } from "motion/react";
import { FOLLOW_UP_AFTER_DAYS, apiRequest, daysWithoutReply } from "../lib";
import { MetricTile } from "../components/MetricTile";
import { Card, HoverGrid } from "../components/ui/card-hover-effect";
import { Button as MovingBorderButton } from "../components/ui/moving-border";
import { Spotlight } from "../components/ui/spotlight";
import { TextGenerateEffect } from "../components/ui/text-generate-effect";
import { type Screen, type TrackedApplication } from "../types";

interface Facts {
  fit: number | null;
  remote: number | null;
  review: number | null;
  applications: TrackedApplication[];
  gmail: { connected: boolean; needs_reconnect?: boolean } | null;
  pendingStatements: number | null;
  waitingEmails: number | null;
}

interface Task {
  id: string;
  title: string;
  detail: string;
  button: string;
  screen: Screen;
}

async function safe<T>(path: string): Promise<T | null> {
  try {
    return await apiRequest<T>(path);
  } catch {
    return null; // one unavailable service must not hide the whole guide
  }
}

const total = (answer: { pagination: { total: number } } | null) => (answer ? answer.pagination.total : null);

// What to do now, most important first. Each task is worked out from your real data.
function tasksFrom(facts: Facts): Task[] {
  const tasks: Task[] = [];
  const apps = facts.applications;
  const readyToApply = apps.filter((a) => a.status === "ready_to_apply" || a.status === "preparing");
  const saved = apps.filter((a) => a.status === "saved");

  if (facts.gmail?.needs_reconnect) {
    tasks.push({
      id: "reconnect",
      title: "Reconnect Gmail",
      detail: "Google no longer accepts the saved sign-in, so replies are not updating your applications.",
      button: "Reconnect Gmail",
      screen: "email",
    });
  }
  if (readyToApply.length > 0) {
    const first = readyToApply[0];
    tasks.push({
      id: "apply",
      title: `Apply to ${first.job.title} at ${first.job.company}`,
      detail:
        "Open the job page, fill the form, upload your tailored resume and submit it yourself. When the confirmation email arrives, Gmail marks it Applied." +
        (readyToApply.length > 1 ? ` ${readyToApply.length - 1} more are waiting too.` : ""),
      button: "Open my applications",
      screen: "applications",
    });
  }
  if (saved.length > 0) {
    const first = saved[0];
    tasks.push({
      id: "tailor",
      title: `Tailor your resume for ${first.job.title} at ${first.job.company}`,
      detail: "You saved this job. Tailoring shows what it asks for and builds a resume from your confirmed experience.",
      button: "Open Resume",
      screen: "resume",
    });
  }
  const quiet = apps.filter((a) => daysWithoutReply(a) !== null);
  if (quiet.length > 0) {
    tasks.push({
      id: "follow-up",
      title: `Follow up on ${quiet.length} application${quiet.length === 1 ? "" : "s"} with no reply`,
      detail: `Applied ${FOLLOW_UP_AFTER_DAYS}+ days ago and still no answer, such as ${quiet[0].job.title} at ${quiet[0].job.company}. A short, polite note to the recruiter is normal; Contacts can draft it.`,
      button: "Open my applications",
      screen: "applications",
    });
  }
  if ((facts.pendingStatements ?? 0) > 0) {
    tasks.push({
      id: "statements",
      title: `Confirm ${facts.pendingStatements} resume statement${facts.pendingStatements === 1 ? "" : "s"}`,
      detail: "Tailored resumes only use statements you confirmed, so unconfirmed ones are left out.",
      button: "Open Resume",
      screen: "resume",
    });
  }
  if ((facts.waitingEmails ?? 0) > 0) {
    tasks.push({
      id: "emails",
      title: `${facts.waitingEmails} application${facts.waitingEmails === 1 ? "" : "s"} found in your email need a role`,
      detail: "The email did not say which job it was. Type the role to add it to your applications, or press Not mine.",
      button: "Open Email updates",
      screen: "email",
    });
  }
  if (facts.gmail && !facts.gmail.connected && !facts.gmail.needs_reconnect) {
    tasks.push({
      id: "connect",
      title: "Connect Gmail (read-only)",
      detail: "Lets JobPilot notice confirmations, interviews and rejections. It never sends or deletes mail.",
      button: "Open Email updates",
      screen: "email",
    });
  }
  if ((facts.review ?? 0) > 0) {
    tasks.push({
      id: "review",
      title: `${facts.review} job${facts.review === 1 ? "" : "s"} need your decision`,
      detail: "They fit your role and place, but something is unclear, often the years of experience. Accept the ones that look right.",
      button: "Find jobs",
      screen: "jobs",
    });
  }
  tasks.push({
    id: "find",
    title: "Find a job to apply to",
    detail:
      facts.fit !== null
        ? `${facts.fit} jobs fit your experience today${facts.remote ? `, plus ${facts.remote} remote` : ""}. The best match is at the top.`
        : "Open Find jobs to see the jobs that fit your experience.",
    button: "Find jobs",
    screen: "jobs",
  });
  return tasks;
}

export function WorkflowGuide({ onNavigate }: { onNavigate: (screen: Screen) => void }) {
  const [facts, setFacts] = useState<Facts | null>(null);
  const reduceMotion = useReducedMotion();

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      safe<{ pagination: { total: number } }>("/api/jobs?review_scope=main&limit=1"),
      safe<{ pagination: { total: number } }>("/api/jobs?review_scope=remote&limit=1"),
      safe<{ pagination: { total: number } }>("/api/jobs?review_scope=review&limit=1"),
      safe<{ items: TrackedApplication[] }>("/api/applications"),
      safe<{ connected: boolean; needs_reconnect?: boolean }>("/api/email/status"),
      safe<{ pending_count: number }>("/api/evidence/summary"),
      safe<{ items: unknown[] }>("/api/email/suggestions?review_status=pending"),
    ]).then(([fit, remote, review, applications, gmail, evidence, suggestions]) => {
      if (cancelled) return;
      setFacts({
        fit: total(fit),
        remote: total(remote),
        review: total(review),
        applications: applications?.items ?? [],
        gmail,
        pendingStatements: evidence ? evidence.pending_count : null,
        waitingEmails: suggestions ? suggestions.items.length : null,
      });
    });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!facts) {
    return (
      <div className="space-y-5" aria-busy="true">
        <section className="panel min-h-[24rem] rounded-2xl p-5 sm:min-h-[22rem] sm:p-8" aria-label="Your next step">
          <p className="text-xs font-bold uppercase tracking-[0.18em] text-blue-300">Your next step</p>
          <h2 className="mt-2 text-lg font-semibold tracking-tight text-white sm:text-xl">Checking what needs your attention...</h2>
        </section>
        <div className="grid grid-cols-2 gap-3 xl:grid-cols-4" aria-hidden="true">
          {[1, 2, 3, 4].map((n) => (
            <div key={n} className="panel min-h-[7.5rem] rounded-2xl" />
          ))}
        </div>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4" aria-hidden="true">
          {[1, 2, 3, 4].map((n) => (
            <div key={n} className="panel min-h-[13rem] rounded-2xl" />
          ))}
        </div>
      </div>
    );
  }

  const [next, ...later] = tasksFrom(facts);
  const waitingToApply = facts.applications.filter((a) => a.status === "ready_to_apply" || a.status === "preparing").length;
  // "Applied" counts every application that left your side, whatever happened to it afterwards.
  const afterApplying = ["applied", "assessment", "interview", "offer", "rejected"];
  const appliedCount = facts.applications.filter((a) => afterApplying.includes(a.status)).length;
  const respondedCount = facts.applications.filter((a) => afterApplying.includes(a.status) && a.status !== "applied").length;
  const steps = [
    {
      number: 1,
      icon: Search,
      title: "Find jobs",
      text: "Jobs in India that fit your experience, scored against your resume.",
      live: facts.fit !== null ? `${facts.fit} jobs fit you${facts.remote ? ` · ${facts.remote} remote` : ""}` : "",
      button: "Find jobs",
      screen: "jobs" as Screen,
    },
    {
      number: 2,
      icon: Sparkles,
      title: "Track and tailor",
      text: "Press Track on a job you like, then Tailor. JobPilot lists what the job asks for and builds a resume from your confirmed experience only.",
      live: `${facts.applications.length} tracked`,
      button: "Open Resume",
      screen: "resume" as Screen,
    },
    {
      number: 3,
      icon: ClipboardCheck,
      title: "Apply on the company site",
      text: "Open the job page, fill the form (the browser extension helps), upload your resume and submit. JobPilot never submits for you.",
      live: waitingToApply > 0 ? `${waitingToApply} waiting for you to apply` : "Nothing waiting",
      button: "My applications",
      screen: "applications" as Screen,
    },
    {
      number: 4,
      icon: Mail,
      title: "Email keeps it up to date",
      text: "With Gmail connected (read-only), confirmations, interviews and rejections update each application on their own.",
      live: facts.gmail?.needs_reconnect ? "Needs reconnecting" : facts.gmail?.connected ? "Gmail connected" : "Gmail not connected",
      button: "Email updates",
      screen: "email" as Screen,
    },
  ];

  return (
    <div className="space-y-5">
      <section className="panel relative overflow-hidden rounded-2xl border border-blue-300/25 p-5 sm:p-8" aria-label="Your next step">
        <div className="hero-grid pointer-events-none absolute inset-0" aria-hidden="true" />
        <Spotlight className="-top-40 left-0 md:-top-24 md:left-32" fill="#7c9bff" />
        <div className="relative z-10">
        <p className="text-xs font-bold uppercase tracking-[0.18em] text-blue-300">Your next step</p>
        {reduceMotion ? (
          <h2 className="mt-2 text-xl font-semibold tracking-tight text-white sm:text-2xl">{next.title}</h2>
        ) : (
          <div role="heading" aria-level={2} aria-label={next.title} className="mt-1">
            <TextGenerateEffect key={next.id} words={next.title} staggerSeconds={0.05} duration={0.35} className="text-xl font-semibold sm:text-2xl" />
          </div>
        )}
        <p className="mt-2 max-w-3xl text-[13px] leading-6 text-slate-300">{next.detail}</p>
        <div className="mt-5 flex flex-wrap items-center gap-3">
          <MovingBorderButton
            borderRadius="0.85rem"
            duration={4000}
            containerClassName="h-11 w-auto"
            className="gap-2 bg-slate-900/90 px-5 text-[13px] font-semibold text-white"
            onClick={() => onNavigate(next.screen)}
          >
            {next.button}
            <ArrowRight size={15} />
          </MovingBorderButton>
          <span className="text-xs text-slate-400">JobPilot never submits or sends anything for you.</span>
        </div>
        {later.length > 1 && (
          <div className="mt-6 border-t border-slate-700/50 pt-4">
            <p className="text-xs font-medium text-slate-400">Also waiting</p>
            <ul className="mt-2 space-y-2">
              {later.slice(0, -1).slice(0, 3).map((task) => (
                <li key={task.id} className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-slate-300">
                  <span>{task.title}</span>
                  <button className="secondary-button !px-3 !py-1.5 text-xs" onClick={() => onNavigate(task.screen)}>
                    {task.button}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        </div>
      </section>

      <section aria-label="Your search in numbers" className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <MetricTile label="Jobs that fit you" value={facts.fit} hint={facts.remote ? `plus ${facts.remote} remote` : "in India today"} />
        <MetricTile label="Tracked" value={facts.applications.length} hint={`${waitingToApply} waiting for you to apply`} />
        <MetricTile label="Applications sent" value={appliedCount} hint={`${appliedCount - respondedCount} still waiting for a reply`} />
        <MetricTile label="Response rate" value={appliedCount > 0 ? Math.round((respondedCount / appliedCount) * 100) : null} suffix="%" hint={`${respondedCount} of ${appliedCount} replied`} />
      </section>

      <section aria-label="How JobPilot works">
        <h3 className="text-sm font-semibold text-slate-100">How it works</h3>
        <HoverGrid
          className="mt-2"
          items={steps.map((step) => {
            const Icon = step.icon;
            return {
              key: String(step.number),
              node: (
              <Card className="relative z-20 h-full">
                <div className="flex h-full flex-col">
                <div className="flex items-center gap-2.5">
                  <span className="grid h-6 w-6 place-items-center rounded-full bg-blue-400/15 text-xs font-bold text-blue-200">{step.number}</span>
                  <Icon size={15} className="text-slate-400" />
                  <h4 className="text-[13px] font-semibold text-slate-100">{step.title}</h4>
                </div>
                <p className="mt-2 flex-1 text-xs leading-5 text-slate-400">{step.text}</p>
                <p className="mt-3 flex items-center gap-1.5 text-xs font-medium text-slate-200">
                  <CheckCircle2 size={12} className="text-emerald-300" />
                  {step.live || "Ready"}
                </p>
                <button className="secondary-button mt-3 !px-3 !py-2 text-xs" onClick={() => onNavigate(step.screen)}>
                  {step.button}
                </button>
                </div>
              </Card>
              ),
            };
          })}
        />
      </section>
    </div>
  );
}
