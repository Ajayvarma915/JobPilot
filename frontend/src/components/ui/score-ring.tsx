// A match score as a ring: the number to read and an arc to compare at a glance.
import { type JobMatch } from "../../types";

const TONE: Record<JobMatch["recommendation"], string> = {
  strong_match: "#008f5d",
  good_match: "#2563eb",
  review: "#d97706",
  low_match: "#e11d48",
};

function toneFor(score: number): JobMatch["recommendation"] {
  return score >= 75 ? "strong_match" : score >= 60 ? "good_match" : score >= 45 ? "review" : "low_match";
}

export function ScoreRing({ match: full, score: bare, size = 48 }: { match?: JobMatch; score?: number | null; size?: number }) {
  const match = full ?? (typeof bare === "number" ? { score: bare, recommendation: toneFor(bare), recommendation_label: "" } : undefined);
  const stroke = Math.max(3, Math.round(size / 12));
  const radius = (size - stroke) / 2;
  const around = 2 * Math.PI * radius;
  const score = match ? Math.round(match.score) : null;
  const label = match ? [`Match ${score} out of 100`, match.recommendation_label].filter(Boolean).join(", ") : "No match score";

  return (
    <span className="relative inline-grid shrink-0 place-items-center" style={{ width: size, height: size }} role="img" aria-label={label} title={label}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="-rotate-90" aria-hidden="true">
        <circle cx={size / 2} cy={size / 2} r={radius} fill="none" stroke="#e1e9e4" strokeWidth={stroke} />
        {match && (
          <circle
            cx={size / 2}
            cy={size / 2}
            r={radius}
            fill="none"
            stroke={TONE[match.recommendation]}
            strokeWidth={stroke}
            strokeLinecap="round"
            strokeDasharray={`${(Math.max(0, Math.min(100, match.score)) / 100) * around} ${around}`}
          />
        )}
      </svg>
      <span className="absolute font-display font-bold tabular-nums text-slate-100" style={{ fontSize: size * 0.34 }} aria-hidden="true">
        {score ?? "–"}
      </span>
    </span>
  );
}
