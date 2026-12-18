import { useCallback, useEffect, useState } from "react";
import { LoaderCircle, MailQuestion } from "lucide-react";
import { apiRequest, errorText } from "../lib";

interface Suggestion {
  id: number;
  company_guess: string;
  title_guess: string;
  subject: string;
  sender: string;
  received_at: string | null;
  already_tracked_titles?: string[];
  already_tracked?: Array<{ application_id: number; title: string; status: string }>;
  status: "pending" | "added" | "dismissed";
  job_code?: string;
  added_automatically?: number;
}

// Application confirmations found in your mail for jobs you were not tracking (LinkedIn, a company site, a
// referral). Clear ones are added automatically and listed here; unclear ones wait for you to press Add.
export function EmailSuggestions({ onAdded, refreshKey = 0 }: { onAdded?: () => void; refreshKey?: number }) {
  const [items, setItems] = useState<Suggestion[] | null>(null);
  const [edits, setEdits] = useState<Record<number, { company: string; title: string }>>({});
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const reload = useCallback(() => setReloadToken((value) => value + 1), []);

  useEffect(() => {
    let cancelled = false;
    apiRequest<{ items: Suggestion[] }>("/api/email/suggestions?review_status=all")
      .then((result) => {
        if (!cancelled) setItems(result.items);
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(errorText(caught));
      });
    return () => {
      cancelled = true;
    };
  }, [reloadToken, refreshKey]);

  const value = (item: Suggestion) => edits[item.id] ?? { company: item.company_guess, title: item.title_guess };
  const change = (item: Suggestion, patch: Partial<{ company: string; title: string }>) =>
    setEdits((current) => ({ ...current, [item.id]: { ...value(item), ...patch } }));

  const link = (item: Suggestion, applicationId: number) => {
    setBusyId(item.id);
    setError(null);
    apiRequest(`/api/email/suggestions/${item.id}/link`, { method: "POST", body: JSON.stringify({ application_id: applicationId }) })
      .then(() => {
        reload();
        onAdded?.();
      })
      .catch((caught: unknown) => setError(errorText(caught)))
      .finally(() => setBusyId(null));
  };

  const act = (item: Suggestion, path: "add" | "dismiss") => {
    setBusyId(item.id);
    setError(null);
    const body = path === "add" ? JSON.stringify(value(item)) : undefined;
    apiRequest(`/api/email/suggestions/${item.id}/${path}`, { method: "POST", body })
      .then(() => {
        reload();
        if (path === "add") onAdded?.();
      })
      .catch((caught: unknown) => setError(errorText(caught)))
      .finally(() => setBusyId(null));
  };

  const waiting = (items ?? []).filter((item) => item.status === "pending");
  const automatic = (items ?? []).filter((item) => item.status === "added" && item.added_automatically).slice(0, 15);
  if (waiting.length === 0 && automatic.length === 0) {
    return error ? <p className="text-xs text-rose-300">{error}</p> : null;
  }

  const addedList = automatic.length > 0 && (
    <section className="panel rounded-2xl border border-emerald-300/20 p-4 sm:p-5">
      <h3 className="text-sm font-semibold text-slate-100">Tracked automatically from your email</h3>
      <p className="mt-1 text-[11px] text-slate-400">
        Confirmations that named the company and the role. If one is wrong, remove it on the Applications screen.
      </p>
      <ul className="mt-3 space-y-2">
        {automatic.map((item) => (
          <li key={item.id} className="rounded-xl border border-slate-700/60 bg-slate-900/40 p-3 text-[11px]">
            <p className="text-slate-200">
              {[item.company_guess, item.title_guess].filter(Boolean).join(" · ")}
              {item.job_code ? <span className="text-slate-400"> · Job ID {item.job_code}</span> : null}
            </p>
            <p className="mt-1 text-slate-500">
              {item.subject}
              {item.received_at ? ` · ${new Date(item.received_at).toLocaleDateString()}` : ""}
            </p>
          </li>
        ))}
      </ul>
    </section>
  );

  if (waiting.length === 0) {
    return <>{addedList}</>;
  }

  return (
    <>
      {addedList}
    <section className="panel rounded-2xl border border-sky-300/20 p-4 sm:p-5">
      <div className="flex items-start gap-3">
        <MailQuestion size={18} className="mt-0.5 shrink-0 text-sky-300" />
        <div>
          <h3 className="text-sm font-semibold text-slate-100">Applications found in your email that you are not tracking</h3>
          <p className="mt-1 text-[11px] text-slate-400">
            These confirmation emails did not name the company or the role clearly enough to add on their own. Check both, then add them as Applied.
          </p>
        </div>
      </div>
      <ul className="mt-3 space-y-3">
        {waiting.map((item) => (
          <li key={item.id} className="rounded-xl border border-slate-700/60 bg-slate-900/40 p-3">
            <p className="text-[11px] text-slate-500">
              {item.subject}
              {item.received_at ? ` · ${new Date(item.received_at).toLocaleDateString()}` : ""}
              {item.job_code ? ` · Job ID ${item.job_code}` : ""}
            </p>
            {(item.already_tracked?.length ?? 0) > 0 && (
              <div className="mt-2 rounded-lg border border-amber-300/20 bg-amber-300/[0.05] p-2.5">
                <p className="text-[11px] text-amber-100">You already track a job at this company. Is this email about it?</p>
                <div className="mt-2 flex flex-wrap gap-2">
                  {item.already_tracked?.map((tracked) => (
                    <button
                      key={tracked.application_id}
                      className="secondary-button !px-3 !py-1.5 text-[11px]"
                      disabled={busyId === item.id}
                      onClick={() => link(item, tracked.application_id)}
                    >
                      Yes, it is {tracked.title}
                    </button>
                  ))}
                </div>
              </div>
            )}
            <div className="mt-2 grid gap-2 sm:grid-cols-2">
              <input className="field" aria-label="Company" placeholder="Company" value={value(item).company} onChange={(event) => change(item, { company: event.target.value })} />
              <input className="field" aria-label="Role" placeholder="Role" value={value(item).title} onChange={(event) => change(item, { title: event.target.value })} />
            </div>
            <div className="mt-2 flex gap-2">
              <button
                className="primary-button !px-3 !py-2"
                disabled={busyId === item.id || !value(item).company.trim() || !value(item).title.trim()}
                onClick={() => act(item, "add")}
              >
                {busyId === item.id ? <LoaderCircle size={13} className="loading-ring" /> : null}
                Add to tracker as Applied
              </button>
              <button className="secondary-button !px-3 !py-2" disabled={busyId === item.id} onClick={() => act(item, "dismiss")}>
                Not mine
              </button>
            </div>
          </li>
        ))}
      </ul>
      {error && <p className="mt-2 text-[11px] text-rose-300">{error}</p>}
    </section>
    </>
  );
}
