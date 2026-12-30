import { SectionHeading } from "../components";
import { CheckCircle2, ExternalLink, LoaderCircle, Mail, RefreshCw, ShieldCheck } from "lucide-react";
import { formatNumber } from "../lib";
import { sentence } from "../lib/format";
import { EmailSuggestions } from "./EmailSuggestions";
import { EmailAutoUpdate } from "./EmailAutoUpdate";
import { type ApplicationStatus, type TrackedApplication } from "../types";

export interface GmailAccount {
  id: number;
  email_address: string;
  connected: boolean;
  needs_reconnect: boolean;
  connected_at: string | null;
  last_sync_at: string | null;
  last_sync_imported: number;
  last_sync_scanned: number;
  last_error: string | null;
}

export interface EmailConnectionStatus {
  provider: "gmail";
  oauth_configured: boolean;
  connected: boolean;
  needs_reconnect?: boolean;
  email_address: string | null;
  connected_at: string | null;
  last_sync_at: string | null;
  last_sync_imported: number;
  last_sync_scanned: number;
  last_error: string | null;
  requested_scope: string;
  stores_full_email_body: boolean;
  accounts?: GmailAccount[];
  can_add_account?: boolean;
}

export type EmailReviewFilter = "pending" | "approved" | "ignored";

type EmailEventType =
  | "application_confirmation"
  | "assessment_invitation"
  | "interview_invitation"
  | "offer"
  | "rejection";

export interface ApplicationEmailEvent {
  id: number;
  gmail_message_id: string;
  gmail_thread_id: string | null;
  account_email?: string | null;
  received_at: string | null;
  sender: string;
  subject: string;
  snippet: string;
  event_type: EmailEventType;
  classification_confidence: number;
  matched_application_id: number | null;
  match_confidence: number;
  proposed_status: ApplicationStatus;
  review_status: "pending" | "approved" | "ignored";
  review_note: string | null;
  before_status: string | null;
  after_status: string | null;
  reviewed_at: string | null;
  created_at: string;
  matched_job: {
    application_id: number;
    company: string;
    title: string;
    current_status: ApplicationStatus;
  } | null;
}

export interface EmailEventListResponse {
  items: ApplicationEmailEvent[];
  total: number;
  limit: number;
  offset: number;
}

export interface EmailSyncResult {
  status: string;
  query_days_back: number;
  scanned: number;
  imported: number;
  duplicates: number;
  unclassified: number;
  errors: number;
  review_required: number;
  auto_applied?: number;
  auto_tracked?: number;
  more_pages_pending: boolean;
  full_email_bodies_stored: boolean;
  account_errors?: { email_address: string | null; detail: string }[];
  note: string;
}

function emailEventLabel(eventType: EmailEventType): string {
  const labels: Record<EmailEventType, string> = {
    application_confirmation: "Application confirmation",
    assessment_invitation: "Online assessment",
    interview_invitation: "Interview invitation",
    offer: "Offer",
    rejection: "Rejection",
  };
  return labels[eventType];
}

function emailDateLabel(value: string | null): string {
  if (!value) return "Date unavailable";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "Date unavailable";
  return new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(parsed);
}

export function EmailIntelligenceView({
  connection,
  events,
  applications,
  loading,
  syncing,
  suggestionsKey,
  error,
  notice,
  selectedApplicationIds,
  eventFilter,
  pendingTotal,
  eventTotal,
  onFilterChange,
  onRefresh,
  onConnect,
  onSync,
  onDisconnect,
  onReview,
  onSelectApplication,
}: {
  connection: EmailConnectionStatus | null;
  events: ApplicationEmailEvent[];
  applications: TrackedApplication[];
  loading: boolean;
  syncing: boolean;
  suggestionsKey?: number;
  error: string | null;
  notice: string | null;
  selectedApplicationIds: Record<number, string>;
  eventFilter: EmailReviewFilter;
  pendingTotal: number;
  eventTotal: number;
  onFilterChange: (filter: EmailReviewFilter) => void;
  onRefresh: () => void;
  onConnect: (accountId?: number) => void;
  onSync: () => void;
  onDisconnect: (accountId?: number) => void;
  onReview: (
    eventId: number,
    decision: "approve" | "ignore",
    applicationId?: number,
  ) => void;
  onSelectApplication: (eventId: number, applicationId: string) => void;
}) {
  const accounts = connection?.accounts ?? [];
  return (
    <div className="space-y-5">
      <SectionHeading
        title="Inbox"
        description="Confirmations, assessments, interviews, offers and rejections found in your mail."
        right={
          <div className="flex flex-wrap gap-2">
            <button className="icon-button" onClick={onRefresh} disabled={loading} aria-label="Refresh" title="Refresh">
              <RefreshCw size={14} className={loading ? "loading-ring" : ""} />
            </button>
            <button
              className={connection?.connected ? "primary-button" : "secondary-button"}
              onClick={onSync}
              disabled={!connection?.connected || syncing}
              title={!connection?.connected ? "Connect Gmail before syncing" : "Read recent recruiting email"}
            >
              {syncing ? <LoaderCircle size={14} className="loading-ring" /> : <Mail size={14} />}
              {syncing ? "Syncing" : "Sync Gmail"}
            </button>
          </div>
        }
      />

      {error && <p className="rounded-lg border border-rose-400/20 bg-rose-400/[0.06] px-3 py-2 text-[13px] text-rose-200">{error}</p>}
      {notice && <p className="rounded-lg border border-emerald-400/20 bg-emerald-400/[0.06] px-3 py-2 text-[13px] text-emerald-200">{notice}</p>}

      {!connection?.oauth_configured && (
        <section className="rounded-2xl border border-amber-300/20 bg-amber-300/[0.045] p-5">
          <div className="flex items-start gap-3">
            <div className="mt-0.5 rounded-lg bg-amber-300/10 p-2 text-amber-200"><ShieldCheck size={17} /></div>
            <div className="min-w-0 flex-1">
              <h2 className="text-sm font-semibold text-amber-100">Google OAuth setup required</h2>
              <p className="mt-2 text-xs leading-5 text-slate-300">
                Create a Google OAuth Web application client, enable the Gmail API, and save its downloaded JSON file at:
              </p>
              <code className="mt-2 block overflow-x-auto rounded-lg border border-slate-700/70 bg-slate-900 px-3 py-2 text-xs text-slate-200">
                credentials/gmail_oauth_client.json
              </code>
              <p className="mt-2 text-xs leading-5 text-slate-400">
                Authorized redirect URI: <code className="text-slate-200">http://127.0.0.1:8000/api/email/oauth/callback</code>
              </p>
              <p className="mt-2 text-xs leading-5 text-slate-400">
                JobPilot requests only Gmail read-only access. For personal development, configure your Google account as a test user when the OAuth app is in testing mode.
              </p>
            </div>
          </div>
        </section>
      )}

      {accounts.length > 0 && (
        <section className="panel rounded-xl" aria-label="Gmail accounts">
          <ul className="divide-y divide-slate-800/80">
            {accounts.map((account) => (
              <li key={account.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                <div className="min-w-0 text-[13px]">
                  <p className="flex items-center gap-2 text-slate-200">
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${account.connected ? "bg-emerald-400" : "bg-amber-300"}`} />
                    <span className="truncate">{account.email_address}</span>
                    <span className="text-slate-500">{account.needs_reconnect ? "sign-in expired" : "read-only"}</span>
                  </p>
                  <p className="mt-1 text-xs text-slate-500">
                    {account.last_sync_at
                      ? `Last sync ${emailDateLabel(account.last_sync_at)}: ${formatNumber(account.last_sync_imported)} events from ${formatNumber(account.last_sync_scanned)} messages`
                      : "Not synced yet"}
                  </p>
                  {account.last_error && <p className="mt-1 text-xs text-amber-200">Last sync warning: {account.last_error}</p>}
                </div>
                <div className="flex gap-2">
                  {account.needs_reconnect && (
                    <button className="primary-button" onClick={() => onConnect(account.id)} aria-label={`Reconnect ${account.email_address}`}>
                      <ExternalLink size={14} /> Reconnect
                    </button>
                  )}
                  <button className="secondary-button" onClick={() => onDisconnect(account.id)} aria-label={`Disconnect ${account.email_address}`}>Disconnect</button>
                </div>
              </li>
            ))}
          </ul>
          {connection?.can_add_account && (
            <div className="flex flex-wrap items-center gap-3 border-t border-slate-800/80 px-4 py-3">
              <button className="secondary-button" onClick={() => onConnect()}>
                <Mail size={14} /> Add another Gmail
              </button>
              <p className="text-xs text-slate-500">For applications that go to a different address. Sync reads every account.</p>
            </div>
          )}
        </section>
      )}

      {accounts.length === 0 && connection?.oauth_configured && (
        <section className="rounded-2xl border border-slate-800/80 bg-surface p-5">
          <div className="flex flex-col justify-between gap-4 md:flex-row md:items-center">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">Connect your Gmail account</h2>
              <p className="mt-1 max-w-2xl text-xs leading-5 text-slate-400">
                Google will ask you to grant read-only permission. Authorization opens in a separate tab so you can return here afterwards.
              </p>
            </div>
            <button className="primary-button self-start" onClick={() => onConnect()}>
              <ExternalLink size={14} /> Connect Gmail
            </button>
          </div>
        </section>
      )}

      <section className="space-y-3">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-sm font-semibold text-slate-100">{eventFilter === "pending" ? "Needs your review" : "Review history"}</h2>
            
          </div>
          <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filter email events">
            {(["pending", "approved", "ignored"] as const).map((filter) => {
              const active = eventFilter === filter;
              const label = filter === "pending" ? `Pending · ${formatNumber(pendingTotal)}` : filter === "approved" ? "Approved" : "Ignored";
              return (
                <button
                  key={filter}
                  type="button"
                  className={active ? "secondary-button !border-ink !bg-ink !text-[#fff]" : "secondary-button !border-transparent !bg-transparent"}
                  aria-pressed={active}
                  onClick={() => onFilterChange(filter)}
                >
                  {label}
                </button>
              );
            })}
            <span className="self-center text-xs text-slate-500">{formatNumber(eventTotal)} total</span>
          </div>
        </div>

        {loading ? (
          <div className="rounded-2xl border border-slate-800/80 bg-surface p-8 text-center text-xs text-slate-400">
            <LoaderCircle size={18} className="loading-ring mx-auto mb-3" />
            Loading email events…
          </div>
        ) : events.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-700/70 bg-white/[0.015] p-8 text-center">
            <Mail size={22} className="mx-auto text-slate-600" />
            <p className="mt-3 text-xs font-semibold text-slate-300">
              {eventFilter === "pending" ? "No pending email events" : `No ${eventFilter} email events yet`}
            </p>
            <p className="mt-1 text-xs leading-5 text-slate-500">
              {eventFilter === "pending"
                ? connection?.connected
                  ? "Sync Gmail to look for recent assessment, interview, offer and application messages."
                  : "Connect Gmail first, then sync your inbox."
                : "Reviewed messages will appear here after you approve or ignore them."}
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {events.map((event) => {
              const chosenValue = selectedApplicationIds[event.id] ?? (event.matched_application_id ? String(event.matched_application_id) : "");
              const selectedApplicationId = chosenValue ? Number(chosenValue) : null;
              const selectedApplication = selectedApplicationId
                ? applications.find((application) => application.id === selectedApplicationId)
                : null;
              const autoMatched = event.matched_application_id !== null && event.matched_job !== null;
              const hasManualOverride = selectedApplicationId !== null && selectedApplicationId !== event.matched_application_id;
              const canApprove = selectedApplicationId !== null;
              return (
                <article key={event.id} className="rounded-2xl border border-slate-800/80 bg-surface p-4 sm:p-5">
                  <div className="flex flex-col justify-between gap-3 md:flex-row md:items-start">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded-full border border-blue-300/20 bg-blue-300/[0.07] px-2.5 py-1 text-xs font-semibold text-blue-200">{emailEventLabel(event.event_type)}</span>
                        <span className="rounded-full border border-slate-700 px-2 py-1 text-xs text-slate-400">{Math.round(event.classification_confidence * 100)}% sure</span>
                      </div>
                      <h3 className="mt-3 break-words text-sm font-semibold text-slate-100">{event.subject || "(No subject)"}</h3>
                      <p className="mt-1 break-words text-xs leading-5 text-slate-400">{event.sender} · {emailDateLabel(event.received_at)}</p>
                      {event.snippet && <p className="mt-3 border-l-2 border-slate-700 pl-3 text-xs leading-5 text-slate-400">{event.snippet}</p>}
                    </div>
                    <div className="flex shrink-0 flex-col items-start gap-2 md:items-end">
                      <span className="text-xs font-medium text-slate-500">Proposed status</span>
                      <span className="rounded-lg border border-amber-300/15 bg-amber-300/[0.06] px-2.5 py-1.5 text-xs font-semibold text-amber-100">{sentence(event.proposed_status)}</span>
                      {event.gmail_thread_id && (
                        <a className="inline-flex items-center gap-1 text-xs text-blue-300 hover:text-blue-200" href={`https://mail.google.com/mail/${event.account_email ? `?authuser=${encodeURIComponent(event.account_email)}` : "u/0/"}#all/${encodeURIComponent(event.gmail_thread_id)}`} target="_blank" rel="noreferrer">
                          Open in Gmail <ExternalLink size={11} />
                        </a>
                      )}
                    </div>
                  </div>

                  {eventFilter === "pending" ? (
                    <>
                      <div className="mt-4 rounded-xl border border-slate-800 bg-slate-900/60 p-3">
                        <div className="flex items-center justify-between gap-3">
                      <p className="text-xs font-semibold text-slate-300">Match this email to an application</p>
                      {autoMatched && !hasManualOverride && (
                        <span className="text-xs text-emerald-200">Suggested match · {Math.round(event.match_confidence * 100)}%</span>
                      )}
                    </div>
                    <select
                      className="field mt-2"
                      value={chosenValue}
                      onChange={(changeEvent) => onSelectApplication(event.id, changeEvent.target.value)}
                    >
                      <option value="">Choose an application…</option>
                      {applications.map((application) => (
                        <option key={application.id} value={String(application.id)}>
                          {application.job.company} — {application.job.title} ({application.status.replaceAll("_", " ")})
                        </option>
                      ))}
                    </select>
                    {selectedApplication && (
                      <p className="mt-2 text-xs leading-4 text-slate-500">
                        Selected: {selectedApplication.job.company} · {selectedApplication.job.title}. Current tracker status: {selectedApplication.status.replaceAll("_", " ")}.
                      </p>
                    )}
                    {!autoMatched && (
                      <p className="mt-2 text-xs leading-4 text-amber-200/80">JobPilot did not guess a specific application. Choose the correct one before approving.</p>
                    )}
                  </div>

                      <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
                        <p className="text-xs leading-4 text-slate-500">No status changes occur until you approve this event.</p>
                        <div className="flex gap-2">
                          <button className="secondary-button" onClick={() => onReview(event.id, "ignore")}>
                            Ignore
                          </button>
                          <button
                            className="primary-button"
                            disabled={!canApprove}
                            onClick={() => onReview(event.id, "approve", hasManualOverride ? selectedApplicationId! : undefined)}
                            title={!canApprove ? "Choose an application first" : "Approve the proposed status update"}
                          >
                            <CheckCircle2 size={13} /> Approve update
                          </button>
                        </div>
                      </div>
                    </>
                  ) : (
                    <div className="mt-4 rounded-xl border border-slate-800 bg-slate-900/60 p-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className={`rounded-full border px-2.5 py-1 text-xs font-semibold ${event.review_status === "approved" ? "border-emerald-300/20 bg-emerald-300/[0.06] text-emerald-200" : "border-slate-600/40 bg-slate-700/20 text-slate-300"}`}>
                          {event.review_status === "approved" ? "Approved by you" : "Ignored by you"}
                        </span>
                        {event.reviewed_at && <span className="text-xs text-slate-500">Reviewed {emailDateLabel(event.reviewed_at)}</span>}
                      </div>
                      {event.matched_job && (
                        <p className="mt-3 text-xs text-slate-300">
                          Linked application: <span className="font-semibold">{event.matched_job.company}</span> · {event.matched_job.title}
                        </p>
                      )}
                      {event.review_status === "approved" && (
                        <p className="mt-2 text-xs text-slate-400">
                          Tracker status: {event.before_status || "unknown"} → {event.after_status || "unchanged"}
                        </p>
                      )}
                      {event.review_note && <p className="mt-2 text-xs leading-5 text-slate-500">Review note: {event.review_note}</p>}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </section>

      <EmailAutoUpdate />

      <EmailSuggestions refreshKey={suggestionsKey} />

      <p className="text-xs leading-5 text-slate-500">
        Gmail access is read-only: nothing is sent or deleted, attachments are not downloaded, and only the subject, sender and a short snippet are stored.
      </p>
    </div>
  );
}
