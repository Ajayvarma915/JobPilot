// Animated tabs in the style of Aceternity UI: one highlight slides to the selected tab.
import { useId } from "react";
import { motion } from "motion/react";
import { cn } from "../../lib/cn";

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
  className,
}: {
  value: T;
  options: Array<{ value: T; label: string; count?: number }>;
  onChange: (value: T) => void;
  label: string;
  className?: string;
}) {
  const id = useId();
  return (
    <div role="tablist" aria-label={label} className={cn("inline-flex max-w-full gap-0.5 overflow-x-auto rounded-full border border-white/10 bg-surface p-1", className)}>
      {options.map((option) => {
        const active = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(option.value)}
            className={cn("relative whitespace-nowrap rounded-full px-4 py-1.5 text-[13px] font-semibold transition-colors", active ? "text-[#fff]" : "text-slate-400 hover:text-slate-100")}
          >
            {active && <motion.span layoutId={id} className="absolute inset-0 rounded-full bg-ink" transition={{ type: "spring", bounce: 0.15, duration: 0.35 }} />}
            <span className="relative">
              {option.label}
              {option.count !== undefined && <span className="ml-1.5 tabular-nums opacity-70">{option.count}</span>}
            </span>
          </button>
        );
      })}
    </div>
  );
}
