import { motion } from "motion/react";
import { ArrowRight, ArrowUpRight, BriefcaseBusiness, CheckCircle2, FileText, RefreshCw } from "lucide-react";
import { EmptyState, JobMiniCard, SectionHeading } from "../components";
import { categoryLabel } from "../lib";
import { type EvidenceSummary, type Job, type Screen } from "../types";
import { WorkflowGuide } from "./WorkflowGuide";

export function OverviewView({
  jobs,
  evidence,
  loading,
  onExplore,
  onRefresh,
  onTailor,
  onBuild,
  onNavigate,
}: {
  jobs: Job[];
  evidence: EvidenceSummary | null;
  loading: boolean;
  onExplore: () => void;
  onRefresh: () => void;
  onTailor: (job: Job) => void;
  onBuild: () => void;
  onNavigate: (screen: Screen) => void;
}) {
  const verifiedPercent =
    evidence && evidence.record_count > 0
      ? Math.round((evidence.verified_count / evidence.record_count) * 100)
      : 0;

  return (
    <div className="space-y-7">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-white">Start here</h1>
          <p className="mt-1 text-[13px] text-slate-400">What to do next, and how the whole job search fits together.</p>
        </div>
        <button className="secondary-button" onClick={onRefresh} disabled={loading} title="Reload this page's data">
          <RefreshCw size={14} className={loading ? "loading-ring" : ""} />
          Refresh
        </button>
      </div>

      <WorkflowGuide onNavigate={onNavigate} />

      <section className="grid grid-cols-1 gap-5 2xl:grid-cols-[minmax(0,1.55fr)_minmax(320px,0.85fr)]">
        <div className="panel rounded-2xl p-5 sm:p-6">
          <SectionHeading
            eyebrow="Best matches"
            title="Top matches for you"
            description="The best-scoring jobs in your list today. Find jobs shows all of them, with filters."
            right={
              <button className="secondary-button !px-3 !py-2" onClick={onExplore}>
                See all jobs
                <ArrowUpRight size={14} />
              </button>
            }
          />
          {jobs.length > 0 ? (
            <div>
              {jobs.map((job) => (
                <JobMiniCard key={job.id} job={job} onTailor={onTailor} />
              ))}
            </div>
          ) : (
            <EmptyState
              icon={BriefcaseBusiness}
              title={loading ? "Loading jobs" : "No jobs to show yet"}
              message={loading ? "Fetching your jobs." : "Open Find jobs and press Update jobs now to read the company career pages."}
            />
          )}
        </div>

        <div className="panel rounded-2xl p-5 sm:p-6">
          <SectionHeading
            eyebrow="Your resume"
            title="Resume statements"
            description="Tailored resumes only use statements you have confirmed."
          />

          <div className="mt-6 flex items-end justify-between gap-4">
            <div>
              <p className="text-3xl font-semibold tracking-tight text-white">{evidence ? `${verifiedPercent}%` : "—"}</p>
              <p className="mt-1 text-[11px] text-slate-500">confirmed</p>
            </div>
            <div className="mb-1 flex items-center gap-1.5 text-[11px] text-emerald-300">
              <CheckCircle2 size={14} />
              {evidence?.pending_count === 0 ? "All confirmed" : `${evidence?.pending_count ?? "—"} left to confirm`}
            </div>
          </div>

          <div className="mt-4 h-2 overflow-hidden rounded-full bg-slate-800">
            <motion.div
              className="h-full rounded-full bg-gradient-to-r from-blue-500 to-emerald-400"
              initial={{ width: 0 }}
              animate={{ width: `${verifiedPercent}%` }}
              transition={{ duration: 0.75, ease: "easeOut" }}
            />
          </div>

          <div className="mt-5 space-y-3">
            {Object.entries(evidence?.counts_by_category ?? {})
              .sort(([a], [b]) => a.localeCompare(b))
              .map(([category, count]) => (
                <div key={category} className="flex items-center justify-between text-[11px]">
                  <span className="capitalize text-slate-400">{categoryLabel(category)}</span>
                  <span className="font-semibold tabular-nums text-slate-200">{count}</span>
                </div>
              ))}
          </div>

          <button className="secondary-button mt-6 w-full" onClick={onBuild}>
            <FileText size={14} />
            Open Resume
            <ArrowRight size={14} />
          </button>
        </div>
      </section>
    </div>
  );
}
