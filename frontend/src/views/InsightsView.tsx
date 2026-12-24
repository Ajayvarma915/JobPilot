import { useEffect, useState } from "react";
import { LoaderCircle, RefreshCw } from "lucide-react";
import { API_BASE } from "../config";
import { SectionHeading } from "../components";
import { CompanyTile } from "../components/ui/company-tile";
import { errorText } from "../lib";
import { formatDay, sentence } from "../lib/format";

interface Funnel {
  counts: Record<string, number>;
  rates: Record<string, number | null> | null;
  rates_hidden_reason: string | null;
  min_applied_for_rates: number;
  by_company: Array<{ company: string; applied: number; responded: number; interviews: number; offers: number }>;
  by_source: Array<{ source: string; applied: number; responded: number }>;
  upcoming_follow_ups: Array<{
    application_id: number;
    title: string;
    company: string;
    status: string;
    follow_up_date: string;
    next_action: string | null;
    overdue: boolean;
  }>;
  note?: string;
}

const STAGES: Array<{ key: string; label: string; caption: string }> = [
  { key: "tracked", label: "Tracked", caption: "Jobs in your pipeline" },
  { key: "applied", label: "Applied", caption: "Submissions you confirmed" },
  { key: "responded", label: "Responses", caption: "Assessment, interview, offer or rejection" },
  { key: "interviews", label: "Interviews", caption: "Reached an interview" },
  { key: "offers", label: "Offers", caption: "Reached an offer" },
  { key: "rejections", label: "Rejections", caption: "Told no" },
];

export function InsightsView() {
  const [data, setData] = useState<Funnel | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    let cancelled = false;
    fetch(`${API_BASE}/api/analytics/funnel`)
      .then((response) => {
        if (!response.ok) throw new Error(`Analytics request failed (${response.status}).`);
        return response.json() as Promise<Funnel>;
      })
      .then((payload) => {
        if (!cancelled) {
          setData(payload);
          setError(null);
        }
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(errorText(caught));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [reloadToken]);

  const refresh = () => {
    setLoading(true);
    setReloadToken((value) => value + 1);
  };

  return (
    <div className="space-y-4">
      <SectionHeading
        title="Progress"
        description="Counted from your tracked applications. Percentages stay hidden until there are enough to mean something."
        right={
          <button type="button" onClick={refresh} disabled={loading} className="secondary-button">
            {loading ? <LoaderCircle className="loading-ring h-3.5 w-3.5" /> : <RefreshCw size={14} />}
            Refresh
          </button>
        }
      />
      {error && <p role="alert" className="text-sm text-rose-300">{error} Start the backend and press Refresh.</p>}

      {!data && !error && (
        <p className="flex items-center text-sm text-slate-400">
          <LoaderCircle className="loading-ring mr-2 h-4 w-4" /> Loading…
        </p>
      )}

      {data && (
        <>
          <div className="grid gap-4 lg:grid-cols-12">
            <section className="panel rounded-2xl p-5 lg:col-span-8" aria-label="From tracked to offer">
              <h2 className="section-title">From tracked to offer</h2>
              <ol className="mt-4 space-y-3">
                {STAGES.filter((stage) => stage.key !== "rejections").map((stage) => {
                  const value = data.counts[stage.key] ?? 0;
                  const most = Math.max(1, data.counts.tracked ?? 0);
                  return (
                    <li key={stage.key} className="grid grid-cols-[96px_minmax(0,1fr)_40px] items-center gap-3" title={stage.caption}>
                      <span className="text-[13px] text-slate-300">{stage.label}</span>
                      <span className="h-5 rounded-r-[4px] bg-slate-900" aria-hidden="true">
                        <span className="block h-full rounded-r-[4px] bg-bar" style={{ width: `${(value / most) * 100}%` }} />
                      </span>
                      <span className="text-right font-display text-xl font-bold tabular-nums">{value}</span>
                    </li>
                  );
                })}
              </ol>
              <p className="mt-4 border-t border-slate-800 pt-3 text-[13px] text-slate-500">
                {data.counts.rejections ?? 0} rejected. A rejection still counts as a response.
              </p>
            </section>

            <section className="panel rounded-2xl p-5 lg:col-span-4" aria-label="Rates">
              <h2 className="section-title">Rates</h2>
              {data.rates ? (
                <dl className="mt-3 space-y-3">
                  {Object.entries(data.rates).map(([name, value]) => (
                    <div key={name} className="flex flex-col-reverse">
                      <dt className="text-[13px] capitalize text-slate-400">{name.replace(/_/g, " ")}</dt>
                      <dd className="font-display text-[32px] font-bold leading-none tabular-nums text-slate-100">{value === null ? "—" : `${value}%`}</dd>
                    </div>
                  ))}
                </dl>
              ) : (
                <>
                  <p className="mt-3 font-display text-[28px] font-bold leading-8 tabular-nums text-slate-100">
                    {data.counts.applied ?? 0}<span className="text-slate-500"> of {data.min_applied_for_rates} sent</span>
                  </p>
                  <div className="mt-2 h-2 rounded-r-[4px] bg-slate-900" aria-hidden="true">
                    <div className="h-full rounded-r-[4px] bg-bar" style={{ width: `${Math.min(100, ((data.counts.applied ?? 0) / data.min_applied_for_rates) * 100)}%` }} />
                  </div>
                  <p className="mt-2 text-[13px] leading-5 text-slate-300">{data.rates_hidden_reason}</p>
                </>
              )}
            </section>
          </div>

          <section className="panel rounded-2xl p-5">
            <h2 className="section-title">Upcoming follow-ups</h2>
            {data.upcoming_follow_ups.length === 0 ? (
              <p className="mt-2 text-[13px] text-slate-500">None scheduled. Set a follow-up date on an application and it appears here.</p>
            ) : (
              <ul className="mt-3 grid gap-2 text-xs text-slate-300">
                {data.upcoming_follow_ups.map((item) => (
                  <li key={item.application_id} className="flex flex-wrap justify-between gap-2 rounded-xl border border-slate-800/80 px-3 py-2">
                    <span>
                      <span className="font-medium text-slate-100">{item.title}</span> · {item.company} · {sentence(item.status)}
                      {item.next_action && <span className="text-slate-500"> — {item.next_action}</span>}
                    </span>
                    <span className={item.overdue ? "text-rose-300" : "text-slate-400"}>
                      {item.overdue ? "Overdue since " : "Due "}{formatDay(item.follow_up_date)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {data.by_company.length > 0 && (
            <section className="panel rounded-2xl p-5">
              <h2 className="section-title">By company</h2>
              <table className="mt-3 w-full border-collapse text-left text-xs text-slate-300">
                <thead>
                  <tr className="border-b border-slate-700/60 text-xs font-medium text-slate-500">
                    <th className="py-2 pr-3 font-semibold">Company</th>
                    <th className="py-2 pr-3 text-right font-semibold">Applied</th>
                    <th className="py-2 pr-3 text-right font-semibold">Responses</th>
                    <th className="py-2 pr-3 text-right font-semibold">Interviews</th>
                    <th className="py-2 text-right font-semibold">Offers</th>
                  </tr>
                </thead>
                <tbody>
                  {data.by_company.map((row) => (
                    <tr key={row.company} className="border-b border-slate-800/70">
                      <td className="py-2 pr-3 text-slate-100"><span className="flex items-center gap-2.5 font-semibold"><CompanyTile name={row.company} size={28} />{row.company}</span></td>
                      <td className="py-2 pr-3 text-right tabular-nums">{row.applied}</td>
                      <td className="py-2 pr-3 text-right tabular-nums">{row.responded}</td>
                      <td className="py-2 pr-3 text-right tabular-nums">{row.interviews}</td>
                      <td className="py-2 text-right tabular-nums">{row.offers}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}
        </>
      )}
    </div>
  );
}
