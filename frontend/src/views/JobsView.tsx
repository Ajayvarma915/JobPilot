import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import {
  BriefcaseBusiness,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  ExternalLink,
  LoaderCircle,
  Plus,
  RefreshCw,
  Search,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { VerifyOpenButton } from "./VerifyOpenButton";
import { ApplyCheckPanel } from "./ApplyCheckPanel";
import { UpdateJobsButton } from "./UpdateJobsButton";
import { AddJobByLink } from "./AddJobByLink";
import { CompensationBadge, EmptyState, MatchDetails, SearchableFilter } from "../components";
import { payText } from "../lib/pay";
import { CompanyTile } from "../components/ui/company-tile";
import { Drawer } from "../components/ui/drawer";
import { ScoreRing } from "../components/ui/score-ring";
import { Segmented } from "../components/ui/segmented";
import { cn } from "../lib/cn";
import { useMediaQuery } from "../lib/use-media-query";
import { formatNumber, sourceLabel } from "../lib";
import { formatDay } from "../lib/format";
import { type CareerLevelFilter, type FilterOption, type Job, type JobFilters, type JobSort, type JobTitleSuggestion, type ReviewScope, type RoleScopeFilter } from "../types";

const PAGE_SIZE = 10;

const RATING_CHIP = { strong_match: "chip-have", good_match: "chip-have", review: "chip-check", low_match: "chip-miss" } as const;

const SCOPE_HINT: Record<ReviewScope, string> = {
  main: "Jobs in India that fit your experience, best match first.",
  remote: "Remote roles not limited to another country. Check each posting; the location filter does not apply.",
  review: "Right role and place, but something is unclear, often the years of experience. Accept the ones that look right.",
  dismissed: "Jobs you dismissed. Restore one to bring it back.",
};

// Postings often arrive as one long paragraph; give the usual section headings their own lines.
function readable(description: string): string {
  return description
    .replace(/[ \t]*((?:Minimum|Basic|Preferred|Required) qualifications?:|Responsibilities:|Requirements:|About the (?:job|role|team):)/gi, "\n\n$1\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

// A short line with no closing punctuation is a section heading in most postings.
const isHeading = (line: string) => line.length <= 60 && /^[A-Z]/.test(line) && !/[.,;!]$/.test(line) && line.split(/\s+/).length <= 8;

function Posting({ description }: { description: string }) {
  const lines = readable(description).split("\n").map((line) => line.trim()).filter(Boolean);
  return (
    <section aria-label="Posting" className="border-t border-slate-800 pt-4">
      <h3 className="section-title">Posting</h3>
      {lines.length === 0 ? (
        <p className="mt-2 text-[13px] text-slate-500">The posting has no description.</p>
      ) : (
        <div className="mt-2 max-w-[72ch] space-y-2 text-[13px] leading-6 text-slate-400">
          {lines.map((line, index) => (
            isHeading(line)
              ? <h4 key={index} className="pt-2 font-semibold text-slate-200">{line}</h4>
              : <p key={index}>{line}</p>
          ))}
        </div>
      )}
    </section>
  );
}

interface DetailProps {
  job: Job;
  tracked: boolean;
  tracking: boolean;
  onTrack: (job: Job) => void;
  onTailor: (job: Job) => void;
  onReviewDecision: (jobId: number, decision: "accept" | "dismiss" | "reset") => void;
}

// What the posting asks for, set against your profile (the facts read from your resume, as the score uses them).
export function SkillEvidence({ job }: { job: Job }) {
  const match = job.match;
  if (!match || match.required_skills.length + match.preferred_skills.length === 0) return null;
  const groups = [
    { title: "Required", skills: match.required_skills, have: match.matched_required_skills },
    { title: "Nice to have", skills: match.preferred_skills, have: match.matched_preferred_skills },
  ].filter((group) => group.skills.length > 0);

  const unconfirmed = match.unconfirmed_skills ?? [];

  return (
    <section aria-label="Skills the job asks for" className="space-y-3">
      {groups.map((group) => (
        <div key={group.title}>
          <h3 className="text-[13px] font-semibold text-slate-200">
            {group.title}: <span className="tabular-nums">{group.skills.filter((skill) => group.have.includes(skill)).length} of {group.skills.length}</span> in your profile
          </h3>
          <ul className="mt-2 flex flex-wrap gap-1.5">
            {group.skills.map((skill) => {
              const found = group.have.includes(skill);
              const check = found && unconfirmed.includes(skill);
              return (
                <li key={skill} className={cn("chip", check ? "chip-check" : found ? "chip-have" : "chip-miss")}>
                  {check ? <CircleHelp size={12} aria-label="Not confirmed" /> : found ? <Check size={12} aria-label="Found" /> : <X size={12} aria-label="Not found" />}
                  {skill}
                </li>
              );
            })}
          </ul>
        </div>
      ))}
      {unconfirmed.length > 0 && (
        <p className="text-xs text-slate-400">A skill with a question mark is in your profile, but no statement you confirmed names it. Check it on the Resume screen.</p>
      )}
    </section>
  );
}

function JobDetail({ job, tracked, tracking, onTrack, onTailor, onReviewDecision }: DetailProps) {
  const company = job.company?.name || "Unknown company";
  const source = sourceLabel(job.source);
  return (
    <article className="space-y-4">
      <header className="flex items-start gap-3">
        <CompanyTile name={job.company?.name} size={48} />
        <div className="min-w-0 flex-1">
          <h2 className="font-display text-xl font-bold leading-6 text-slate-100">{job.title}</h2>
          <p className="mt-0.5 text-[13px] text-slate-400" title={job.all_locations && job.all_locations !== job.location ? `All listed locations: ${job.all_locations}` : undefined}>
            {[company, job.location, job.experience_level, company.toLowerCase().startsWith(source.toLowerCase()) ? "" : source].filter(Boolean).join(" · ")}
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {job.match && <span className={cn("chip", RATING_CHIP[job.match.recommendation])}>{job.match.recommendation_label}</span>}
            <CompensationBadge compensation={job.compensation} expected={job.expected_pay} />
            {job.last_seen_at && <span className="text-xs text-slate-500">Listed as of {formatDay(job.last_seen_at)}</span>}
          </div>
        </div>
        <ScoreRing match={job.match} size={60} />
      </header>

      <div className="flex flex-wrap items-start gap-2 border-b border-slate-800 pb-3 lg:sticky lg:-top-5 lg:z-10 lg:-mx-5 lg:bg-surface lg:px-5 lg:pt-3">
        {job.review?.status === "pending" && (
          <>
            <button className="primary-button" onClick={() => onReviewDecision(job.id, "accept")} title="Show this job with your normal jobs">Accept</button>
            <button className="secondary-button" onClick={() => onReviewDecision(job.id, "dismiss")} title="Hide this job">Dismiss</button>
          </>
        )}
        {job.review?.status === "dismissed" && (
          <button className="secondary-button" onClick={() => onReviewDecision(job.id, "reset")} title="Put this job back in your review list">Restore</button>
        )}
        <button className={job.review?.status === "pending" ? "secondary-button" : "primary-button"} onClick={() => onTailor(job)}>Tailor resume</button>
        <a className="secondary-button" href={job.url} target="_blank" rel="noreferrer">Open posting <ExternalLink size={13} /></a>
        <button className="secondary-button" onClick={() => onTrack(job)} disabled={tracked || tracking} title={tracked ? "Already tracked" : "Add this job to your applications"}>
          {tracking ? <LoaderCircle size={13} className="loading-ring" /> : tracked ? <CheckCircle2 size={13} /> : <Plus size={13} />}
          {tracking ? "Saving…" : tracked ? "Tracked" : "Track"}
        </button>
        <VerifyOpenButton key={job.id} jobId={job.id} />
      </div>

      {job.review && job.review.status !== "accepted" && job.review.reasons.length > 0 && (
        <ul className="space-y-1 rounded-lg border border-amber-300/20 bg-amber-300/[0.05] px-3 py-2 text-[13px] text-amber-100">
          {job.review.reasons.map((reason) => <li key={reason}>{reason}</li>)}
        </ul>
      )}

      <ApplyCheckPanel key={job.id} jobId={job.id} />

      <SkillEvidence job={job} />

      <details className="group rounded-xl border border-slate-800 px-4 py-3">
        <summary className="cursor-pointer text-[13px] font-medium text-slate-300">Why this score</summary>
        <MatchDetails match={job.match} />
      </details>

      <Posting description={job.description} />
    </article>
  );
}

export function JobsView({
  jobs,
  total,
  hasMore,
  page,
  loading,
  error,
  query,
  setQuery,
  suggestions,
  suggestionsLoading,
  suggestionsOpen,
  onQueryFocus,
  onQueryBlur,
  onSelectSuggestion,
  filterDraft,
  setFilterDraft,
  companyOptions,
  companyNotes,
  locationOptions,
  sourceOptions,
  onApplyFilters,
  reviewScope,
  onReviewScope,
  onReviewDecision,
  onPrevious,
  onNext,
  onRefresh,
  onTrack,
  isTracked,
  trackingJobIds,
  onTailor,
}: {
  jobs: Job[];
  total: number;
  hasMore: boolean;
  page: number;
  loading: boolean;
  error: string | null;
  query: string;
  setQuery: (value: string) => void;
  suggestions: JobTitleSuggestion[];
  suggestionsLoading: boolean;
  suggestionsOpen: boolean;
  onQueryFocus: () => void;
  onQueryBlur: () => void;
  onSelectSuggestion: (suggestion: JobTitleSuggestion) => void;
  filterDraft: JobFilters;
  setFilterDraft: (value: JobFilters) => void;
  companyOptions: FilterOption[];
  companyNotes: Record<string, string>;
  locationOptions: FilterOption[];
  sourceOptions: string[];
  onApplyFilters: (event: FormEvent<HTMLFormElement>) => void;
  reviewScope: ReviewScope;
  onReviewScope: (scope: ReviewScope) => void;
  onReviewDecision: (jobId: number, decision: "accept" | "dismiss" | "reset") => void;
  onPrevious: () => void;
  onNext: () => void;
  onRefresh: () => void;
  onTrack: (job: Job) => void;
  isTracked: (jobId: number) => boolean;
  trackingJobIds: Set<number>;
  onTailor: (job: Job) => void;
}) {
  const wide = useMediaQuery("(min-width: 1024px)");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [moreFilters, setMoreFilters] = useState(false);
  const form = useRef<HTMLFormElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const showSuggestions = suggestionsOpen && query.trim().length >= 2;
  const selected = jobs.find((job) => job.id === selectedId) ?? jobs[0] ?? null;

  // A filter takes effect as soon as it is chosen. A half-typed company or city waits until it names one.
  const companyChosen = filterDraft.company === "" || companyOptions.some((option) => option.value === filterDraft.company);
  const locationChosen = filterDraft.location === "" || filterDraft.location === "India" || locationOptions.some((option) => option.value === filterDraft.location);
  const choice = companyChosen && locationChosen
    ? [filterDraft.company, filterDraft.location, filterDraft.source, filterDraft.career_level, filterDraft.role_scope, filterDraft.new_only, filterDraft.sort].join("|")
    : null;
  const lastChoice = useRef(choice);
  useEffect(() => {
    if (choice === null || choice === lastChoice.current) return;
    lastChoice.current = choice;
    form.current?.requestSubmit();
  }, [choice]);

  const extraFilters = [filterDraft.source !== "", filterDraft.career_level !== "early", filterDraft.role_scope !== "software_engineering", filterDraft.new_only].filter(Boolean).length;

  const select = (job: Job) => {
    setSelectedId(job.id);
    setSheetOpen(true);
  };

  const onListKey = (event: KeyboardEvent<HTMLUListElement>) => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    const at = jobs.findIndex((job) => job.id === selected?.id);
    const next = Math.min(jobs.length - 1, Math.max(0, at + (event.key === "ArrowDown" ? 1 : -1)));
    setSelectedId(jobs[next].id);
    list.current?.querySelectorAll("button")[next]?.focus();
  };

  const detail = selected && (
    <JobDetail
      job={selected}
      tracked={isTracked(selected.id)}
      tracking={trackingJobIds.has(selected.id)}
      onTrack={onTrack}
      onTailor={onTailor}
      onReviewDecision={onReviewDecision}
    />
  );

  return (
    // On a wide screen this is a workspace the height of the window: the list and the job scroll on their own.
    <div className="flex flex-col gap-3 lg:h-[calc(100dvh-4rem)] lg:min-h-[600px]">
      <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
        <h1 className="font-display text-[26px] font-bold leading-9 text-slate-100">Jobs</h1>
        <Segmented<ReviewScope>
          label="Job lists"
          value={reviewScope}
          onChange={onReviewScope}
          options={[
            { value: "main", label: "Matching" },
            { value: "remote", label: "Remote" },
            { value: "review", label: "To review" },
            { value: "dismissed", label: "Dismissed" },
          ]}
        />
        <div className="flex flex-wrap items-start gap-2 sm:ml-auto">
          <AddJobByLink onAdded={onRefresh} />
          <UpdateJobsButton onFinished={onRefresh} />
          <button className="icon-button" onClick={onRefresh} disabled={loading} aria-label="Reload the list" title="Reload the list">
            <RefreshCw size={14} className={loading ? "loading-ring" : ""} />
          </button>
        </div>
      </div>
      <p className="-mt-1 text-[13px] text-slate-500">{filterDraft.sort === "pay" ? SCOPE_HINT[reviewScope].replace("best match first", "highest pay first") : SCOPE_HINT[reviewScope]}</p>

      <form ref={form} onSubmit={onApplyFilters} className="space-y-2">
        <div className="flex flex-wrap gap-2">
          <div className="relative z-30 min-w-[220px] flex-1">
            <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              className="field !pl-9"
              placeholder="Search title, skill or keyword, then press Enter"
              value={query}
              autoComplete="off"
              aria-label="Search jobs"
              role="combobox"
              aria-autocomplete="list"
              aria-controls="job-suggestions"
              aria-expanded={showSuggestions}
              onFocus={onQueryFocus}
              onBlur={onQueryBlur}
              onChange={(event) => setQuery(event.target.value)}
            />
            {showSuggestions && (
              <div id="job-suggestions" className="absolute left-0 right-0 top-[calc(100%+4px)] max-h-72 overflow-y-auto rounded-lg border border-white/10 bg-surface p-1 shadow-2xl">
                {suggestionsLoading && <p className="px-2.5 py-2 text-xs text-slate-500">Looking for titles…</p>}
                {!suggestionsLoading && suggestions.length === 0 && <p className="px-2.5 py-2 text-xs text-slate-500">No matching titles. Press Enter to search descriptions too.</p>}
                {suggestions.map((suggestion) => (
                  <button
                    type="button"
                    key={suggestion.title}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => onSelectSuggestion(suggestion)}
                    className="flex w-full items-center justify-between gap-3 rounded-md px-2.5 py-1.5 text-left hover:bg-white/[0.06]"
                  >
                    <span className="min-w-0">
                      <span className="block truncate text-[13px] text-slate-100">{suggestion.title}</span>
                      <span className="block truncate text-xs text-slate-500">{suggestion.companies.join(", ")}</span>
                    </span>
                    <span className="shrink-0 text-xs tabular-nums text-slate-500">{suggestion.count}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          <div className="w-full sm:w-52">
            <SearchableFilter label="Company" value={filterDraft.company} placeholder="All companies" allOptionLabel="All companies" options={companyOptions} onChange={(value) => setFilterDraft({ ...filterDraft, company: value })} />
          </div>
          <div className="w-full sm:w-44">
            <SearchableFilter label="Location" value={filterDraft.location} placeholder="All locations" allOptionLabel="All locations" options={locationOptions} onChange={(value) => setFilterDraft({ ...filterDraft, location: value })} />
          </div>
          <select className="field !w-auto" value={filterDraft.sort} aria-label="Sort jobs" onChange={(event) => setFilterDraft({ ...filterDraft, sort: event.target.value as JobSort })}>
            <option value="match">Best match first</option>
            <option value="pay">Highest pay first</option>
          </select>
          <button type="button" className="secondary-button" aria-expanded={moreFilters} onClick={() => setMoreFilters((value) => !value)}>
            <SlidersHorizontal size={13} /> Filters{extraFilters > 0 && <span className="tabular-nums text-slate-500">{extraFilters}</span>}
          </button>
        </div>
        {moreFilters && (
          <div className="flex flex-wrap items-center gap-2">
            <select className="field !w-auto" value={filterDraft.source} aria-label="Job source" onChange={(event) => setFilterDraft({ ...filterDraft, source: event.target.value })}>
              <option value="">All sources</option>
              {sourceOptions.map((source) => <option key={source} value={source}>{sourceLabel(source)}</option>)}
            </select>
            <select className="field !w-auto" value={filterDraft.career_level} aria-label="Experience level filter" onChange={(event) => setFilterDraft({ ...filterDraft, career_level: event.target.value as CareerLevelFilter })}>
              <option value="early">Up to 2 years required</option>
              <option value="all">All experience levels</option>
            </select>
            <select className="field !w-auto" value={filterDraft.role_scope} aria-label="Role family filter" onChange={(event) => setFilterDraft({ ...filterDraft, role_scope: event.target.value as RoleScopeFilter })}>
              <option value="software_engineering">Software engineering roles</option>
              <option value="all">All job functions</option>
            </select>
            <label className="flex items-center gap-2 px-1 text-[13px] text-slate-300">
              <input type="checkbox" checked={filterDraft.new_only} onChange={(event) => setFilterDraft({ ...filterDraft, new_only: event.target.checked })} />
              New in the last 3 days
            </label>
          </div>
        )}
        <button type="submit" className="sr-only" tabIndex={-1}>Search</button>
      </form>

      {error && <p className="rounded-lg border border-rose-400/20 bg-rose-400/[0.06] p-3 text-[13px] text-rose-200">{error}</p>}

      {loading && jobs.length === 0 ? (
        <div className="panel flex min-h-72 items-center justify-center gap-3 rounded-2xl text-sm text-slate-400">
          <LoaderCircle className="loading-ring" size={16} /> Loading jobs…
        </div>
      ) : jobs.length === 0 ? (
        <div className="panel rounded-2xl">
          <EmptyState
            icon={BriefcaseBusiness}
            title="No jobs here"
            message={
              (filterDraft.company && companyNotes[filterDraft.company] ? `${filterDraft.company}: ${companyNotes[filterDraft.company]}. ` : "") +
              (reviewScope === "review"
                ? "Nothing is waiting for your decision with these filters. The experience filter applies here too."
                : reviewScope === "dismissed"
                  ? "You have not dismissed any jobs."
                  : filterDraft.career_level === "early"
                    ? "Nothing matched these filters and the early-career rules. Try all experience levels."
                    : "Try another keyword, company, location or source.")
            }
          />
          {reviewScope === "main" && /to review/.test(companyNotes[filterDraft.company] ?? "") && (
            <div className="pb-6 text-center">
              <button className="primary-button" onClick={() => onReviewScope("review")}>Show the jobs to review</button>
            </div>
          )}
        </div>
      ) : (
        <div className={cn("grid items-start gap-3 lg:min-h-0 lg:flex-1 lg:grid-cols-[minmax(300px,360px)_minmax(0,1fr)] lg:grid-rows-[minmax(0,1fr)] lg:items-stretch", loading && "opacity-60")}>
          <div className="panel overflow-hidden rounded-2xl lg:flex lg:min-h-0 lg:flex-col">
            <ul ref={list} onKeyDown={onListKey} className="divide-y divide-slate-800 lg:min-h-0 lg:flex-1 lg:overflow-y-auto">
              {jobs.map((job) => {
                const active = wide && job.id === selected?.id;
                return (
                  <li key={job.id}>
                    <button type="button" onClick={() => select(job)} aria-current={active ? "true" : undefined} className={cn("relative flex w-full items-center gap-3 px-3 py-2.5 text-left transition-colors", active ? "bg-mint-soft" : "hover:bg-slate-900")}>
                      {active && <span className="absolute inset-y-0 left-0 w-1 bg-ink" aria-hidden="true" />}
                      <CompanyTile name={job.company?.name} size={36} />
                      <span className="min-w-0 flex-1">
                        <span className="line-clamp-2 text-[13px] font-semibold leading-5 text-slate-100">{job.title}</span>
                        <span className="block truncate text-xs text-slate-500">{[job.company?.name || "Unknown company", job.location].filter(Boolean).join(" · ")}</span>
                        <span className="block truncate text-xs tabular-nums text-slate-400">{payText(job.compensation, job.expected_pay)}</span>
                        {(job.is_new || isTracked(job.id) || job.review?.status === "pending") && (
                          <span className="mt-1 flex gap-1.5">
                            {job.is_new && <span className="chip !border-ink !bg-mint !px-2 !py-0 text-ink">New</span>}
                            {isTracked(job.id) && <span className="chip !border-slate-700 !px-2 !py-0 text-slate-400">Tracked</span>}
                            {job.review?.status === "pending" && <span className="chip chip-miss !px-2 !py-0">To review</span>}
                          </span>
                        )}
                      </span>
                      <ScoreRing match={job.match} size={40} />
                    </button>
                  </li>
                );
              })}
            </ul>
            <div className="flex shrink-0 items-center justify-between gap-2 border-t border-slate-800 px-3 py-1.5">
              <span className="text-xs tabular-nums text-slate-500">
                {page * PAGE_SIZE + 1}–{page * PAGE_SIZE + jobs.length} of {formatNumber(total)}
              </span>
              <span className="flex gap-1">
                <button className="icon-button" onClick={onPrevious} disabled={page === 0 || loading} aria-label="Previous page"><ChevronLeft size={15} /></button>
                <button className="icon-button" onClick={onNext} disabled={!hasMore || loading} aria-label="Next page"><ChevronRight size={15} /></button>
              </span>
            </div>
          </div>

          {wide ? (
            <div className="panel min-h-0 overflow-y-auto rounded-2xl p-5">{detail}</div>
          ) : (
            <Drawer open={sheetOpen && selected !== null} onClose={() => setSheetOpen(false)} title="Job details">{detail}</Drawer>
          )}
        </div>
      )}
    </div>
  );
}
