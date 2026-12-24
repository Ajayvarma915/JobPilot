import { useEffect, useState } from "react";
import { ExternalLink, LoaderCircle, RefreshCw, Target } from "lucide-react";
import { API_BASE } from "../config";
import { EmptyState, SectionHeading } from "../components";
import { CompanyTile } from "../components/ui/company-tile";
import { ScoreRing } from "../components/ui/score-ring";
import { errorText } from "../lib";
import {
  type ComparisonResponse,
  type RecommendationItem,
  type RecommendationResponse,
} from "../types";

const SORTS: Array<{ value: string; label: string }> = [
  { value: "opportunity", label: "Best opportunity" },
  { value: "score", label: "Highest match score" },
  { value: "newest", label: "Newest" },
  { value: "company", label: "Company" },
  { value: "location", label: "Location" },
  { value: "experience", label: "Experience required" },
  { value: "salary", label: "Disclosed salary" },
];

const ACTION_TONES: Record<string, string> = {
  apply_now: "border-emerald-400/25 bg-emerald-400/[0.1] text-emerald-300",
  review_first: "border-amber-300/25 bg-amber-300/[0.1] text-amber-200",
  prepare_missing_skills: "border-sky-400/25 bg-sky-400/[0.1] text-sky-300",
  skip: "border-slate-500/30 bg-slate-500/[0.1] text-slate-300",
};

function ActionBadge({ item }: { item: RecommendationItem }) {
  return (
    <span className={`inline-flex shrink-0 rounded-md border px-2 py-0.5 text-xs ${ACTION_TONES[item.action]}`}>
      {item.action_label}
    </span>
  );
}

function salaryLabel(item: RecommendationItem): string {
  const pay = item.compensation;
  if (pay.min_lpa === null) return "Pay not disclosed";
  return pay.max_lpa && pay.max_lpa !== pay.min_lpa ? `${pay.min_lpa}-${pay.max_lpa} LPA` : `${pay.min_lpa} LPA`;
}

function ComparisonTable({ data, onClose }: { data: ComparisonResponse; onClose: () => void }) {
  const best = data.highlights.best_overall_job_id;
  return (
    <div className="panel mb-5 rounded-2xl p-4">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="text-sm font-semibold text-slate-100">Side-by-side comparison</h3>
        <button type="button" onClick={onClose} className="text-xs text-slate-400 hover:text-slate-200">
          Close
        </button>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] border-collapse text-left text-xs text-slate-300">
          <thead>
            <tr className="border-b border-slate-700/60 text-xs font-medium text-slate-500">
              <th className="py-2 pr-3 font-semibold">&nbsp;</th>
              {data.jobs.map((job) => (
                <th key={job.id} className="py-2 pr-3 font-semibold normal-case tracking-normal text-slate-200">
                  {job.title}
                  <div className="text-xs font-normal text-slate-500">{job.company}</div>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr className="border-b border-slate-800/70">
              <td className="py-2 pr-3 text-slate-500">Match score</td>
              {data.jobs.map((job) => (
                <td key={job.id} className="py-2 pr-3 tabular-nums">
                  {job.score ?? "—"}
                  {job.id === best && <span className="ml-2 text-emerald-300">best</span>}
                </td>
              ))}
            </tr>
            <tr className="border-b border-slate-800/70">
              <td className="py-2 pr-3 text-slate-500">Experience asked</td>
              {data.jobs.map((job) => (
                <td key={job.id} className="py-2 pr-3">{job.required_years === null ? "not stated" : `${job.required_years} yr`}</td>
              ))}
            </tr>
            <tr className="border-b border-slate-800/70 align-top">
              <td className="py-2 pr-3 text-slate-500">Blockers</td>
              {data.jobs.map((job) => (
                <td key={job.id} className="py-2 pr-3 text-rose-300/90">
                  {job.blockers.length ? job.blockers.join("; ") : <span className="text-slate-600">none</span>}
                </td>
              ))}
            </tr>
            {data.highlights.skill_matrix.map((row) => (
              <tr key={row.skill} className="border-b border-slate-800/70">
                <td className="py-2 pr-3 text-slate-400">{row.skill}</td>
                {data.jobs.map((job) => {
                  const status = row.jobs[String(job.id)];
                  return (
                    <td key={job.id} className="py-2 pr-3">
                      {status === "matched" ? (
                        <span className="text-emerald-300">you have it</span>
                      ) : status === "missing" ? (
                        <span className="text-amber-200">missing</span>
                      ) : (
                        <span className="text-slate-600">not required</span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data.highlights.skills_missing_everywhere.length > 0 && (
        <p className="mt-3 text-xs text-slate-400">
          Missing in every job that asks for it: {data.highlights.skills_missing_everywhere.join(", ")}
        </p>
      )}
    </div>
  );
}

export function RecommendedView() {
  const [data, setData] = useState<RecommendationResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [sort, setSort] = useState("opportunity");
  const [includeSkip, setIncludeSkip] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);
  const [selected, setSelected] = useState<number[]>([]);
  const [comparison, setComparison] = useState<ComparisonResponse | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const query = new URLSearchParams({ sort, limit: "20", include_skip: String(includeSkip) });
    fetch(`${API_BASE}/api/recommendations?${query.toString()}`)
      .then((response) => {
        if (!response.ok) throw new Error(`Recommendations request failed (${response.status}).`);
        return response.json() as Promise<RecommendationResponse>;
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
  }, [sort, includeSkip, reloadToken]);

  const refresh = () => {
    setLoading(true);
    setReloadToken((token) => token + 1);
  };

  const toggle = (id: number) => {
    setSelected((current) => {
      if (current.includes(id)) return current.filter((value) => value !== id);
      return current.length >= 4 ? current : [...current, id];
    });
  };

  const compare = () => {
    setCompareError(null);
    fetch(`${API_BASE}/api/jobs/compare?ids=${selected.join(",")}`)
      .then((response) => {
        if (!response.ok) throw new Error(`Comparison request failed (${response.status}).`);
        return response.json() as Promise<ComparisonResponse>;
      })
      .then(setComparison)
      .catch((caught: unknown) => setCompareError(errorText(caught)));
  };

  const summary = data?.summary;

  return (
    <div className="space-y-4">
      <SectionHeading
        title="Best matches"
        description={summary ? `${summary.considered} jobs considered. The rules decide what to do next; freshness and disclosed pay only order the list.` : "Jobs that fit you, each with a clear next step."}
        right={
          <button type="button" onClick={refresh} disabled={loading} className="icon-button" aria-label="Refresh" title="Refresh">
            <RefreshCw size={14} className={loading ? "loading-ring" : ""} />
          </button>
        }
      />

      {error && (
        <p role="alert" className="rounded-lg border border-rose-400/20 bg-rose-400/[0.06] px-3 py-2 text-[13px] text-rose-200">
          {error} Check that JobPilot is running, then refresh.
        </p>
      )}

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <select value={sort} onChange={(event) => setSort(event.target.value)} aria-label="Sort recommendations" className="field !w-auto">
          {SORTS.map((option) => (
            <option key={option.value} value={option.value}>{option.label}</option>
          ))}
        </select>
        <label className="flex items-center gap-2 text-[13px] text-slate-400">
          <input type="checkbox" checked={includeSkip} onChange={(event) => setIncludeSkip(event.target.checked)} />
          Also show jobs to skip
        </label>
        {selected.length > 0 && (
          <button type="button" onClick={compare} disabled={selected.length < 2} className="secondary-button">
            Compare {selected.length} of 4
          </button>
        )}
        {summary && (
          <span className="ml-auto flex flex-wrap gap-3 text-xs text-slate-500">
            {Object.entries(summary.by_action).filter(([, count]) => Number(count) > 0).map(([action, count]) => (
              <span key={action}>{count} {action.replace(/_/g, " ")}</span>
            ))}
          </span>
        )}
      </div>

      {compareError && <p className="text-xs text-rose-300">{compareError}</p>}
      {comparison && <ComparisonTable data={comparison} onClose={() => setComparison(null)} />}

      {loading && !data ? (
        <div className="panel flex min-h-44 items-center justify-center gap-2 rounded-2xl text-sm text-slate-400">
          <LoaderCircle className="loading-ring h-4 w-4" /> Ranking your jobs…
        </div>
      ) : !data || data.items.length === 0 ? (
        <div className="panel rounded-2xl">
          <EmptyState icon={Target} title="Nothing to recommend yet" message={data ? "No stored job passes your early-career and India rules with a next step. Update jobs to bring in more." : "Recommendations could not be loaded."} />
        </div>
      ) : (
        <ul className="grid grid-cols-1 gap-3 xl:grid-cols-2">
          {data.items.map((item) => (
            <li key={item.id} className={`panel panel-hover flex items-start gap-3 rounded-2xl p-4 ${selected.includes(item.id) ? "!border-ink" : ""}`}>
              <CompanyTile name={item.company} />
              <div className="min-w-0 flex-1">
                <a href={item.url} target="_blank" rel="noreferrer" className="inline-flex max-w-full items-center gap-1.5 text-sm font-semibold text-slate-100 hover:underline">
                  <span className="truncate">{item.title}</span>
                  <ExternalLink size={12} className="shrink-0 text-slate-500" aria-hidden="true" />
                </a>
                <p className="text-xs text-slate-500">{item.company} · {item.location ?? "Location not stated"} · {salaryLabel(item)}</p>
                {item.missing_required_skills.length > 0 ? (
                  <ul className="mt-2 flex flex-wrap gap-1.5" aria-label="Missing required skills">
                    {item.missing_required_skills.map((skill) => <li key={skill} className="chip chip-miss">Missing {skill}</li>)}
                  </ul>
                ) : (
                  <p className="mt-2 text-xs leading-5 text-slate-400">{item.reasons.join(". ")}</p>
                )}
                <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                  <ActionBadge item={item} />
                  <label className="flex items-center gap-1.5 text-xs text-slate-500">
                    <input type="checkbox" checked={selected.includes(item.id)} onChange={() => toggle(item.id)} aria-label={`Compare ${item.title}`} />
                    Compare
                  </label>
                </div>
              </div>
              <ScoreRing score={item.match_score} />
            </li>
          ))}
        </ul>
      )}

      {data && data.skill_gap.gaps.length > 0 && (
        <section className="panel rounded-2xl p-5">
          <h2 className="font-display text-lg font-bold text-slate-100">Skills worth building</h2>
          <p className="mt-1 text-xs text-slate-400">{data.skill_gap.note}</p>
          <ul className="mt-4 space-y-3">
            {data.skill_gap.gaps.map((gap) => (
              <li key={gap.skill}>
                <p className="flex flex-wrap items-baseline justify-between gap-2 text-[13px]">
                  <span className="font-semibold text-slate-100">{gap.skill}</span>
                  <span className="text-xs tabular-nums text-slate-500">
                    required in {gap.jobs_requiring} of {data.skill_gap.jobs_considered} jobs
                    {gap.companies.length > 0 && ` · ${gap.companies.join(", ")}`}
                  </span>
                </p>
                <div className="mt-1.5 h-2.5 rounded-r-[4px] bg-slate-900" aria-hidden="true">
                  <div className="h-full rounded-r-[4px] bg-bar" style={{ width: `${(gap.jobs_requiring / Math.max(1, data.skill_gap.jobs_considered)) * 100}%` }} />
                </div>
              </li>
            ))}
          </ul>
          {data.skill_gap.learning_plan.length > 0 && (
            <ol className="mt-4 list-decimal space-y-1.5 pl-5 text-xs text-slate-400">
              {data.skill_gap.learning_plan.map((step) => (
                <li key={step.skill}>{step.step}</li>
              ))}
            </ol>
          )}
        </section>
      )}
    </div>
  );
}
