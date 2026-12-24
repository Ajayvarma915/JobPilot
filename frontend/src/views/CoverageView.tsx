import { useEffect, useMemo, useState } from "react";
import { Building2, ExternalLink, LoaderCircle, RefreshCw, Search } from "lucide-react";
import { API_BASE } from "../config";
import { EmptyState, SectionHeading } from "../components";
import { CompanyTile } from "../components/ui/company-tile";
import { errorText } from "../lib";
import { formatDayTime, sentence } from "../lib/format";
import { type SourceHealthItem, type SourceHealthResponse } from "../types";

const STATE_LABELS: Record<string, string> = {
  active: "Active",
  verified: "Verified",
  configured: "Configured",
  awaiting_validation: "Not tested yet",
  discovered: "Add by link",
  temporarily_unavailable: "Temporarily unavailable",
  failed: "Failed",
  deprecated: "Deprecated",
};

const STATE_TONES: Record<string, string> = {
  active: "border-emerald-400/20 bg-emerald-400/[0.08] text-emerald-300",
  verified: "border-emerald-400/20 bg-emerald-400/[0.08] text-emerald-300",
  configured: "border-sky-400/20 bg-sky-400/[0.08] text-sky-300",
  awaiting_validation: "border-amber-300/20 bg-amber-300/[0.08] text-amber-200",
  discovered: "border-slate-500/30 bg-slate-500/[0.1] text-slate-300",
  temporarily_unavailable: "border-orange-400/20 bg-orange-400/[0.08] text-orange-300",
  failed: "border-rose-400/20 bg-rose-400/[0.08] text-rose-300",
  deprecated: "border-slate-600/30 bg-slate-600/[0.1] text-slate-400",
};

// The server's short codes, in words. Anything new falls back to the code with its underscores removed.
const DETAILS: Record<string, string> = {
  pending_ats_discovery: "No job feed found yet",
  official_career_page_only: "Has a careers page, no job feed",
  configured_needs_live_validation: "Set up, waiting for a test run",
};

const SYSTEMS: Record<string, string> = {
  amazon_jobs: "Amazon Jobs",
  ashby: "Ashby",
  atlassian_careers: "Atlassian",
  google_careers: "Google Careers",
  greenhouse: "Greenhouse",
  lever: "Lever",
  oracle_hcm: "Oracle",
  smartrecruiters: "SmartRecruiters",
  workday: "Workday",
};

function count(value: number | null): string {
  return value === null || value === undefined ? "—" : String(value);
}

function StateBadge({ state }: { state: string }) {
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-1 text-xs font-medium ${
        STATE_TONES[state] ?? STATE_TONES.discovered
      }`}
    >
      {STATE_LABELS[state] ?? state}
    </span>
  );
}

function enrichmentLabel(item: SourceHealthItem): string {
  if (item.detail_attempted === null) return "not reported";
  return `${item.detail_succeeded ?? 0}/${item.detail_attempted}`;
}

export function CoverageView() {
  const [data, setData] = useState<SourceHealthResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [stateFilter, setStateFilter] = useState("all");
  const [query, setQuery] = useState("");

  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    let cancelled = false;
    fetch(`${API_BASE}/api/sources/health`)
      .then((response) => {
        if (!response.ok) {
          throw new Error(`Source health request failed (${response.status}).`);
        }
        return response.json() as Promise<SourceHealthResponse>;
      })
      .then((payload) => {
        if (!cancelled) {
          setData(payload);
          setError(null);
        }
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(errorText(caught));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [reloadToken]);

  const refresh = () => {
    setLoading(true);
    setReloadToken((token) => token + 1);
  };

  const items = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return (data?.items ?? []).filter((item) => {
      if (stateFilter !== "all" && item.state !== stateFilter) return false;
      if (!needle) return true;
      return (
        (item.name ?? "").toLowerCase().includes(needle) ||
        (item.provider ?? "").toLowerCase().includes(needle)
      );
    });
  }, [data, stateFilter, query]);

  const summary = data?.summary;

  return (
    <div className="space-y-4">
      <SectionHeading
        title="Job sources"
        description="Every company JobPilot knows about, whether its job list can be read, and when it was last read."
        right={
          <button
            type="button"
            onClick={refresh}
            disabled={loading}
            className="secondary-button"
          >
            {loading ? <LoaderCircle className="loading-ring h-3.5 w-3.5" /> : <RefreshCw size={14} />}
            Refresh
          </button>
        }
      />

      {error && (
        <div role="alert" className="rounded-2xl border border-rose-400/20 bg-rose-400/[0.06] px-4 py-3 text-sm text-rose-200">
          {error} Start the backend and press Refresh.
        </div>
      )}

      {summary && (
        <dl className="panel grid grid-cols-2 divide-slate-800 rounded-2xl sm:grid-cols-4 sm:divide-x">
          {[
            { label: "Companies", value: summary.total },
            { label: "Read automatically", value: summary.by_state.active ?? 0 },
            { label: "Not tested yet", value: summary.by_state.awaiting_validation ?? 0 },
            { label: "Never read", value: summary.never_fetched },
          ].map((figure) => (
            <div key={figure.label} className="flex items-baseline gap-2 px-5 py-3">
              <dd className="font-display text-2xl font-bold tabular-nums text-slate-100">{figure.value}</dd>
              <dt className="text-[13px] text-slate-500">{figure.label}</dt>
            </div>
          ))}
        </dl>
      )}

      <div className="panel rounded-2xl p-4">
        <div className="mb-4 flex flex-wrap items-center gap-3">
          <div className="relative min-w-52 flex-1">
            <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Company or job system"
              aria-label="Search companies"
              className="field !pl-9"
            />
          </div>
          <select
            value={stateFilter}
            onChange={(event) => setStateFilter(event.target.value)}
            aria-label="Filter by state"
            className="field !w-auto"
          >
            <option value="all">All states</option>
            {Object.entries(STATE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          <p className="text-xs text-slate-500">
            {items.length} of {data?.items.length ?? 0} shown
          </p>
        </div>

        {loading && !data ? (
          <div className="flex min-h-44 items-center justify-center text-sm text-slate-400">
            <LoaderCircle className="loading-ring mr-2 h-4 w-4" /> Loading source health…
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            icon={Building2}
            title={data ? "No companies match" : "No data yet"}
            message={
              data
                ? "Try a different search or state filter."
                : "The registry could not be loaded. Check that the backend is running."
            }
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-slate-700/60 text-xs font-medium text-slate-500">
                  <th className="py-2 pr-3 font-semibold">Company</th>
                  <th className="py-2 pr-3 font-semibold">Job system</th>
                  <th className="py-2 pr-3 font-semibold">State</th>
                  <th className="py-2 pr-3 font-semibold">Last read</th>
                  <th className="py-2 pr-3 text-right font-semibold">Jobs that fit</th>
                  <th className="py-2 pr-3 text-right font-semibold">To review</th>
                  <th className="py-2 font-semibold">Last problem</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id} className="border-b border-slate-800/70 align-middle text-slate-300">
                    <td className="py-2 pr-3">
                      <div className="flex items-center gap-2.5 font-semibold text-slate-100">
                        <CompanyTile name={item.name} size={28} />
                        {item.careers_url ? (
                          <a href={item.careers_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 hover:underline" title="Open the careers page">
                            {item.name} <ExternalLink size={11} className="text-slate-500" aria-hidden="true" />
                          </a>
                        ) : item.name}
                      </div>
                    </td>
                    <td className="py-2 pr-3">{item.provider && item.provider !== "None" ? SYSTEMS[item.provider] ?? sentence(item.provider) : "—"}</td>
                    <td className="py-2 pr-3">
                      <StateBadge state={item.state} />
                      {item.state_detail && (
                        <div className="mt-0.5 max-w-52 text-xs leading-4 text-slate-500">{DETAILS[item.state_detail] ?? sentence(item.state_detail)}</div>
                      )}
                    </td>
                    <td className="py-2 pr-3 whitespace-nowrap">{item.never_fetched ? "Not yet" : formatDayTime(item.last_success_at)}</td>
                    <td
                      className="py-2 pr-3 text-right font-display text-base font-bold tabular-nums text-slate-100"
                      title={`${count(item.raw_jobs)} read, ${count(item.unique_jobs)} unique, ${count(item.jobs_with_description)} with a description; detail fetch ${enrichmentLabel(item)}`}
                    >
                      {count(item.eligible_jobs)}
                    </td>
                    <td className="py-2 pr-3 text-right tabular-nums">{count(item.review_jobs)}</td>
                    <td className="py-2 text-xs text-rose-300/90">
                      {item.last_error ? (
                        <>
                          <div className="max-w-64 break-words">{item.last_error}</div>
                          <div className="mt-0.5 text-slate-500">{formatDayTime(item.last_failure_at)}</div>
                        </>
                      ) : (
                        <span className="text-slate-600">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
