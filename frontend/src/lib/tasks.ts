// What to do now, most important first. Each task is worked out from your real data.
import { FOLLOW_UP_AFTER_DAYS, daysWithoutReply } from "../lib";
import { type Screen, type TrackedApplication } from "../types";

export interface Facts {
  fit: number | null;
  remote: number | null;
  review: number | null;
  applications: TrackedApplication[];
  gmail: { connected: boolean; needs_reconnect?: boolean } | null;
  pendingStatements: number | null;
  waitingEmails: number | null;
}

export interface Task {
  id: string;
  title: string;
  detail: string;
  button: string;
  screen: Screen;
  // set when the task is about one application, so it can be opened directly
  applicationId?: number;
}

const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? "" : "s"}`;

export function tasksFrom(facts: Facts): Task[] {
  const tasks: Task[] = [];
  const apps = facts.applications;
  const unsent = apps.filter((a) => a.status === "ready_to_apply" || a.status === "preparing" || a.status === "saved");
  // Never tell you to prepare or apply for a posting that has been taken down.
  const closed = unsent.filter((a) => a.job.is_active === false);
  const open = unsent.filter((a) => a.job.is_active !== false);
  const ready = open.filter((a) => a.status !== "saved");
  const saved = open.filter((a) => a.status === "saved");

  if (facts.gmail?.needs_reconnect) {
    tasks.push({ id: "reconnect", title: "Reconnect Gmail", detail: "Google no longer accepts the saved sign-in, so replies are not updating your applications.", button: "Reconnect", screen: "email" });
  }
  if (ready.length > 0) {
    const first = ready[0];
    tasks.push({
      id: "apply",
      title: `Apply to ${first.job.title} at ${first.job.company}`,
      detail: "Fill the form on the company's page, upload your tailored resume and submit it yourself. The confirmation email marks it Applied." + (ready.length > 1 ? ` ${ready.length - 1} more waiting.` : ""),
      button: "Open application",
      screen: "applications",
      applicationId: first.id,
    });
  }
  if (saved.length > 0) {
    const first = saved[0];
    tasks.push({ id: "tailor", title: `Tailor your resume for ${first.job.title} at ${first.job.company}`, detail: "You saved this job. Tailoring shows what it asks for and builds a resume from your confirmed experience.", button: "Open application", screen: "applications", applicationId: first.id });
  }
  if (closed.length > 0) {
    const first = closed[0];
    tasks.push({
      id: "closed",
      title: `Posting closed: ${first.job.title} at ${first.job.company}`,
      detail: "It is no longer on the employer's job list, so there is nothing to apply to. Open it and remove it from your list, or mark it withdrawn." + (closed.length > 1 ? ` ${closed.length - 1} more like this.` : ""),
      button: "Open application",
      screen: "applications",
      applicationId: first.id,
    });
  }
  const quiet = apps.filter((a) => daysWithoutReply(a) !== null);
  if (quiet.length > 0) {
    tasks.push({
      id: "follow-up",
      title: `Follow up on ${plural(quiet.length, "application")} with no reply`,
      detail: `Applied ${FOLLOW_UP_AFTER_DAYS}+ days ago and still no answer, such as ${quiet[0].job.title} at ${quiet[0].job.company}. A short, polite note to the recruiter is normal.`,
      button: "Open application",
      screen: "applications",
      applicationId: quiet[0].id,
    });
  }
  if ((facts.pendingStatements ?? 0) > 0) {
    tasks.push({ id: "statements", title: `Confirm ${plural(facts.pendingStatements ?? 0, "resume statement")}`, detail: "Tailored resumes only use statements you confirmed, so unconfirmed ones are left out.", button: "Review", screen: "resume" });
  }
  if ((facts.waitingEmails ?? 0) > 0) {
    tasks.push({ id: "emails", title: `Name the role for ${plural(facts.waitingEmails ?? 0, "application")} found in your email`, detail: "The email did not say which job it was.", button: "Open inbox", screen: "email" });
  }
  if (facts.gmail && !facts.gmail.connected && !facts.gmail.needs_reconnect) {
    tasks.push({ id: "connect", title: "Connect Gmail, read-only", detail: "Lets JobPilot notice confirmations, interviews and rejections. It never sends or deletes mail.", button: "Connect", screen: "email" });
  }
  if ((facts.review ?? 0) > 0) {
    tasks.push({ id: "review", title: `Decide on ${plural(facts.review ?? 0, "unclear job")}`, detail: "They fit your role and place, but something is unclear, often the years of experience.", button: "Open jobs", screen: "jobs" });
  }
  tasks.push({
    id: "find",
    title: "Find a job to apply to",
    detail: facts.fit !== null ? `${facts.fit} jobs fit your experience today${facts.remote ? `, plus ${facts.remote} remote` : ""}. The best match is at the top.` : "Open Jobs to see the ones that fit your experience.",
    button: "Open jobs",
    screen: "jobs",
  });
  return tasks;
}
