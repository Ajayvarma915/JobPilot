import { Suspense, lazy, useCallback, useEffect, useState, type FormEvent } from "react";
import { motion } from "motion/react";
import { Activity, FileCheck2, Menu, RefreshCw, X } from "lucide-react";
import { Brand } from "./components";
import { ErrorBoundary } from "./components/error-boundary";
import { SidebarContent } from "./components/app-sidebar";
import { CommandPalette, type Command } from "./components/command-palette";
import { API_BASE } from "./config";
import { apiRequest, errorText, formatNumber, makeResumeRequest } from "./lib";
import { NAV_ITEMS } from "./nav";
import { type ApiStatus, type ApplicationListResponse, type ApplicationStats, type ApplicationStatus, type ApplicationUpdatePayload, type CompanyCoverage, type DashboardStats, type EvidenceSelection, type EvidenceSummary, type FilterOption, type GeneratedResume, type Job, type JobFilters, type JobListResponse, type JobSuggestionResponse, type JobTitleSuggestion, type LocationDirectoryResponse, type LocationOption, type ReviewScope, type Screen, type TrackedApplication } from "./types";
import { type ApplicationEmailEvent, type EmailConnectionStatus, type EmailEventListResponse, type EmailReviewFilter, type EmailSyncResult } from "./views/EmailIntelligenceView";
import { OverviewView } from "./views/OverviewView";

// Each screen is fetched the first time it is opened, so the first page load stays small and quick.
const ApplicationsView = lazy(() => import("./views/ApplicationsView").then((module) => ({ default: module.ApplicationsView })));
const CoverageView = lazy(() => import("./views/CoverageView").then((module) => ({ default: module.CoverageView })));
const RecommendedView = lazy(() => import("./views/RecommendedView").then((module) => ({ default: module.RecommendedView })));
const DocumentsView = lazy(() => import("./views/DocumentsView").then((module) => ({ default: module.DocumentsView })));
const InsightsView = lazy(() => import("./views/InsightsView").then((module) => ({ default: module.InsightsView })));
const NetworkView = lazy(() => import("./views/NetworkView").then((module) => ({ default: module.NetworkView })));
const JobsView = lazy(() => import("./views/JobsView").then((module) => ({ default: module.JobsView })));
const ResumeView = lazy(() => import("./views/ResumeView").then((module) => ({ default: module.ResumeView })));
const EmailIntelligenceView = lazy(() => import("./views/EmailIntelligenceView").then((module) => ({ default: module.EmailIntelligenceView })));

const SCREEN_IDS = NAV_ITEMS.map((item) => item.id as string);

// The screen lives in the address (#/jobs, #/applications ...) so the Back button, a refresh and a
// bookmark all return to the same screen.
function screenFromAddress(): Screen {
  const id = window.location.hash.replace(/^#\/?/, "");
  return SCREEN_IDS.includes(id) ? (id as Screen) : "overview";
}

function App() {
  const [screen, setScreenState] = useState<Screen>(screenFromAddress);
  const setScreen = useCallback((next: Screen) => {
    if (window.location.hash !== `#/${next}`) window.location.hash = `#/${next}`;
    setScreenState(next);
  }, []);

  useEffect(() => {
    const onAddressChange = () => setScreenState(screenFromAddress());
    window.addEventListener("hashchange", onAddressChange);
    return () => window.removeEventListener("hashchange", onAddressChange);
  }, []);

  const [apiStatus, setApiStatus] = useState<ApiStatus>("checking");
  const [demoMode, setDemoMode] = useState(false);
  const [apiError, setApiError] = useState<string | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);

  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [previewJobs, setPreviewJobs] = useState<Job[]>([]);
  const [evidence, setEvidence] = useState<EvidenceSummary | null>(null);

  const [applications, setApplications] = useState<TrackedApplication[]>([]);
  const [applicationsTotal, setApplicationsTotal] = useState(0);
  const [applicationStats, setApplicationStats] = useState<ApplicationStats | null>(null);
  const [applicationsLoading, setApplicationsLoading] = useState(false);
  const [applicationsError, setApplicationsError] = useState<string | null>(null);
  const [applicationSearch, setApplicationSearch] = useState("");
  const [applicationStatusFilter, setApplicationStatusFilter] = useState<ApplicationStatus | "all">("all");
  const [trackingJobIds, setTrackingJobIds] = useState<Set<number>>(new Set());

  const [emailConnection, setEmailConnection] = useState<EmailConnectionStatus | null>(null);
  const [emailEvents, setEmailEvents] = useState<ApplicationEmailEvent[]>([]);
  const [emailEventFilter, setEmailEventFilter] = useState<EmailReviewFilter>("pending");
  const [emailPendingTotal, setEmailPendingTotal] = useState(0);
  const [emailEventTotal, setEmailEventTotal] = useState(0);
  const [emailLoading, setEmailLoading] = useState(false);
  const [emailSyncing, setEmailSyncing] = useState(false);
  const [emailSyncCount, setEmailSyncCount] = useState(0);
  const [emailError, setEmailError] = useState<string | null>(null);
  const [emailNotice, setEmailNotice] = useState<string | null>(null);
  const [emailSelectedApplicationIds, setEmailSelectedApplicationIds] = useState<Record<number, string>>({});

  const [companyCoverage, setCompanyCoverage] = useState<CompanyCoverage[]>([]);
  const [locationOptions, setLocationOptions] = useState<LocationOption[]>([]);

  const [jobs, setJobs] = useState<Job[]>([]);
  const [jobsTotal, setJobsTotal] = useState(0);
  const [jobsHasMore, setJobsHasMore] = useState(false);
  const [jobsLoading, setJobsLoading] = useState(false);
  const [jobsError, setJobsError] = useState<string | null>(null);
  const [jobsPage, setJobsPage] = useState(0);

  const [queryInput, setQueryInput] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [jobSuggestions, setJobSuggestions] = useState<JobTitleSuggestion[]>([]);
  const [suggestionsLoading, setSuggestionsLoading] = useState(false);
  const [suggestionsOpen, setSuggestionsOpen] = useState(false);

  const [filterDraft, setFilterDraft] = useState<JobFilters>({
    company: "",
    location: "India",
    source: "",
    career_level: "early",
    role_scope: "software_engineering",
    compensation_filter: "all",
    review_scope: "main",
    new_only: false,
    sort: "match",
  });

  const [appliedFilters, setAppliedFilters] = useState<JobFilters>({
    company: "",
    location: "India",
    source: "",
    career_level: "early",
    role_scope: "software_engineering",
    compensation_filter: "all",
    review_scope: "main",
    new_only: false,
    sort: "match",
  });

  const [jobTitle, setJobTitle] = useState("");
  const [jobDescription, setJobDescription] = useState("");
  const [requiredSkills, setRequiredSkills] = useState("");
  const [preferredSkills, setPreferredSkills] = useState("");
  const [resumeJobId, setResumeJobId] = useState<number | null>(null);
  const [confirmedSkills, setConfirmedSkills] = useState<string[]>([]);
  const [reviewIncluded, setReviewIncluded] = useState<string[]>([]);

  const [selection, setSelection] = useState<EvidenceSelection | null>(null);
  const [selectionLoading, setSelectionLoading] = useState(false);
  const [selectionError, setSelectionError] = useState<string | null>(null);

  const [generated, setGenerated] = useState<GeneratedResume | null>(null);
  const [generationLoading, setGenerationLoading] = useState(false);
  const [generationError, setGenerationError] = useState<string | null>(null);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const refreshOverview = useCallback(async () => {
    setRefreshing(true);
    setApiError(null);

    try {
      const [
        health,
        dashboard,
        jobsResponse,
        evidenceSummary,
        coverageResponse,
        locationsResponse,
      ] = await Promise.all([
        apiRequest<{ status: string; demo?: boolean }>("/api/health"),
        apiRequest<DashboardStats>("/api/dashboard/stats"),
        apiRequest<JobListResponse>("/api/jobs?limit=5&offset=0&location=India&role_scope=software_engineering"),
        apiRequest<EvidenceSummary>("/api/evidence/summary"),
        apiRequest<{ items: CompanyCoverage[] }>("/api/companies/coverage"),
        apiRequest<LocationDirectoryResponse>("/api/locations?limit=1000"),
      ]);

      if (health.status !== "ok") {
        throw new Error("The API returned an unexpected health status.");
      }

      setStats(dashboard);
      setPreviewJobs(jobsResponse.items);
      setEvidence(evidenceSummary);
      setCompanyCoverage(coverageResponse.items);
      setLocationOptions(locationsResponse.items);
      setDemoMode(Boolean(health.demo));
      setApiStatus("connected");
    } catch (error) {
      setApiStatus("offline");
      setApiError(errorText(error));
    } finally {
      setOverviewLoading(false);
      setRefreshing(false);
    }
  }, []);

  const loadJobs = useCallback(async () => {
    setJobsLoading(true);
    setJobsError(null);

    try {
      const params = new URLSearchParams({
        limit: "10",
        offset: String(jobsPage * 10),
        active_only: "true",
        career_level: appliedFilters.career_level,
        role_scope: appliedFilters.role_scope,
        compensation_filter: appliedFilters.compensation_filter,
        review_scope: appliedFilters.review_scope,
        new_only: String(appliedFilters.new_only),
        sort: appliedFilters.sort,
      });

      if (appliedQuery) params.set("q", appliedQuery);
      if (appliedFilters.company) {
        params.set("company", appliedFilters.company);
      }
      if (appliedFilters.location) {
        params.set("location", appliedFilters.location);
      }
      if (appliedFilters.source) {
        params.set("source", appliedFilters.source);
      }

      const result = await apiRequest<JobListResponse>(
        `/api/jobs?${params.toString()}`,
      );

      setJobs(result.items);
      setJobsTotal(result.pagination.total);
      setJobsHasMore(result.pagination.has_more);
    } catch (error) {
      setJobsError(errorText(error));
    } finally {
      setJobsLoading(false);
    }
  }, [appliedFilters, appliedQuery, jobsPage]);

  const loadApplications = useCallback(async () => {
    setApplicationsLoading(true);
    setApplicationsError(null);

    try {
      const [list, summary] = await Promise.all([
        apiRequest<ApplicationListResponse>("/api/applications?limit=100&offset=0"),
        apiRequest<ApplicationStats>("/api/applications/stats"),
      ]);
      setApplications(list.items);
      setApplicationsTotal(list.total);
      setApplicationStats(summary);
    } catch (error) {
      setApplicationsError(errorText(error));
    } finally {
      setApplicationsLoading(false);
    }
  }, []);


  const loadEmailIntelligence = useCallback(async (filter: EmailReviewFilter = emailEventFilter) => {
    setEmailLoading(true);
    setEmailError(null);
    try {
      const eventParams = new URLSearchParams({ review_status: filter, limit: "100", offset: "0" });
      const [connection, eventList, pendingList] = await Promise.all([
        apiRequest<EmailConnectionStatus>("/api/email/status"),
        apiRequest<EmailEventListResponse>(`/api/email/events?${eventParams.toString()}`),
        filter === "pending"
          ? Promise.resolve<EmailEventListResponse | null>(null)
          : apiRequest<EmailEventListResponse>("/api/email/events?review_status=pending&limit=1&offset=0"),
      ]);
      setEmailConnection(connection);
      setEmailEvents(eventList.items);
      setEmailEventTotal(eventList.total);
      setEmailPendingTotal(filter === "pending" ? eventList.total : pendingList?.total ?? 0);
    } catch (error) {
      setEmailError(errorText(error));
    } finally {
      setEmailLoading(false);
    }
  }, [emailEventFilter]);

  const handleEmailConnect = useCallback((accountId?: number) => {
    const query = accountId ? `?account_id=${accountId}` : "";
    window.open(`${API_BASE}/api/email/oauth/start${query}`, "_blank", "noopener,noreferrer");
  }, []);

  const handleEmailSync = useCallback(async () => {
    setEmailSyncing(true);
    setEmailError(null);
    setEmailNotice(null);
    try {
      // One click reads up to five batches (500 messages), newest first, so a single press is enough.
      let scanned = 0;
      let imported = 0;
      let duplicates = 0;
      let review = 0;
      let autoApplied = 0;
      let autoTracked = 0;
      let morePending = false;
      let unread: string[] = [];
      for (let round = 0; round < 5; round += 1) {
        const result = await apiRequest<EmailSyncResult>("/api/email/sync", {
          method: "POST",
          body: JSON.stringify({ days_back: 180, max_messages: 100 }),
        });
        scanned += result.scanned;
        imported += result.imported;
        duplicates += result.duplicates;
        review += result.review_required;
        autoApplied += result.auto_applied ?? 0;
        autoTracked += result.auto_tracked ?? 0;
        morePending = result.more_pages_pending;
        unread = (result.account_errors ?? []).map((failure) => failure.email_address ?? "Gmail");
        if (!morePending) break;
      }
      setEmailNotice(
        `Sync complete: scanned ${scanned}, found ${imported} application email(s). ${autoApplied} updated your applications automatically (see Approved), ${review} wait for your review, ${duplicates} were already seen. ${autoTracked} application(s) made outside JobPilot were added to your tracker.${morePending ? " Older messages remain; press Sync Gmail again to continue." : " Your whole mailbox window has been read."} Applications found for jobs you do not track are listed under "Applications found in your email".${unread.length ? ` Could not read ${unread.join(", ")}: see its warning above.` : ""}`,
      );
      setEmailSyncCount((count) => count + 1);
      setEmailEventFilter("pending");
      await Promise.all([loadEmailIntelligence("pending"), loadApplications()]);
    } catch (error) {
      setEmailError(errorText(error));
    } finally {
      setEmailSyncing(false);
    }
  }, [loadApplications, loadEmailIntelligence]);

  const handleEmailDisconnect = useCallback(async (accountId?: number) => {
    const address = emailConnection?.accounts?.find((account) => account.id === accountId)?.email_address ?? "Gmail";
    const confirmed = window.confirm(
      `Disconnect ${address} from JobPilot? Previously imported event history will remain in your local database.`,
    );
    if (!confirmed) return;
    setEmailError(null);
    setEmailNotice(null);
    try {
      await apiRequest<{ connected: boolean; message: string }>(`/api/email/disconnect${accountId ? `?account_id=${accountId}` : ""}`, {
        method: "POST",
      });
      setEmailNotice(`${address} was disconnected. Previously imported event history was retained.`);
      await loadEmailIntelligence();
    } catch (error) {
      setEmailError(errorText(error));
    }
  }, [emailConnection, loadEmailIntelligence]);

  const handleEmailEventReview = useCallback(async (
    eventId: number,
    decision: "approve" | "ignore",
    applicationId?: number,
  ) => {
    setEmailError(null);
    setEmailNotice(null);
    const payload: { decision: "approve" | "ignore"; application_id?: number; note?: string } = { decision };
    if (applicationId !== undefined) payload.application_id = applicationId;
    try {
      const result = await apiRequest<{
        review_status: string;
        before_status?: string;
        after_status?: string;
        application_status_changed?: boolean;
      }>(`/api/email/events/${eventId}/review`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (decision === "ignore") {
        setEmailNotice("Email event ignored. The application status was not changed.");
      } else if (result.application_status_changed) {
        setEmailNotice(`Email event approved. Application status changed from ${result.before_status} to ${result.after_status}.`);
      } else {
        setEmailNotice(`Email event approved. The application remains ${result.after_status || "at its existing status"}; no backward status change was made.`);
      }
      await Promise.all([loadEmailIntelligence(), loadApplications()]);
    } catch (error) {
      setEmailError(errorText(error));
    }
  }, [loadApplications, loadEmailIntelligence]);

  const handleEmailApplicationSelect = useCallback((eventId: number, applicationId: string) => {
    setEmailSelectedApplicationIds((current) => ({ ...current, [eventId]: applicationId }));
  }, []);

  // While the app is open, read new mail on its own (at most every 30 minutes) so a confirmation or reply
  // updates your applications without you pressing Sync. It reads one batch of the newest mail, read-only.
  useEffect(() => {
    if (apiStatus !== "connected") return;
    let cancelled = false;
    const syncIfDue = async () => {
      try {
        const status = await apiRequest<EmailConnectionStatus>("/api/email/status");
        if (!cancelled) setEmailConnection(status);
        const last = status.last_sync_at ? new Date(status.last_sync_at).getTime() : 0;
        if (!status.connected || Date.now() - last < 30 * 60 * 1000) return;
        const result = await apiRequest<EmailSyncResult>("/api/email/sync", {
          method: "POST",
          body: JSON.stringify({ days_back: 180, max_messages: 100 }),
        });
        if (!cancelled && (result.auto_applied ?? 0) + (result.auto_tracked ?? 0) > 0) {
          await loadApplications();
          setEmailSyncCount((count) => count + 1);
        }
      } catch {
        // A failed background check shows no error here. If Google rejected the sign-in, the refreshed
        // status turns on the reconnect notice.
        try {
          const latest = await apiRequest<EmailConnectionStatus>("/api/email/status");
          if (!cancelled) setEmailConnection(latest);
        } catch {
          // the API itself is unreachable, which has its own notice
        }
      }
    };
    void syncIfDue();
    const timer = window.setInterval(() => void syncIfDue(), 10 * 60 * 1000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [apiStatus, loadApplications]);

  useEffect(() => {
    const timerId = window.setTimeout(() => {
      void refreshOverview();
    }, 0);

    return () => window.clearTimeout(timerId);
  }, [refreshOverview]);

  useEffect(() => {
    if (screen !== "jobs") {
      return;
    }

    const timerId = window.setTimeout(() => {
      void loadJobs();
    }, 0);

    return () => window.clearTimeout(timerId);
  }, [screen, loadJobs]);

  useEffect(() => {
    // Every screen needs them: the menu count, the command menu and the screens that show applications.
    const timerId = window.setTimeout(() => {
      void loadApplications();
    }, 0);

    return () => window.clearTimeout(timerId);
  }, [screen, loadApplications]);


  useEffect(() => {
    if (screen !== "email") return;
    const timerId = window.setTimeout(() => {
      void loadEmailIntelligence();
    }, 0);
    return () => window.clearTimeout(timerId);
  }, [screen, loadEmailIntelligence]);

  useEffect(() => {
    const query = queryInput.trim();
    let cancelled = false;

    const timerId = window.setTimeout(() => {
      if (query.length < 2) {
        setJobSuggestions([]);
        setSuggestionsLoading(false);
        return;
      }

      setSuggestionsLoading(true);

      const params = new URLSearchParams({
        q: query,
        limit: "8",
        career_level: filterDraft.career_level,
        role_scope: filterDraft.role_scope,
      });

      if (filterDraft.company.trim()) {
        params.set("company", filterDraft.company.trim());
      }
      if (filterDraft.location.trim()) {
        params.set("location", filterDraft.location.trim());
      }
      if (filterDraft.source.trim()) {
        params.set("source", filterDraft.source.trim());
      }

      void apiRequest<JobSuggestionResponse>(
        `/api/job-suggestions?${params.toString()}`,
      )
        .then((response) => {
          if (!cancelled) {
            setJobSuggestions(response.items);
          }
        })
        .catch(() => {
          if (!cancelled) {
            setJobSuggestions([]);
          }
        })
        .finally(() => {
          if (!cancelled) {
            setSuggestionsLoading(false);
          }
        });
    }, 250);

    return () => {
      cancelled = true;
      window.clearTimeout(timerId);
    };
  }, [queryInput, filterDraft]);

  const openJobs = () => {
    setScreen("jobs");
    setMobileNavOpen(false);
  };

  const openResumeStudio = () => {
    setScreen("resume");
    setMobileNavOpen(false);
  };

  // Asks the API which of the job's skills are backed by your verified evidence.
  const runEvidenceSelection = async (title: string, description: string, required: string, preferred: string) => {
    setSelectionLoading(true);
    setSelectionError(null);
    setGenerationError(null);
    setGenerated(null);
    setConfirmedSkills([]);
    setReviewIncluded([]);

    try {
      const result = await apiRequest<EvidenceSelection>("/api/evidence/select", {
        method: "POST",
        body: JSON.stringify(makeResumeRequest(title, description, required, preferred)),
      });
      setSelection(result);
    } catch (error) {
      setSelection(null);
      setSelectionError(errorText(error));
    } finally {
      setSelectionLoading(false);
    }
  };

  const openResumeForJob = (job: Job) => {
    // Read the job's own required and preferred skills instead of asking you to type them.
    // A posting that only mentions its languages in passing has no formal "required" list, yet the match still knows
    // which of them you have. Use every skill the job mentions, so the resume is still tailored to it.
    const unique = (lists: Array<string[] | undefined>) => [...new Set(lists.flatMap((list) => list ?? []))];
    const required = unique([job.match?.required_skills, job.match?.matched_required_skills, job.match?.missing_required_skills]).join(", ");
    const preferred = unique([job.match?.preferred_skills, job.match?.matched_preferred_skills]).join(", ");
    const description = job.description || "";
    setJobTitle(job.title);
    setJobDescription(description);
    setRequiredSkills(required);
    setPreferredSkills(preferred);
    setResumeJobId(job.id);
    setSelection(null);
    setSelectionError(null);
    setGenerated(null);
    setGenerationError(null);
    setConfirmedSkills([]);
    setReviewIncluded([]);
    setScreen("resume");
    setMobileNavOpen(false);
    if (description.trim().length >= 20) {
      void runEvidenceSelection(job.title, description, required, preferred);
    }
  };

  const toggleConfirmedSkill = (skill: string) =>
    setConfirmedSkills((current) => (current.includes(skill) ? current.filter((item) => item !== skill) : [...current, skill]));

  const toggleReviewEvidence = (evidenceId: string) =>
    setReviewIncluded((current) => (current.includes(evidenceId) ? current.filter((item) => item !== evidenceId) : [...current, evidenceId]));

  const handleTailorTrackedJob = async (jobId: number) => {
    try {
      const job = await apiRequest<Job>(`/api/jobs/${jobId}`);
      openResumeForJob(job);
    } catch (error) {
      setApplicationsError(errorText(error));
    }
  };

  const applyJobFilters = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setJobsPage(0);
    setAppliedQuery(queryInput.trim());
    setAppliedFilters({
      company: filterDraft.company.trim(),
      location: filterDraft.location.trim(),
      source: filterDraft.source.trim(),
      career_level: filterDraft.career_level,
      role_scope: filterDraft.role_scope,
      compensation_filter: filterDraft.compensation_filter,
      review_scope: filterDraft.review_scope,
      new_only: filterDraft.new_only,
      sort: filterDraft.sort,
    });
    setSuggestionsOpen(false);
  };

  const switchReviewScope = (scope: ReviewScope) => {
    setJobsPage(0);
    setFilterDraft((current) => ({ ...current, review_scope: scope }));
    setAppliedFilters((current) => ({ ...current, review_scope: scope }));
  };

  const decideReview = async (jobId: number, decision: "accept" | "dismiss" | "reset") => {
    setJobsError(null);
    try {
      await apiRequest(`/api/jobs/${jobId}/review-decision`, { method: "POST", body: JSON.stringify({ decision }) });
      await loadJobs();
    } catch (error) {
      setJobsError(errorText(error));
    }
  };

  const selectSuggestedTitle = (suggestion: JobTitleSuggestion) => {
    const nextFilters: JobFilters = {
      company: filterDraft.company.trim(),
      location: filterDraft.location.trim(),
      source: filterDraft.source.trim(),
      career_level: filterDraft.career_level,
      role_scope: filterDraft.role_scope,
      compensation_filter: filterDraft.compensation_filter,
      review_scope: filterDraft.review_scope,
      new_only: filterDraft.new_only,
      sort: filterDraft.sort,
    };

    // When the query matched a company name rather than the title, and the
    // suggestion belongs to one company, keep that intended company selected.
    // Do not auto-select a company for an ordinary title match.
    if (
      !nextFilters.company &&
      suggestion.companies.length === 1 &&
      suggestion.matched_by.includes("company") &&
      !suggestion.matched_by.includes("title")
    ) {
      nextFilters.company = suggestion.companies[0];
    }

    setFilterDraft(nextFilters);
    setAppliedFilters(nextFilters);
    setQueryInput(suggestion.title);
    setAppliedQuery(suggestion.title);
    setJobsPage(0);
    setSuggestionsOpen(false);
  };

  const handlePreviousPage = () => {
    setJobsPage((value) => Math.max(0, value - 1));
  };

  const handleNextPage = () => {
    if (jobsHasMore) {
      setJobsPage((value) => value + 1);
    }
  };

  const handleTrackApplication = async (job: Job) => {
    setTrackingJobIds((current) => new Set(current).add(job.id));
    setJobsError(null);

    try {
      const created = await apiRequest<TrackedApplication>("/api/applications", {
        method: "POST",
        body: JSON.stringify({ job_id: job.id, status: "saved" }),
      });

      setApplications((current) => [
        created,
        ...current.filter((item) => item.id !== created.id && item.job_id !== job.id),
      ].slice(0, 100));
      setApplicationsTotal((current) => current + 1);
      setApplicationStats((current) => current ? {
        ...current,
        total: current.total + 1,
        needs_action: current.needs_action + 1,
        by_status: {
          ...current.by_status,
          saved: (current.by_status.saved ?? 0) + 1,
        },
      } : current);
    } catch (error) {
      const message = errorText(error);
      if (message.toLowerCase().includes("already tracked")) {
        await loadApplications();
      } else {
        setJobsError(message);
      }
    } finally {
      setTrackingJobIds((current) => {
        const next = new Set(current);
        next.delete(job.id);
        return next;
      });
    }
  };

  const handleUpdateApplication = async (
    applicationId: number,
    update: ApplicationUpdatePayload,
  ): Promise<TrackedApplication> => {
    const updated = await apiRequest<TrackedApplication>(
      `/api/applications/${applicationId}`,
      {
        method: "PATCH",
        body: JSON.stringify(update),
      },
    );

    setApplications((current) => current.map((item) =>
      item.id === applicationId ? updated : item,
    ));

    setApplicationStats((current) => {
      if (!current) return current;
      const oldApplication = applications.find((item) => item.id === applicationId);
      if (!oldApplication || oldApplication.status === updated.status) return current;
      const counts = { ...current.by_status };
      counts[oldApplication.status] = Math.max(0, (counts[oldApplication.status] ?? 0) - 1);
      counts[updated.status] = (counts[updated.status] ?? 0) + 1;
      const needsAction = counts.saved + counts.preparing + counts.ready_to_apply;
      return { ...current, by_status: counts, needs_action: needsAction };
    });

    return updated;
  };

  const handleSelectEvidence = async (
    event: FormEvent<HTMLFormElement>,
  ) => {
    event.preventDefault();
    await runEvidenceSelection(jobTitle, jobDescription, requiredSkills, preferredSkills);
  };

  const handleGenerateResume = async () => {
    setGenerationLoading(true);
    setGenerationError(null);
    setGenerated(null);

    try {
      const result = await apiRequest<GeneratedResume>(
        "/api/resumes/generate",
        {
          method: "POST",
          body: JSON.stringify(
            makeResumeRequest(
              jobTitle,
              jobDescription,
              requiredSkills,
              preferredSkills,
              { jobId: resumeJobId, confirmedSkills, includeReviewEvidenceIds: reviewIncluded },
            ),
          ),
        },
      );

      setGenerated(result);
    } catch (error) {
      setGenerationError(errorText(error));
    } finally {
      setGenerationLoading(false);
    }
  };

  const [paletteOpen, setPaletteOpen] = useState(false);
  const [openApplicationId, setOpenApplicationId] = useState<number | null>(null);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen((open) => !open);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const goTo = (next: Screen) => {
    setScreen(next);
    setMobileNavOpen(false);
  };
  const openApplication = (applicationId: number) => {
    setOpenApplicationId(applicationId);
    goTo("applications");
  };
  const searchJobsFor = (query: string) => {
    setQueryInput(query);
    setAppliedQuery(query);
    setJobsPage(0);
    goTo("jobs");
  };
  const commands: Command[] = [
    ...NAV_ITEMS.map((item) => ({ id: item.id, group: "Go to", label: item.label, hint: item.description, icon: item.icon, run: () => goTo(item.id) })),
    ...applications.map((application) => ({
      id: `application-${application.id}`,
      group: "Applications",
      label: application.job.title,
      hint: application.job.company,
      icon: FileCheck2,
      run: () => openApplication(application.id),
    })),
  ];
  const navBadges: Partial<Record<Screen, number>> = {
    applications: applications.filter((item) => ["saved", "preparing", "ready_to_apply"].includes(item.status) && item.job.is_active !== false).length,
    resume: evidence?.pending_count ?? 0,
    email: emailPendingTotal,
  };
  const sourceOptions = (stats?.jobs_by_source ?? []).map(
    (item) => item.source,
  );

  // Every known company is listed, with what you can expect from it (jobs, jobs to review, or none).
  const companyFilterOptions: FilterOption[] = companyCoverage.map((item) => ({
    value: item.name,
    label: item.name,
    meta: item.shown + item.review > 0 ? `${formatNumber(item.shown)} jobs${item.review ? ` · ${formatNumber(item.review)} to review` : ""}` : "0 jobs",
  }));
  const companyNotes = Object.fromEntries(companyCoverage.map((item) => [item.name, item.note]));

  const locationFilterOptions: FilterOption[] = locationOptions.map((item) => ({
    value: item.value || item.city,
    label: item.city,
    meta: `${formatNumber(item.job_count)} jobs`,
  }));

  return (
    <div className="flex min-h-screen text-slate-100">
      <a href="#main" onClick={(event) => { event.preventDefault(); document.getElementById("main")?.querySelector<HTMLElement>("button, a[href], input, select")?.focus(); }} className="sr-only z-[70] rounded-full bg-mint px-4 py-2 text-sm font-semibold text-ink focus:not-sr-only focus:fixed focus:left-3 focus:top-3">
        Skip to content
      </a>
      <aside className="theme-ink hidden w-[232px] shrink-0 bg-ink lg:block">
        <div className="sticky top-0 h-screen px-3 py-4">
        <SidebarContent screen={screen} onNavigate={goTo} onSearch={() => setPaletteOpen(true)} badges={navBadges} apiStatus={apiStatus} />
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-white/10 bg-surface/90 px-4 backdrop-blur lg:hidden">
          <Brand />
          <button className="icon-button" onClick={() => setMobileNavOpen((value) => !value)} aria-label="Toggle navigation" aria-expanded={mobileNavOpen}>
            {mobileNavOpen ? <X size={16} /> : <Menu size={16} />}
          </button>
        </header>
        {mobileNavOpen && (
          <div className="fixed inset-x-0 bottom-0 top-14 z-40 theme-ink bg-ink p-4 lg:hidden">
            <SidebarContent
              screen={screen}
              onNavigate={goTo}
              onSearch={() => {
                setMobileNavOpen(false);
                setPaletteOpen(true);
              }}
              badges={navBadges}
              apiStatus={apiStatus}
              showBrand={false}
            />
          </div>
        )}

        {demoMode && (
          <p role="note" className="border-b border-amber-300/30 bg-amber-300/10 px-4 py-1.5 text-center text-xs text-amber-200">
            Demo data: every company, job and resume is invented. Nothing is ever sent.
          </p>
        )}
        <main id="main" className="mx-auto w-full max-w-[1280px] flex-1 px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
            {emailConnection?.needs_reconnect && screen !== "email" && (
              <div role="alert" className="mb-6 flex flex-col justify-between gap-3 rounded-2xl border border-amber-300/25 bg-amber-300/[0.06] p-4 sm:flex-row sm:items-center">
                <p className="text-[12px] leading-5 text-amber-100">
                  Gmail has stopped updating your applications: Google no longer accepts the saved sign-in.
                </p>
                <button className="secondary-button self-start sm:self-center" onClick={() => setScreen("email")}>
                  Reconnect Gmail
                </button>
              </div>
            )}
            {apiError && (
              <div className="mb-6 flex flex-col justify-between gap-3 rounded-2xl border border-rose-400/20 bg-rose-400/[0.055] p-4 sm:flex-row sm:items-center">
                <div className="flex items-start gap-3">
                  <div className="mt-0.5 text-rose-300">
                    <Activity size={17} />
                  </div>
                  <div>
                    <p className="text-[12px] font-semibold text-rose-200">
                      The JobPilot API could not be reached
                    </p>
                    <p className="mt-1 text-xs leading-5 text-rose-200/70">
                      {apiError}
                    </p>
                    <p className="mt-1 text-xs text-slate-500">
                      Confirm that Uvicorn is running on {API_BASE}.
                    </p>
                  </div>
                </div>
                <button
                  className="secondary-button self-start !border-rose-300/15 sm:self-center"
                  onClick={() => void refreshOverview()}
                  disabled={refreshing}
                >
                  <RefreshCw size={13} />
                  Retry
                </button>
              </div>
            )}

              <motion.div key={screen} initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.15 }}>
                <ErrorBoundary>
                <Suspense fallback={<div className="panel min-h-72 rounded-2xl" role="status" aria-label="Loading this screen" />}>
                {screen === "overview" && (
                  <OverviewView
                    jobs={previewJobs}
                    evidence={evidence}
                    loading={overviewLoading}
                    onExplore={openJobs}
                    onRefresh={() => void refreshOverview()}
                    onTailor={openResumeForJob}
                    onBuild={openResumeStudio}
                    onNavigate={setScreen}
                    onOpenApplication={openApplication}
                  />
                )}

                {screen === "jobs" && (
                  <JobsView
                    jobs={jobs}
                    total={jobsTotal}
                    hasMore={jobsHasMore}
                    page={jobsPage}
                    loading={jobsLoading}
                    error={jobsError}
                    query={queryInput}
                    setQuery={(value) => {
                      setQueryInput(value);
                      setSuggestionsOpen(true);
                    }}
                    suggestions={jobSuggestions}
                    suggestionsLoading={suggestionsLoading}
                    suggestionsOpen={suggestionsOpen}
                    onQueryFocus={() => setSuggestionsOpen(true)}
                    onQueryBlur={() => {
                      window.setTimeout(
                        () => setSuggestionsOpen(false),
                        140,
                      );
                    }}
                    onSelectSuggestion={selectSuggestedTitle}
                    filterDraft={filterDraft}
                    setFilterDraft={setFilterDraft}
                    companyOptions={companyFilterOptions}
                    companyNotes={companyNotes}
                    locationOptions={locationFilterOptions}
                    sourceOptions={sourceOptions}
                    onApplyFilters={applyJobFilters}
                    reviewScope={appliedFilters.review_scope}
                    onReviewScope={switchReviewScope}
                    onReviewDecision={decideReview}
                    onPrevious={handlePreviousPage}
                    onNext={handleNextPage}
                    onRefresh={() => {
                      void refreshOverview();
                      void loadJobs();
                      void loadApplications();
                    }}
                    onTrack={(job) => void handleTrackApplication(job)}
                    isTracked={(jobId) => applications.some((item) => item.job_id === jobId)}
                    trackingJobIds={trackingJobIds}
                    onTailor={openResumeForJob}
                  />
                )}

                {screen === "applications" && (
                  <ApplicationsView
                    applications={applications}
                    total={applicationsTotal}
                    stats={applicationStats}
                    loading={applicationsLoading}
                    error={applicationsError}
                    search={applicationSearch}
                    setSearch={setApplicationSearch}
                    statusFilter={applicationStatusFilter}
                    setStatusFilter={setApplicationStatusFilter}
                    openId={openApplicationId}
                    onOpen={setOpenApplicationId}
                    onRefresh={() => void loadApplications()}
                    onUpdate={handleUpdateApplication}
                    onDiscoverJobs={openJobs}
                    onTailorResume={handleTailorTrackedJob}
                  />
                )}

                {screen === "resume" && (
                  <ResumeView
                    jobTitle={jobTitle}
                    setJobTitle={setJobTitle}
                    jobDescription={jobDescription}
                    setJobDescription={setJobDescription}
                    requiredSkills={requiredSkills}
                    setRequiredSkills={setRequiredSkills}
                    preferredSkills={preferredSkills}
                    setPreferredSkills={setPreferredSkills}
                    selection={selection}
                    selectionLoading={selectionLoading}
                    selectionError={selectionError}
                    confirmedSkills={confirmedSkills}
                    onToggleSkill={toggleConfirmedSkill}
                    reviewIncluded={reviewIncluded}
                    onToggleReview={toggleReviewEvidence}
                    generated={generated}
                    generationLoading={generationLoading}
                    generationError={generationError}
                    onSelect={handleSelectEvidence}
                    onGenerate={() => void handleGenerateResume()}
                    applications={applications}
                    onPickJob={(jobId) => void handleTailorTrackedJob(jobId)}
                  />
                )}


                {screen === "coverage" && <CoverageView />}

                {screen === "recommended" && <RecommendedView />}

                {screen === "documents" && <DocumentsView />}

                {screen === "insights" && <InsightsView />}

                {screen === "network" && <NetworkView />}

                {screen === "email" && (
                  <EmailIntelligenceView
                    connection={emailConnection}
                    events={emailEvents}
                    applications={applications}
                    loading={emailLoading}
                    syncing={emailSyncing}
                    suggestionsKey={emailSyncCount}
                    error={emailError}
                    notice={emailNotice}
                    selectedApplicationIds={emailSelectedApplicationIds}
                    eventFilter={emailEventFilter}
                    pendingTotal={emailPendingTotal}
                    eventTotal={emailEventTotal}
                    onFilterChange={setEmailEventFilter}
                    onRefresh={() => {
                      void loadEmailIntelligence();
                      void loadApplications();
                    }}
                    onConnect={handleEmailConnect}
                    onSync={handleEmailSync}
                    onDisconnect={handleEmailDisconnect}
                    onReview={handleEmailEventReview}
                    onSelectApplication={handleEmailApplicationSelect}
                  />
                )}
                </Suspense>
                </ErrorBoundary>
              </motion.div>
        </main>
      </div>
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} commands={commands} onSearchJobs={searchJobsFor} />
    </div>
  );
}

export default App;
