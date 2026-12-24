// Two small single-series charts: one hue, rounded data ends, the value readable on hover and focus.
import { useState } from "react";
import { cn } from "../lib/cn";

export interface Bar {
  label: string;
  value: number;
}

export function StageBars({ bars, onSelect }: { bars: Bar[]; onSelect?: () => void }) {
  const most = Math.max(1, ...bars.map((bar) => bar.value));
  return (
    <ul className="space-y-3">
      {bars.map((bar) => (
        <li key={bar.label}>
          <button type="button" onClick={onSelect} className="group block w-full text-left">
            <span className="flex items-baseline justify-between gap-3 text-[13px]">
              <span className="font-medium text-slate-300">{bar.label}</span>
              <span className="font-display text-lg font-bold tabular-nums leading-none text-slate-100">{bar.value}</span>
            </span>
            <span className="mt-1.5 block h-2.5 rounded-r-[4px] bg-slate-900" aria-hidden="true">
              <span className="block h-full rounded-r-[4px] bg-bar transition-opacity group-hover:opacity-75" style={{ width: `${(bar.value / most) * 100}%` }} />
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

export function Columns({ bars, unit, describe }: { bars: Bar[]; unit: string; describe: (bar: Bar) => string }) {
  const [active, setActive] = useState<number | null>(null);
  const most = Math.max(1, ...bars.map((bar) => bar.value));
  return (
    <div>
      <p className="min-h-5 text-xs text-slate-500" aria-live="polite">
        {active === null ? `${bars.reduce((sum, bar) => sum + bar.value, 0)} ${unit} in ${bars.length} weeks` : describe(bars[active])}
      </p>
      <ul className="mt-2 flex h-32 items-stretch gap-0.5 border-b border-slate-700">
        {bars.map((bar, index) => (
          <li key={bar.label} className="flex min-w-0 flex-1">
            <button
              type="button"
              className="flex w-full flex-col items-center justify-end"
              aria-label={describe(bar)}
              onMouseEnter={() => setActive(index)}
              onMouseLeave={() => setActive(null)}
              onFocus={() => setActive(index)}
              onBlur={() => setActive(null)}
            >
              {bar.value > 0 && <span className="mb-1 text-xs font-semibold tabular-nums text-slate-200">{bar.value}</span>}
              <span
                aria-hidden="true"
                className={cn("block w-full max-w-7 rounded-t-[4px] bg-bar transition-opacity", active !== null && active !== index && "opacity-40")}
                style={{ height: bar.value ? `${(bar.value / most) * 78}%` : 2 }}
              />
            </button>
          </li>
        ))}
      </ul>
      <ul className="mt-1.5 flex gap-0.5" aria-hidden="true">
        {bars.map((bar, index) => (
          <li key={bar.label} className="flex min-w-0 flex-1 justify-center whitespace-nowrap text-xs text-slate-500">
            {index % 2 === bars.length % 2 ? "" : bar.label}
          </li>
        ))}
      </ul>
    </div>
  );
}
