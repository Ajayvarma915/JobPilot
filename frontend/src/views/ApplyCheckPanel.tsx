import { useState } from "react";
import { CheckCircle2, CircleAlert, LoaderCircle, OctagonX, ShieldQuestion } from "lucide-react";
import { API_BASE } from "../config";
import { errorText } from "../lib";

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
  good_fit: "border-emerald-400/30 bg-emerald-400/10 text-emerald-100",
  stretch: "border-amber-300/30 bg-amber-300/10 text-amber-100",
  unlikely: "border-rose-400/30 bg-rose-400/10 text-rose-100",
};

function LevelIcon({ level }: { level: ApplyCheckItem["level"] }) {
  if (level === "ok") return <CheckCircle2 size={14} className="mt-0.5 shrink-0 text-emerald-300" aria-label="Fine" />;
  if (level === "warn") return <CircleAlert size={14} className="mt-0.5 shrink-0 text-amber-300" aria-label="Check this" />;
  return <OctagonX size={14} className="mt-0.5 shrink-0 text-rose-300" aria-label="Problem" />;
}

// Asks the API whether you could realistically be hired for this posting, and shows each reason with the
// posting's own wording, so the answer can be checked rather than trusted.
export function ApplyCheckPanel({ jobId }: { jobId: number }) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ApplyCheckResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = () => {
    setBusy(true);
    setError(null);
    fetch(`${API_BASE}/api/jobs/${jobId}/apply-check`)
      .then(async (response) => {
        if (!response.ok) throw new Error(`The check failed (${response.status}).`);
        return (await response.json()) as ApplyCheckResult;
      })
      .then(setResult)
      .catch((caught: unknown) => setError(errorText(caught)))
      .finally(() => setBusy(false));
  };

  return (
    <div className="mt-3">
      {!result && (
        <button className="secondary-button !px-3 !py-2" onClick={run} disabled={busy} title="Checks the posting's hard requirements against what you have">
          {busy ? <LoaderCircle size={13} className="loading-ring" /> : <ShieldQuestion size={13} />}
          Can I really apply?
        </button>
      )}
      {error && <p className="mt-2 text-xs text-rose-200">{error}</p>}
      {result && (
        <section className={`rounded-xl border px-4 py-3 ${VERDICT_STYLE[result.verdict]}`} aria-label="Can I really apply">
          <p className="text-sm font-semibold">{result.headline}</p>
          <ul className="mt-2 space-y-2">
            {result.checks.map((item, index) => (
              <li key={`${item.kind}-${index}`} className="flex gap-2 text-xs leading-5 text-slate-200">
                <LevelIcon level={item.level} />
                <span>
                  {item.text}
                  {item.quote && <span className="mt-1 block border-l-2 border-slate-500/50 pl-2 text-slate-400">“{item.quote}”</span>}
                </span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-slate-400">
            Based on your {result.your_years} years and {result.based_on_confirmed_statements} confirmed resume statements. A referral can change the answer.
          </p>
        </section>
      )}
    </div>
  );
}
