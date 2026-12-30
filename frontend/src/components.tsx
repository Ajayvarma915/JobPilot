import { useId, useState, type ReactNode } from "react";
import { CheckCircle2, ChevronDown, Navigation, Search, type LucideIcon } from "lucide-react";

import { payText } from "./lib/pay";
import { type ExpectedPay, type FilterOption, type JobCompensation, type JobMatch } from "./types";

const SCORE_TONE: Record<JobMatch["recommendation"], string> = {
  strong_match: "bg-emerald-400",
  good_match: "bg-blue-400",
  review: "bg-amber-300",
  low_match: "bg-rose-400",
};

export function MatchBadge({ match }: { match?: JobMatch }) {
  if (!match) {
    return <span className="text-xs text-slate-500">Match unavailable</span>;
  }

  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs text-slate-300" title={`Match score ${match.score} out of 100`}>
      <span className={`h-1.5 w-1.5 rounded-full ${SCORE_TONE[match.recommendation] ?? "bg-slate-500"}`} />
      <span className="font-semibold tabular-nums text-slate-100">{Math.round(match.score)}</span>
      {match.recommendation_label}
    </span>
  );
}

export function MatchDetails({ match }: { match?: JobMatch }) {
  if (!match) {
    return (
      <p className="mt-3 text-xs text-slate-500">
        Match details are unavailable for this job.
      </p>
    );
  }

  const components: Array<{
    label: string;
    value: number;
    max: number;
  }> = [
    { label: "Role fit", value: match.score_breakdown.role, max: match.weights.role },
    { label: "Seniority", value: match.score_breakdown.seniority, max: match.weights.seniority },
    { label: "Experience", value: match.score_breakdown.experience, max: match.weights.experience },
    { label: "Skills", value: match.score_breakdown.skills, max: match.weights.skills },
    { label: "Education", value: match.score_breakdown.education, max: match.weights.education },
    { label: "Location", value: match.score_breakdown.location, max: match.weights.location },
  ];

  return (
    <div className="mt-4 grid grid-cols-1 gap-4 border-t border-slate-700/50 pt-4 xl:grid-cols-2">
      <div>
        <p className="mb-2 text-xs font-medium text-slate-500">
          Score breakdown
        </p>

        <div className="space-y-2.5">
          {components.map((component) => (
            <div key={component.label}>
              <div className="mb-1 flex items-center justify-between gap-3 text-xs">
                <span className="text-slate-400">{component.label}</span>
                <span className="tabular-nums text-slate-300">
                  {component.value.toFixed(1)} / {component.max}
                </span>
              </div>

              <div className="h-1.5 overflow-hidden rounded-full bg-slate-800">
                <div
                  className="h-full rounded-full bg-slate-300"
                  style={{
                    width: `${Math.max(
                      0,
                      Math.min(100, (component.value / component.max) * 100),
                    )}%`,
                  }}
                />
              </div>
            </div>
          ))}
        </div>

        <p className="mt-3 text-xs text-slate-500">
          JD analysis confidence: {match.analysis_confidence}
          {match.required_years != null
            ? ` · Minimum experience detected: ${match.required_years}+ years`
            : " · No explicit minimum years detected"}
        </p>
      </div>

      <div className="space-y-3">
        <div>
          <p className="mb-1.5 text-xs font-medium text-slate-500">
            Why it matches
          </p>

          {match.reasons.length > 0 ? (
            <ul className="space-y-1.5">
              {match.reasons.map((reason, index) => (
                <li
                  key={`${index}-${reason}`}
                  className="flex gap-2 text-xs leading-4 text-slate-300"
                >
                  <CheckCircle2
                    size={12}
                    className="mt-0.5 shrink-0 text-emerald-300"
                  />
                  <span>{reason}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-slate-500">
              No positive match signals were identified.
            </p>
          )}
        </div>

        {match.matched_required_skills.length > 0 && (
          <div>
            <p className="mb-1 text-xs font-semibold text-emerald-300">
              Required skills matched
            </p>
            <p className="text-xs leading-4 text-slate-300">
              {match.matched_required_skills.join(", ")}
            </p>
          </div>
        )}

        {match.matched_preferred_skills.length > 0 && (
          <div>
            <p className="mb-1 text-xs font-semibold text-blue-300">
              Preferred skills matched
            </p>
            <p className="text-xs leading-4 text-slate-300">
              {match.matched_preferred_skills.join(", ")}
            </p>
          </div>
        )}

        {match.missing_required_skills.length > 0 && (
          <div>
            <p className="mb-1 text-xs font-semibold text-amber-200">
              Required skills not found in profile
            </p>
            <p className="text-xs leading-4 text-slate-300">
              {match.missing_required_skills.join(", ")}
            </p>
          </div>
        )}

        {match.hard_constraints.length > 0 && (
          <div>
            <p className="mb-1 text-xs font-semibold text-rose-200">
              Potential hard constraints
            </p>
            <p className="text-xs leading-4 text-slate-300">
              {match.hard_constraints.join(" · ")}
            </p>
          </div>
        )}

        {match.concerns.length > 0 && (
          <div>
            <p className="mb-1 text-xs font-semibold text-amber-200">
              Things to check
            </p>
            <ul className="space-y-1">
              {match.concerns.map((concern, index) => (
                <li
                  key={`${index}-${concern}`}
                  className="text-xs leading-4 text-slate-400"
                >
                  {concern}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}

export function SearchableFilter({
  label,
  value,
  placeholder,
  options,
  allOptionLabel,
  onChange,
}: {
  label: string;
  value: string;
  placeholder: string;
  options: FilterOption[];
  allOptionLabel: string;
  onChange: (value: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const listId = useId();

  const normalizedValue = value.trim().toLocaleLowerCase();
  const exactOptionExists = options.some(
    (option) => option.value.toLocaleLowerCase() === normalizedValue,
  );

  // Typing narrows the list. But once a value is chosen (or the box is empty) show every option,
  // otherwise the list would only ever show the company that is already selected.
  const filteredOptions =
    !normalizedValue || exactOptionExists
      ? options
      : options.filter(
          (option) =>
            option.label.toLocaleLowerCase().includes(normalizedValue) ||
            option.value.toLocaleLowerCase().includes(normalizedValue),
        );

  return (
    <div className="relative min-w-0">
      <label className="sr-only">{label}</label>

      <div className="relative">
        <input
          className="field pr-9"
          value={value}
          placeholder={placeholder}
          autoComplete="off"
          aria-label={label}
          role="combobox"
          aria-autocomplete="list"
          aria-controls={listId}
          aria-expanded={open}
          onFocus={() => setOpen(true)}
          onBlur={() => {
            window.setTimeout(() => setOpen(false), 140);
          }}
          onChange={(event) => {
            onChange(event.target.value);
            setOpen(true);
          }}
        />

        <button
          type="button"
          className="absolute inset-y-0 right-0 grid w-9 place-items-center text-slate-500 hover:text-slate-200"
          aria-label={`Show ${label.toLowerCase()} options`}
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => setOpen((current) => !current)}
        >
          <ChevronDown size={15} />
        </button>
      </div>

      {open && (
        <div
          id={listId}
          role="listbox"
          className="absolute left-0 top-[calc(100%+6px)] z-50 max-h-64 w-full min-w-[240px] overflow-y-auto rounded-xl border border-slate-700 bg-surface p-1.5 shadow-2xl"
        >
          <button
            type="button"
            role="option"
            aria-selected={value === ""}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => {
              onChange("");
              setOpen(false);
            }}
            className={`flex w-full items-start justify-between gap-2 rounded-lg px-3 py-2.5 text-left text-xs transition ${
              value === ""
                ? "bg-blue-400/[0.1] text-blue-200"
                : "text-slate-300 hover:bg-white/[0.05]"
            }`}
          >
            <span>{allOptionLabel}</span>
            <span className="text-xs text-slate-500">Clear filter</span>
          </button>

          {filteredOptions.map((option) => (
            <button
              type="button"
              role="option"
              aria-selected={value === option.value}
              key={option.value}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => {
                onChange(option.value);
                setOpen(false);
              }}
              className={`flex w-full items-start justify-between gap-3 rounded-lg px-3 py-2.5 text-left transition ${
                value === option.value
                  ? "bg-blue-400/[0.1] text-blue-200"
                  : "text-slate-300 hover:bg-white/[0.05]"
              }`}
            >
              <span className="min-w-0 flex-1 truncate">
                {option.label}
              </span>
              {option.meta && (
                <span className="shrink-0 text-xs text-slate-500">
                  {option.meta}
                </span>
              )}
            </button>
          ))}

          {value.trim() && !exactOptionExists && (
            <button
              type="button"
              role="option"
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => setOpen(false)}
              className="mt-1 flex w-full items-center gap-2 rounded-lg border-t border-slate-700/60 px-3 py-2.5 text-left text-xs text-blue-200 hover:bg-white/[0.04]"
            >
              <Search size={12} />
              Use typed filter: “{value.trim()}”
            </button>
          )}

          {filteredOptions.length === 0 && !value.trim() && (
            <p className="px-3 py-3 text-xs text-slate-500">
              No options available yet.
            </p>
          )}
        </div>
      )}
    </div>
  );
}

export function Brand() {
  return (
    <div className="flex items-center gap-2.5">
      <span className="grid h-8 w-8 place-items-center rounded-lg bg-mint text-ink">
        <Navigation size={16} strokeWidth={2.25} fill="currentColor" aria-hidden="true" />
      </span>
      <span className="font-display text-xl font-bold text-slate-100" translate="no">JobPilot</span>
    </div>
  );
}

// The one heading every screen uses: a title, one plain sentence, and the screen's actions.
export function SectionHeading({
  title,
  description,
  right,
}: {
  title: string;
  description?: ReactNode;
  right?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
      <div className="min-w-0">
        <h1 className="font-display text-[26px] font-bold leading-8 text-slate-100">{title}</h1>
        {description && <p className="max-w-2xl text-[13px] leading-5 text-slate-500">{description}</p>}
      </div>
      {right}
    </div>
  );
}

export function MetricCard({
  label,
  value,
  caption,
}: {
  label: string;
  value: string | number;
  caption: string;
  icon?: LucideIcon;
  iconStyle?: string;
  delay?: number;
}) {
  return (
    <div className="panel rounded-2xl p-4">
      <p className="text-[13px] text-slate-400">{label}</p>
      <p className="mt-1.5 font-display text-[36px] font-bold leading-none tabular-nums text-slate-100">{value}</p>
      <p className="mt-1 text-xs text-slate-500">{caption}</p>
    </div>
  );
}

export function EmptyState({
  icon: Icon,
  title,
  message,
}: {
  icon: LucideIcon;
  title: string;
  message: string;
}) {
  return (
    <div className="flex min-h-44 flex-col items-center justify-center px-6 py-8 text-center">
      <div className="mb-3 grid h-12 w-12 place-items-center rounded-2xl bg-mint-soft text-emerald-300">
        <Icon size={21} aria-hidden="true" />
      </div>
      <p className="text-sm font-medium text-slate-200">{title}</p>
      <p className="mt-1.5 max-w-sm text-xs leading-5 text-slate-500">
        {message}
      </p>
    </div>
  );
}

export function CompensationBadge({ compensation, expected }: { compensation?: JobCompensation; expected?: ExpectedPay | null }) {
  if (!compensation) return null;
  if (compensation.min_lpa === null && expected) {
    return (
      <a
        href={expected.source}
        target="_blank"
        rel="noreferrer"
        className="inline-flex rounded-full border border-slate-700 bg-slate-800/50 px-2 py-1 text-xs text-slate-300 hover:underline"
        title={`Not from this posting. Self-reported total pay at this company for about 1–2 years' experience, checked ${expected.checked}. Open the source.`}
      >
        {payText(compensation, expected)}
      </a>
    );
  }
  const formatRange = () => {
    if (compensation.min_lpa === null || compensation.max_lpa === null) return "Pay not disclosed";
    if (compensation.min_lpa === compensation.max_lpa) return `₹${compensation.min_lpa} LPA`;
    return `₹${compensation.min_lpa}–${compensation.max_lpa} LPA`;
  };
  const label = compensation.status === "target_30_plus"
    ? `₹30+ LPA listed · ${formatRange()}`
    : compensation.status === "target_25_plus"
      ? `₹25+ LPA listed · ${formatRange()}`
      : compensation.status === "target_possible"
        ? `Range overlaps ₹25+ · ${formatRange()}`
        : compensation.status === "below_target"
          ? `Below ₹${compensation.target_floor_lpa}+ target`
          : "Pay not known";
  const tone = compensation.status === "target_30_plus"
    ? "border-emerald-400/25 bg-emerald-400/[0.09] text-emerald-200"
    : compensation.status === "target_25_plus"
      ? "border-emerald-400/15 bg-emerald-400/[0.04] text-emerald-100"
      : compensation.status === "target_possible"
        ? "border-amber-300/20 bg-amber-300/[0.06] text-amber-100"
        : "border-slate-700 bg-slate-800/50 text-slate-400";
  return <span className={`inline-flex rounded-full border px-2 py-1 text-xs ${tone}`}>{label}</span>;
}
