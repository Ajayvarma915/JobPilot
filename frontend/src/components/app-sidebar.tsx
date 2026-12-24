// The navigation, in the style of Aceternity UI's sidebar: one quiet list with a highlight that slides.
import { useId } from "react";
import { motion } from "motion/react";
import { Search } from "lucide-react";
import { cn } from "../lib/cn";
import { NAV_ITEMS } from "../nav";
import { type ApiStatus, type Screen } from "../types";
import { Brand } from "../components";

export function SidebarContent({
  screen,
  onNavigate,
  onSearch,
  badges,
  apiStatus,
  showBrand = true,
}: {
  screen: Screen;
  onNavigate: (screen: Screen) => void;
  onSearch: () => void;
  badges: Partial<Record<Screen, number>>;
  apiStatus: ApiStatus;
  showBrand?: boolean;
}) {
  const id = useId();
  const groups = [
    { key: "main", title: "" },
    { key: "more", title: "Tools" },
  ] as const;

  return (
    <div className="flex h-full flex-col">
      {showBrand && (
        <div className="px-2 pb-4">
          <Brand />
        </div>
      )}
      <button type="button" onClick={onSearch} className="flex items-center gap-2 rounded-lg border border-white/10 bg-white/[0.06] px-3.5 py-2 text-[13px] text-slate-400 hover:border-white/25 hover:text-slate-100">
        <Search size={14} />
        <span className="flex-1 text-left">Search</span>
        <span className="kbd">Ctrl K</span>
      </button>

      <nav className="mt-3 min-h-0 flex-1 overflow-y-auto" aria-label="Main">
        {groups.map((group) => (
          <div key={group.key} className="mb-3">
            {group.title && <p className="px-2.5 pb-1 pt-2 text-xs text-slate-600">{group.title}</p>}
            {NAV_ITEMS.filter((item) => item.group === group.key).map((item) => {
              const Icon = item.icon;
              const active = screen === item.id;
              const badge = badges[item.id];
              return (
                <button
                  key={item.id}
                  type="button"
                  aria-current={active ? "page" : undefined}
                  title={item.description}
                  onClick={() => onNavigate(item.id)}
                  className={cn("relative flex w-full items-center gap-2.5 rounded-full px-3.5 py-2 text-left text-[13px] font-semibold transition-colors", active ? "text-ink" : "text-slate-300 hover:bg-white/[0.07] hover:text-white")}
                >
                  {active && <motion.span layoutId={id} className="absolute inset-0 rounded-full bg-mint" transition={{ type: "spring", bounce: 0.1, duration: 0.3 }} />}
                  <Icon size={15} className={cn("relative shrink-0", active ? "text-ink" : "text-slate-500")} />
                  <span className="relative flex-1 truncate">{item.label}</span>
                  {badge ? <span className={cn("relative rounded-full px-1.5 text-[12px] tabular-nums leading-[18px]", active ? "bg-ink text-[#fff]" : "bg-white/10 text-slate-200")}>{badge}</span> : null}
                </button>
              );
            })}
          </div>
        ))}
      </nav>

      <div className="border-t border-white/[0.07] px-2 pt-3">
        <p className="flex items-center gap-2 text-xs text-slate-500">
          <span className={cn("h-1.5 w-1.5 rounded-full", apiStatus === "connected" ? "bg-emerald-400" : apiStatus === "checking" ? "bg-amber-300" : "bg-rose-400")} />
          {apiStatus === "connected" ? "Running on this computer" : apiStatus === "checking" ? "Connecting" : "Not connected"}
        </p>
        <p className="mt-1.5 text-xs text-slate-600">Nothing is sent without you.</p>
      </div>
    </div>
  );
}
