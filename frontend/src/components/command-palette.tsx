// Ctrl+K: jump to any screen or tracked application, or search the job list, without the mouse.
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CornerDownLeft, Search, type LucideIcon } from "lucide-react";
import { cn } from "../lib/cn";

export interface Command {
  id: string;
  group: string;
  label: string;
  hint?: string;
  icon: LucideIcon;
  run: () => void;
}

export function CommandPalette({ open, onClose, commands, onSearchJobs }: { open: boolean; onClose: () => void; commands: Command[]; onSearchJobs: (query: string) => void }) {
  if (!open) return null;
  return createPortal(<Palette onClose={onClose} commands={commands} onSearchJobs={onSearchJobs} />, document.body);
}

function Palette({ onClose, commands, onSearchJobs }: { onClose: () => void; commands: Command[]; onSearchJobs: (query: string) => void }) {
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const list = useRef<HTMLUListElement>(null);

  const results = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    const found = commands.filter((command) => words.every((word) => `${command.label} ${command.hint ?? ""} ${command.group}`.toLowerCase().includes(word)));
    if (query.trim()) {
      found.push({ id: "search", group: "Jobs", label: `Search jobs for “${query.trim()}”`, icon: Search, run: () => onSearchJobs(query.trim()) });
    }
    return found;
  }, [commands, query, onSearchJobs]);

  const active = Math.min(index, Math.max(results.length - 1, 0));

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    return () => before?.focus?.();
  }, []);
  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const choose = (command: Command | undefined) => {
    if (!command) return;
    onClose();
    command.run();
  };

  return (
    <div className="fixed inset-0 z-[60] flex items-start justify-center px-4 pt-[14vh]">
      <div className="absolute inset-0 bg-black/40" onClick={onClose} />
      <div role="dialog" aria-modal="true" aria-label="Command menu" className="relative w-full max-w-xl overflow-hidden rounded-2xl border border-white/10 bg-surface shadow-2xl">
        <div className="flex items-center gap-2.5 border-b-2 border-white/10 px-4 focus-within:border-bar">
          <Search size={16} className="shrink-0 text-slate-500" />
          <input
            autoFocus
            className="h-12 w-full bg-transparent text-sm text-slate-100 outline-none placeholder:text-slate-600"
            placeholder="Go to a screen, open an application, or search jobs"
            aria-label="Command menu search"
            role="combobox"
            aria-expanded="true"
            aria-controls="command-results"
            aria-activedescendant={results[active] ? `command-${results[active].id}` : undefined}
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setIndex(0);
            }}
            onKeyDown={(event) => {
              if (event.key === "Escape") onClose();
              else if (event.key === "ArrowDown") {
                event.preventDefault();
                setIndex(results.length ? (active + 1) % results.length : 0);
              } else if (event.key === "ArrowUp") {
                event.preventDefault();
                setIndex(results.length ? (active - 1 + results.length) % results.length : 0);
              } else if (event.key === "Enter") {
                event.preventDefault();
                choose(results[active]);
              } else if (event.key === "Tab") event.preventDefault();
            }}
          />
          <span className="kbd">Esc</span>
        </div>
        <ul id="command-results" role="listbox" ref={list} className="max-h-[50vh] overflow-y-auto p-1.5">
          {results.length === 0 && <li className="px-3 py-6 text-center text-[13px] text-slate-500">Nothing matches.</li>}
          {results.map((command, position) => {
            const Icon = command.icon;
            const heading = position === 0 || results[position - 1].group !== command.group;
            return (
              <li key={command.id} role="presentation">
                {heading && <p className="px-2.5 pb-1 pt-2 text-xs text-slate-500">{command.group}</p>}
                <div
                  id={`command-${command.id}`}
                  role="option"
                  aria-selected={position === active}
                  onMouseMove={() => setIndex(position)}
                  onClick={() => choose(command)}
                  className={cn("flex cursor-pointer items-center gap-3 rounded-lg px-2.5 py-2 text-[13px]", position === active ? "bg-mint-soft text-slate-100" : "text-slate-300")}
                >
                  <Icon size={15} className="shrink-0 text-slate-500" />
                  <span className="min-w-0 flex-1 truncate">{command.label}</span>
                  {command.hint && <span className="truncate text-xs text-slate-500">{command.hint}</span>}
                  {position === active && <CornerDownLeft size={13} className="shrink-0 text-slate-500" />}
                </div>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
