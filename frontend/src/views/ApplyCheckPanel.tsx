import { useEffect, useState } from "react";
import { CheckCircle2, CircleAlert, LoaderCircle, OctagonX } from "lucide-react";
import { apiRequest, errorText } from "../lib";

interface ApplyCheckItem {
  kind: string;
  level: "ok" | "warn" | "block";
  text: string;
  quote: string;
}

interface ApplyCheckResult {
  verdict: "good_fit" | "stretch" | "unlikely";
  headline: string;
  your_years: number;
  checks: ApplyCheckItem[];
  based_on_confirmed_statements: number;
}

const VERDICT_STYLE: Record<ApplyCheckResult["verdict"], string> = {
  good_fit: "border-emerald-400/25 bg-emerald-400/[0.06] text-emerald-200",
  stretch: "border-amber-300/25 bg-amber-300/[0.06] text-amber-100",
  unlikely: "border-rose-400/25 bg-rose-400/[0.06] text-rose-200",
};

function LevelIcon({ level }: { level: ApplyCheckItem["level"] }) {
  if (level === "ok") return <CheckCircle2 size={14} className="mt-0.5 shrink-0 text-emerald-400" aria-label="Fine" />;
  if (level === "warn") return <CircleAlert size={14} className="mt-0.5 shrink-0 text-amber-300" aria-label="Check this" />;
  return <OctagonX size={14} className="mt-0.5 shrink-0 text-rose-400" aria-label="Problem" />;
}

// Whether you could realistically be hired for this posting, each reason shown with the posting's own wording
// so it can be checked rather than trusted. Give it a key per job: it asks once when it appears.
export function ApplyCheckPanel({ jobId }: { jobId: number }) {
  const [result, setResult] = useState<ApplyCheckResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    apiRequest<ApplyCheckResult>(`/api/jobs/${jobId}/apply-check`)
      .then((answer) => {
        if (!cancelled) setResult(answer);
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(errorText(caught));
      });
    return () => {
      cancelled = true;
    };
  }, [jobId]);

  if (error) return <p className="text-xs text-rose-300">{error}</p>;
  if (!result) {
    return (
      <div className="flex min-h-24 items-center gap-2 rounded-xl border border-white/10 px-4 text-[13px] text-slate-500" role="status">
        <LoaderCircle size={14} className="loading-ring" /> Checking the requirements
      </div>
    );
  }

  return (
    <section className={`rounded-xl border px-4 py-3 ${VERDICT_STYLE[result.verdict]}`} aria-label="Can I really apply">
      <p className="text-[13px] font-semibold">{result.headline}</p>
      <ul className="mt-2.5 space-y-2">
        {result.checks.map((item, index) => (
          <li key={`${item.kind}-${index}`} className="flex gap-2 text-[13px] leading-5 text-slate-200">
            <LevelIcon level={item.level} />
            <span>
              {item.text}
              {item.quote && <span className="mt-1 block border-l-2 border-white/15 pl-2 text-xs leading-5 text-slate-400">“{item.quote}”</span>}
            </span>
          </li>
        ))}
      </ul>
      <p className="mt-2.5 text-xs text-slate-500">
        Based on your {result.your_years} years and {result.based_on_confirmed_statements} confirmed resume statements. A referral can change the answer.
      </p>
    </section>
  );
}
