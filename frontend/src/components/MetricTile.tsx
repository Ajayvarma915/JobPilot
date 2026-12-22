import { useEffect, useState } from "react";
import { animate, useReducedMotion } from "motion/react";

// A number that counts up once when it appears (and just shows the value for people who prefer less motion).
function CountUp({ value }: { value: number }) {
  const reduce = useReducedMotion();
  const [shown, setShown] = useState(0);
  useEffect(() => {
    if (reduce) return;
    const controls = animate(0, value, { duration: 0.8, ease: "easeOut", onUpdate: (latest) => setShown(Math.round(latest)) });
    return () => controls.stop();
  }, [value, reduce]);
  return <>{reduce ? value : shown}</>;
}

export function MetricTile({ label, value, suffix = "", hint }: { label: string; value: number | null; suffix?: string; hint: string }) {
  return (
    <div className="panel group relative overflow-hidden rounded-2xl p-4 transition-colors hover:border-blue-300/30">
      <div className="pointer-events-none absolute -right-8 -top-8 h-24 w-24 rounded-full bg-blue-400/10 blur-2xl transition-opacity group-hover:opacity-100" aria-hidden="true" />
      <p className="text-xs font-medium text-slate-400">{label}</p>
      <p className="mt-1 text-3xl font-semibold tabular-nums tracking-tight text-white">
        {value === null ? "—" : <CountUp value={value} />}
        {value !== null && suffix}
      </p>
      <p className="mt-1 text-xs text-slate-500">{hint}</p>
    </div>
  );
}
