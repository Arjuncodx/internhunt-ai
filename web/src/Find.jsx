import { useEffect, useMemo, useState } from "react";
import { RotateCcw, Search, SlidersHorizontal } from "lucide-react";
import { LS } from "./store.js";
import { newFirst } from "./ui.jsx";
import { JobRow, daysOld, isRemote, stage } from "./jobui.jsx";

// ================================================================ Find jobs: one list, every filter you need, remembered
const CITY = { bangalore: "Bengaluru", bengaluru: "Bengaluru", chennai: "Chennai", hyderabad: "Hyderabad", secunderabad: "Hyderabad",
  kochi: "Kochi", cochin: "Kochi", ernakulam: "Kochi", coimbatore: "Coimbatore", madurai: "Madurai", trivandrum: "Thiruvananthapuram",
  thiruvananthapuram: "Thiruvananthapuram", mysore: "Mysuru", mysuru: "Mysuru", mangalore: "Mangaluru", mangaluru: "Mangaluru",
  trichy: "Tiruchirappalli", tiruchirappalli: "Tiruchirappalli", visakhapatnam: "Visakhapatnam", vizag: "Visakhapatnam", puducherry: "Puducherry" };
export const cityOf = (r) => {
  if (isRemote(r)) return "Remote";
  const l = (r.location || "").toLowerCase();
  for (const [k, v] of Object.entries(CITY)) if (l.includes(k)) return v;
  return "Other";
};
const sourceGroup = (o) => (/post$/i.test(o) ? "Hiring posts" : /alert$/i.test(o) ? "Job-alert emails" : o || "Other");

const DEFAULTS = { kind: "internship", text: "", city: "any", pay: "any", dur: "any", how: "any", age: "any", source: "any",
  hideUnpaid: false, minMatch: 0, sort: "match" };
const PAY = [["any", "Any stipend"], ["paid", "Paid only"], ["5000", "₹5,000+ / month"], ["10000", "₹10,000+ / month"], ["20000", "₹20,000+ / month"]];
const DUR = [["any", "Any duration"], ["2", "Up to 2 months"], ["3", "Up to 3 months"], ["6", "Up to 6 months"], ["6+", "6 months or more"], ["known", "Duration stated"]];
const HOW = [["any", "Any way to apply"], ["email", "HR email given"], ["site", "Their website / portal"], ["form", "Google Form / form link"]];
const AGE = [["any", "Last 30 days"], ["1", "Last 24 hours"], ["3", "Last 3 days"], ["7", "Last 7 days"]];
const SORT = [["match", "Best match"], ["new", "Newest first"], ["pay", "Highest stipend"], ["short", "Shortest duration"]];

function Sel({ value, set, opts, label }) {
  return (
    <label className="flex flex-col gap-1">
      <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">{label}</span>
      <select className={`input !py-2 ${value !== opts[0][0] ? "!border-brand-400 !bg-brand-50/60 font-medium" : ""}`} value={value} onChange={(e) => set(e.target.value)}>
        {opts.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
      </select>
    </label>
  );
}

export default function Find({ jobs, act, opened, initialKind }) {
  const [f, setF] = useState(() => ({ ...DEFAULTS, ...LS.get("is_find", {}), ...(initialKind ? { kind: initialKind } : {}) }));
  const [show, setShow] = useState(40);
  const [more, setMore] = useState(false);
  useEffect(() => { LS.set("is_find", f); setShow(40); }, [f]);
  const set = (k) => (v) => setF((p) => ({ ...p, [k]: v }));

  const all = useMemo(() => (jobs || []).filter((r) => stage(r, opened[r.id]) !== "applied"), [jobs, opened]);
  const cities = useMemo(() => {
    const m = {};
    all.forEach((r) => { const c = cityOf(r); m[c] = (m[c] || 0) + 1; });
    return Object.entries(m).sort((a, b) => (a[0] === "Remote" ? -1 : b[0] === "Remote" ? 1 : b[1] - a[1]));
  }, [all]);
  const sources = useMemo(() => {
    const m = {};
    all.forEach((r) => { const s = sourceGroup(r.origin); m[s] = (m[s] || 0) + 1; });
    return Object.entries(m).sort((a, b) => b[1] - a[1]);
  }, [all]);

  const pass = (r, skipKind) => {
    const t = f.text.trim().toLowerCase();
    if (!skipKind && f.kind !== "all" && (f.kind === "internship" ? r.kind !== "internship" : r.kind === "internship")) return false;
    if (t && !`${r.title} ${r.company} ${r.location} ${r.summary || ""}`.toLowerCase().includes(t)) return false;
    if (f.city !== "any" && cityOf(r) !== f.city) return false;
    if (f.hideUnpaid && r.unpaid) return false;
    if (f.pay === "paid" && (r.unpaid || !r.stipend)) return false;
    if (/^\d+$/.test(f.pay) && !((r.stipend_month || 0) >= +f.pay)) return false;
    if (f.dur === "known" && !r.months) return false;
    if (f.dur === "6+" && !(r.months >= 6)) return false;
    if (/^\d$/.test(f.dur) && !(r.months && r.months <= +f.dur)) return false;
    if (f.how !== "any" && r.how !== f.how) return false;
    if (f.age !== "any" && daysOld(r) > +f.age) return false;
    if (f.source !== "any" && sourceGroup(r.origin) !== f.source) return false;
    if ((r.score ?? 0) < f.minMatch) return false;
    return true;
  };
  const list = useMemo(() => {
    const l = all.filter((r) => pass(r));
    const when = (r) => new Date(r.posted_at || r.found_at || 0).getTime();
    const by = {
      match: (a, b) => (a.est - b.est) || (b.score ?? 0) - (a.score ?? 0),
      new: (a, b) => when(b) - when(a),
      pay: (a, b) => (b.stipend_month ?? -1) - (a.stipend_month ?? -1),
      short: (a, b) => (a.months ?? 99) - (b.months ?? 99),
    }[f.sort];
    const cmp = f.sort === "new" ? by : newFirst(by);  // new companies first (except Newest first)
    // jobs you opened with Apply go to the end until they're applied (or you press "Not yet")
    return l.sort((a, b) => (!!a.co_applied) - (!!b.co_applied) || (!!opened[a.id]) - (!!opened[b.id]) || cmp(a, b));  // company already applied to: last
  }, [all, f, opened]); // eslint-disable-line react-hooks/exhaustive-deps
  const kindCount = (k) => all.filter((r) => pass(r, true) && (k === "all" || (k === "internship" ? r.kind === "internship" : r.kind !== "internship"))).length;
  const changed = Object.entries(DEFAULTS).filter(([k, v]) => k !== "kind" && k !== "sort" && f[k] !== v).length;

  if (!jobs) return <div className="py-20 text-center text-sm text-slate-400">Loading…</div>;
  return (
    <div className="fade">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight">Find jobs</h1>
          <p className="mt-1 max-w-2xl text-slate-500">Everything found for you from Internshala, LinkedIn, Indeed, Naukri, Glassdoor, Unstop, startup sites and “we are hiring” posts. Fake, pay-to-join, old and far-away ones are already removed. Your filters are remembered.</p>
        </div>
      </div>

      <div className="card sticky top-2 z-20 mb-5 p-4">
        <div className="flex flex-wrap items-center gap-3">
          <div className="inline-flex rounded-xl bg-slate-100 p-1">
            {[["internship", "Internships"], ["fresher", "Fresher jobs"], ["all", "All"]].map(([k, l]) => (
              <button key={k} onClick={() => set("kind")(k)} className={`rounded-lg px-3 py-1.5 text-sm transition ${f.kind === k ? "bg-white font-semibold text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900"}`}>
                {l} <span className="ml-0.5 text-xs tabular-nums text-slate-400">{kindCount(k)}</span>
              </button>
            ))}
          </div>
          <div className="relative min-w-52 flex-1">
            <Search className="absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input className="input !py-2 !pl-10" placeholder="Search role, company, skill or city" value={f.text} onChange={(e) => set("text")(e.target.value)} />
          </div>
          <button className="btn-ghost lg:hidden" onClick={() => setMore(!more)}><SlidersHorizontal className="h-4 w-4" /> Filters{changed ? ` (${changed})` : ""}</button>
        </div>
        <div className={`${more ? "grid" : "hidden"} mt-3 grid-cols-2 gap-3 lg:grid lg:grid-cols-6`}>
          <Sel label="Where" value={f.city} set={set("city")} opts={[["any", "Anywhere"], ...cities.map(([c, n]) => [c, `${c} (${n})`])]} />
          <Sel label="Stipend" value={f.pay} set={set("pay")} opts={PAY} />
          <Sel label="Duration" value={f.dur} set={set("dur")} opts={DUR} />
          <Sel label="How to apply" value={f.how} set={set("how")} opts={HOW} />
          <Sel label="Posted" value={f.age} set={set("age")} opts={AGE} />
          <Sel label="Found on" value={f.source} set={set("source")} opts={[["any", "Every source"], ...sources.map(([s, n]) => [s, `${s} (${n})`])]} />
        </div>
        <div className={`${more ? "flex" : "hidden"} mt-3 flex-wrap items-center gap-x-5 gap-y-2 text-sm lg:flex`}>
          <label className="flex cursor-pointer items-center gap-2 text-slate-600"><input type="checkbox" className="check" checked={f.hideUnpaid} onChange={(e) => set("hideUnpaid")(e.target.checked)} /> Hide unpaid</label>
          <label className="flex items-center gap-2 text-slate-600">Match at least
            <select className="input !w-auto !py-1" value={f.minMatch} onChange={(e) => set("minMatch")(+e.target.value)}>
              {[0, 50, 60, 70, 80].map((v) => <option key={v} value={v}>{v ? `${v}%` : "any"}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-2 text-slate-600">Sort
            <select className="input !w-auto !py-1" value={f.sort} onChange={(e) => set("sort")(e.target.value)}>{SORT.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          </label>
          <span className="ml-auto text-slate-500"><b className="text-slate-900">{list.length}</b> result{list.length === 1 ? "" : "s"}</span>
          {changed > 0 && <button className="btn-link" onClick={() => setF({ ...DEFAULTS, kind: f.kind, sort: f.sort })}><RotateCcw className="h-3.5 w-3.5" /> Clear filters</button>}
        </div>
      </div>

      {list.length ? (
        <div className="card divide-y divide-slate-100 overflow-hidden">{list.slice(0, show).map((r) => <JobRow key={r.id} r={r} act={act} opened={opened[r.id]} />)}</div>
      ) : (
        <div className="card px-6 py-14 text-center text-slate-500">Nothing matches these filters. <button className="btn-link !inline" onClick={() => setF({ ...DEFAULTS, kind: f.kind })}>Clear filters</button></div>
      )}
      {list.length > show && <button className="btn-ghost mt-4 w-full" onClick={() => setShow(show + 40)}>Show more ({list.length - show} left)</button>}
      <p className="mt-4 text-center text-xs text-slate-400">“~” before a match % means the AI hasn't checked that job yet (estimated from keywords). It is checked within a few hours.</p>
    </div>
  );
}
