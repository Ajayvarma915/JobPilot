import { useState } from "react";
import { CheckCircle2, ExternalLink, KanbanSquare, List, LoaderCircle, Plus, RefreshCw, Save, Search, Trash2 } from "lucide-react";
import ApplicationPreparationPanel from "../components/ApplicationPreparationPanel";
import { ApplicationHistory } from "./ApplicationHistory";
import { InterviewPrep } from "./InterviewPrep";
import { EmptyState, SectionHeading } from "../components";
import { CompanyTile } from "../components/ui/company-tile";
import { Drawer } from "../components/ui/drawer";
import { cn } from "../lib/cn";
import { apiRequest, daysWithoutReply, errorText, formatNumber } from "../lib";
import { formatDay } from "../lib/format";
import { APPLICATION_STATUSES, type ApplicationStats, type ApplicationStatus, type ApplicationUpdatePayload, type TrackedApplication } from "../types";

const UNSENT: ApplicationStatus[] = ["saved", "preparing", "ready_to_apply"];

// The stage order of the list, and what to do at each stage.
const STAGE_ORDER: Record<ApplicationStatus, number> = {
  ready_to_apply: 0, preparing: 1, saved: 2, applied: 3, assessment: 4, interview: 5, offer: 6, rejected: 7, withdrawn: 8,
};
const STATUS_HINT: Record<ApplicationStatus, string> = {
  saved: "Tailor your resume for this job, then apply on the company's page.",
  preparing: "Finish your resume, then apply on the company's page.",
  ready_to_apply: "Apply on the company's page and upload your resume. Your inbox marks it Applied when the confirmation arrives.",
  applied: "Waiting for a reply. This updates on its own when the company writes back.",
  assessment: "An assessment is waiting. Finish it before the deadline in the email.",
  interview: "Interview stage. Prepare below and note the date in Follow-up date.",
  offer: "You have an offer. Read it carefully before you answer.",
  rejected: "Closed. Keep it for your records or remove it.",
  withdrawn: "You withdrew this application.",
};
const STATUS_DOT: Record<ApplicationStatus, string> = {
  saved: "bg-slate-500", preparing: "bg-slate-400", ready_to_apply: "bg-blue-400", applied: "bg-blue-400",
  assessment: "bg-amber-300", interview: "bg-amber-300", offer: "bg-emerald-400", rejected: "bg-rose-400", withdrawn: "bg-slate-600",
};
const COLUMNS: Array<{ title: string; statuses: ApplicationStatus[]; empty: string; tone: string }> = [
  { title: "To apply", statuses: ["ready_to_apply", "preparing", "saved"], empty: "Track a job to start here.", tone: "bg-ink" },
  { title: "Applied", statuses: ["applied"], empty: "Sent applications wait here for a reply.", tone: "bg-blue-400" },
  { title: "In progress", statuses: ["assessment", "interview", "offer"], empty: "Assessments, interviews and offers.", tone: "bg-bar" },
  { title: "Closed", statuses: ["rejected", "withdrawn"], empty: "Nothing closed.", tone: "bg-slate-700" },
];
const STEPS: Array<{ label: string; statuses: ApplicationStatus[] }> = [
  { label: "Saved", statuses: ["saved", "preparing", "ready_to_apply"] },
  { label: "Applied", statuses: ["applied"] },
  { label: "Assessment", statuses: ["assessment"] },
  { label: "Interview", statuses: ["interview"] },
  { label: "Offer", statuses: ["offer"] },
];

// Where this application stands on the way from saved to offer.
function Stages({ status }: { status: ApplicationStatus }) {
  const at = STEPS.findIndex((step) => step.statuses.includes(status));
  if (at < 0) return <p className="mt-4 text-[13px] font-semibold text-rose-300">{status === "rejected" ? "Closed: not selected" : "Closed: withdrawn"}</p>;
  return (
    <ol className="mt-4 grid grid-cols-5 gap-1" aria-label="Application stage">
      {STEPS.map((step, index) => (
        <li key={step.label} aria-current={index === at ? "step" : undefined}>
          <span className={cn("block h-1.5 rounded-full", index <= at ? "bg-bar" : "bg-surface")} aria-hidden="true" />
          <span className={cn("mt-1.5 block truncate text-xs", index === at ? "font-semibold text-slate-100" : "text-slate-500")}>{step.label}</span>
        </li>
      ))}
    </ol>
  );
}

const statusLabel = (status: ApplicationStatus) => APPLICATION_STATUSES.find((item) => item.value === status)?.label ?? status;
const dateLine = (application: TrackedApplication) => (application.applied_at ? `Applied ${formatDay(application.applied_at)}` : `Added ${formatDay(application.created_at)}`);

type UpdateApplication = (applicationId: number, update: ApplicationUpdatePayload) => Promise<TrackedApplication>;

function ApplicationDetail({
  application,
  onUpdate,
  onTailorResume,
  onRefresh,
  onRemoved,
}: {
  application: TrackedApplication;
  onUpdate: UpdateApplication;
  onTailorResume: (jobId: number) => Promise<void>;
  onRefresh: () => void;
  onRemoved: () => void;
}) {
  const [draftStatus, setDraftStatus] = useState<ApplicationStatus>(application.status);
  const [notes, setNotes] = useState(application.notes ?? "");
  const [nextAction, setNextAction] = useState(application.next_action ?? "");
  const [followUpDate, setFollowUpDate] = useState(application.follow_up_date ?? "");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);
  const [savedMessage, setSavedMessage] = useState(false);

  const handleUntrack = async () => {
    if (!window.confirm(`Remove "${application.job.title}" at ${application.job.company} from your pipeline? The job listing stays; only your tracking, notes and status history for it are removed.`)) {
      return;
    }
    setRemoving(true);
    setSaveError(null);
    try {
      await apiRequest(`/api/applications/${application.id}`, { method: "DELETE" });
      onRemoved();
      onRefresh();
    } catch (error) {
      setSaveError(errorText(error));
    } finally {
      setRemoving(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setSaveError(null);
    setSavedMessage(false);
    try {
      const updated = await onUpdate(application.id, {
        status: draftStatus,
        notes: notes.trim() || null,
        next_action: nextAction.trim() || null,
        follow_up_date: followUpDate || null,
      });
      setDraftStatus(updated.status);
      setNotes(updated.notes ?? "");
      setNextAction(updated.next_action ?? "");
      setFollowUpDate(updated.follow_up_date ?? "");
      setSavedMessage(true);
    } catch (error) {
      setSaveError(errorText(error));
    } finally {
      setSaving(false);
    }
  };

  const quiet = daysWithoutReply(application);

  return (
    <article>
      <header className="border-b border-slate-800 pb-4">
        <div className="flex items-start gap-4">
          <CompanyTile name={application.job.company} size={52} />
          <div className="min-w-0 flex-1">
            <h2 className="font-display text-2xl font-bold leading-7 text-slate-100">{application.job.title}</h2>
            <p className="mt-1 text-[13px] text-slate-300">
              {[application.job.company, application.job.location, dateLine(application), application.job.source === "email_application" ? "added from your email" : ""].filter(Boolean).join(" · ")}
            </p>
          </div>
        </div>
        <Stages status={application.status} />
      </header>
      <a className="secondary-button mt-3" href={application.job.url} target="_blank" rel="noreferrer">
        {application.job.source === "email_application" ? "Open the email" : "Open job page"} <ExternalLink size={13} />
      </a>

      {application.job.is_active === false && (
        <p role="note" className="mt-4 rounded-lg border border-amber-300/25 bg-amber-300/[0.07] px-3 py-2 text-[13px] leading-5 text-amber-100">
          {UNSENT.includes(application.status)
            ? "This posting is no longer on the employer's job list, so there is nothing to apply to."
            : "This posting is no longer on the employer's job list. The role may be filled or paused; your application can still be under review."}
        </p>
      )}
      <p className="mt-4 text-[13px] leading-5 text-slate-300">
        {application.job.is_active === false && UNSENT.includes(application.status) ? "Remove it from your list, or mark it withdrawn." : STATUS_HINT[application.status]}
      </p>
      {quiet !== null && (
        <p className="mt-2 rounded-lg border border-amber-300/25 bg-amber-300/[0.07] px-3 py-2 text-[13px] leading-5 text-amber-100">
          No reply for {quiet} days. A short, polite follow-up to the recruiter is normal now; Contacts can draft one.
        </p>
      )}

      <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="block text-xs text-slate-400">
          Status
          <select className="field mt-1.5" value={draftStatus} onChange={(event) => setDraftStatus(event.target.value as ApplicationStatus)}>
            {APPLICATION_STATUSES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select>
        </label>
        <label className="block text-xs text-slate-400">
          Follow-up date
          <input className="field mt-1.5" type="date" value={followUpDate} onChange={(event) => setFollowUpDate(event.target.value)} />
        </label>
        <label className="block text-xs text-slate-400 sm:col-span-2">
          Next action
          <input className="field mt-1.5" placeholder="Follow up with the recruiter" maxLength={500} value={nextAction} onChange={(event) => setNextAction(event.target.value)} />
        </label>
        <label className="block text-xs text-slate-400 sm:col-span-2">
          Notes
          <textarea className="field mt-1.5 resize-y" placeholder="Interview notes, referral contact, assessment details" maxLength={5000} value={notes} onChange={(event) => setNotes(event.target.value)} rows={3} />
        </label>
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
        <button className="secondary-button" onClick={() => void handleUntrack()} disabled={removing} title="Remove this from your pipeline. The job listing itself stays.">
          {removing ? <LoaderCircle size={13} className="loading-ring" /> : <Trash2 size={13} />}
          {removing ? "Removing…" : "Untrack"}
        </button>
        <div className="flex items-center gap-3 text-xs" role="status">
          {saveError && <span className="text-rose-300">{saveError}</span>}
          {!saveError && savedMessage && <span className="inline-flex items-center gap-1 text-emerald-300"><CheckCircle2 size={12} /> Saved</span>}
          <button className="primary-button" onClick={() => void handleSave()} disabled={saving}>
            {saving ? <LoaderCircle size={13} className="loading-ring" /> : <Save size={13} />}
            {saving ? "Saving…" : "Save changes"}
          </button>
        </div>
      </div>

      <ApplicationPreparationPanel
        applicationId={application.id}
        jobId={application.job_id}
        jobTitle={application.job.title}
        company={application.job.company}
        onTailorResume={onTailorResume}
        onRefresh={onRefresh}
      />
      <ApplicationHistory applicationId={application.id} status={application.status} />
      {["assessment", "interview", "offer"].includes(application.status) && <InterviewPrep applicationId={application.id} />}
    </article>
  );
}

function StatusTag({ status }: { status: ApplicationStatus }) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs text-slate-400">
      <span className={cn("h-1.5 w-1.5 rounded-full", STATUS_DOT[status])} />
      {statusLabel(status)}
    </span>
  );
}

export function ApplicationsView({
  applications,
  total,
  stats,
  loading,
  error,
  search,
  setSearch,
  statusFilter,
  setStatusFilter,
  openId,
  onOpen,
  onRefresh,
  onUpdate,
  onDiscoverJobs,
  onTailorResume,
}: {
  applications: TrackedApplication[];
  total: number;
  stats: ApplicationStats | null;
  loading: boolean;
  error: string | null;
  search: string;
  setSearch: (value: string) => void;
  statusFilter: ApplicationStatus | "all";
  setStatusFilter: (value: ApplicationStatus | "all") => void;
  openId: number | null;
  onOpen: (id: number | null) => void;
  onRefresh: () => void;
  onUpdate: UpdateApplication;
  onDiscoverJobs: () => void;
  onTailorResume: (jobId: number) => Promise<void>;
}) {
  const [layout, setLayout] = useState<"board" | "list">("board");
  const needle = search.trim().toLowerCase();
  // The ones that need you come first; closed ones go last.
  const matching = applications
    .filter((item) => !needle || `${item.job.title} ${item.job.company} ${item.notes ?? ""}`.toLowerCase().includes(needle))
    .sort((a, b) => STAGE_ORDER[a.status] - STAGE_ORDER[b.status] || b.updated_at.localeCompare(a.updated_at));
  const listed = matching.filter((item) => statusFilter === "all" || item.status === statusFilter);
  const open = applications.find((item) => item.id === openId) ?? null;

  const count = (status: ApplicationStatus) => stats?.by_status[status] ?? 0;
  const sent = count("applied") + count("assessment") + count("interview") + count("offer") + count("rejected");
  const replied = sent - count("applied");
  const summary = `${formatNumber(stats?.total ?? total)} tracked · ${sent} sent · ${sent ? `${Math.round((replied / sent) * 100)}% replied` : "no replies yet"}`;

  const card = (application: TrackedApplication, showStatus: boolean) => {
    const quiet = daysWithoutReply(application);
    return (
      <li key={application.id}>
        <button type="button" onClick={() => onOpen(application.id)} className="panel panel-hover block w-full rounded-xl p-3 text-left">
          <span className="flex items-start gap-3">
            <CompanyTile name={application.job.company} size={32} />
            <span className="min-w-0 flex-1">
              <span className="line-clamp-2 text-[13px] font-semibold leading-5 text-slate-100">{application.job.title}</span>
              <span className="block truncate text-xs text-slate-500">{application.job.company}</span>
            </span>
          </span>
          <span className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
            <span>{dateLine(application)}</span>
            {showStatus && <StatusTag status={application.status} />}
            {quiet !== null && <span className="font-medium text-amber-200">No reply · {quiet} days</span>}
            {application.job.is_active === false && <span className="chip chip-miss">Posting closed</span>}
          </span>
        </button>
      </li>
    );
  };

  return (
    <div className="space-y-5">
      <SectionHeading
        title="Applications"
        description={summary}
        right={
          <div className="flex flex-wrap gap-2">
            <button className="icon-button" onClick={onRefresh} disabled={loading} aria-label="Refresh applications" title="Refresh">
              <RefreshCw size={14} className={loading ? "loading-ring" : ""} />
            </button>
            <button className="primary-button" onClick={onDiscoverJobs}>
              <Plus size={14} /> Find jobs
            </button>
          </div>
        }
      />

      <div className="flex flex-wrap items-center gap-2">
        <label className="relative block min-w-0 flex-1 sm:max-w-xs">
          <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
          <input className="field !pl-9" placeholder="Company, role or note" value={search} onChange={(event) => setSearch(event.target.value)} aria-label="Search applications" />
        </label>
        {layout === "list" && (
          <select className="field !w-auto" aria-label="Filter applications by status" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as ApplicationStatus | "all")}>
            <option value="all">All statuses</option>
            {APPLICATION_STATUSES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select>
        )}
        <div className="ml-auto flex items-center gap-1 rounded-lg border border-white/10 p-0.5">
          {([["board", "Board view", KanbanSquare], ["list", "List view", List]] as const).map(([value, label, Icon]) => (
            <button key={value} type="button" aria-pressed={layout === value} aria-label={label} title={label} onClick={() => setLayout(value)} className={cn("grid h-7 w-8 place-items-center rounded-md", layout === value ? "bg-ink text-[#fff]" : "text-slate-500 hover:text-slate-100")}>
              <Icon size={14} />
            </button>
          ))}
        </div>
      </div>
      {total > applications.length && <p className="text-xs text-slate-500">Showing the 100 most recently updated records.</p>}

      {error && <p className="rounded-lg border border-rose-400/20 bg-rose-400/[0.06] p-3 text-[13px] text-rose-200">{error}</p>}

      {loading && applications.length === 0 ? (
        <div className="panel flex min-h-56 items-center justify-center gap-3 rounded-2xl text-sm text-slate-400">
          <LoaderCircle className="loading-ring" size={16} /> Loading your applications…
        </div>
      ) : applications.length === 0 ? (
        <div className="panel rounded-2xl pb-6 text-center">
          <EmptyState icon={KanbanSquare} title="No applications yet" message="Track a job to follow its status, follow-ups, assessments and interviews here." />
          <button className="primary-button" onClick={onDiscoverJobs}><Plus size={14} /> Find jobs</button>
        </div>
      ) : layout === "board" ? (
        <div className="grid grid-cols-1 items-start gap-3 md:grid-cols-2 xl:grid-cols-4">
          {COLUMNS.map((column) => {
            const items = matching.filter((item) => column.statuses.includes(item.status));
            return (
              <section key={column.title} aria-label={column.title} className="min-w-0 rounded-xl bg-slate-800/50 p-2">
                <h2 className="mb-2 flex items-center gap-2 px-1.5 py-1 text-[13px] font-semibold text-slate-100">
                  <span className={cn("h-2 w-2 rounded-full", column.tone)} aria-hidden="true" />
                  {column.title}
                  <span className="ml-auto tabular-nums text-slate-500">{items.length}</span>
                </h2>
                {items.length === 0 ? (
                  <p className="p-3 text-xs leading-5 text-slate-500">{column.empty}</p>
                ) : (
                  <ul className="space-y-2">{items.map((item) => card(item, column.statuses.length > 1))}</ul>
                )}
              </section>
            );
          })}
        </div>
      ) : listed.length === 0 ? (
        <div className="panel rounded-2xl">
          <EmptyState icon={Search} title="No matching applications" message="Try a different search or status." />
        </div>
      ) : (
        <ul className="panel divide-y divide-slate-800 overflow-hidden rounded-2xl">
          {listed.map((item) => (
            <li key={item.id}>
              <button type="button" onClick={() => onOpen(item.id)} className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 px-4 py-3 text-left hover:bg-white/[0.03] sm:grid-cols-[minmax(0,1fr)_130px_130px]">
                <span className="min-w-0">
                  <span className="block truncate text-[13px] font-semibold text-slate-100">{item.job.title}</span>
                  <span className="block truncate text-xs text-slate-500">{item.job.company}</span>
                </span>
                <StatusTag status={item.status} />
                <span className="hidden text-right text-xs text-slate-500 sm:block">{dateLine(item)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      <Drawer open={open !== null} onClose={() => onOpen(null)} title={open ? `${open.job.company} application` : "Application"}>
        {open && (
          <ApplicationDetail
            key={open.id}
            application={open}
            onUpdate={onUpdate}
            onTailorResume={onTailorResume}
            onRefresh={onRefresh}
            onRemoved={() => onOpen(null)}
          />
        )}
      </Drawer>
    </div>
  );
}
