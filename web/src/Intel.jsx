import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Bars, Funnel, Modal } from "./ui.jsx";
import { appliedCos, marks } from "./store.js";
import {
  ArrowLeft, ArrowUpRight, Bell, Check, CheckCircle2, ChevronDown, FileUp, Globe, MapPin, Plus, Search, ShieldCheck, Undo2, X,
} from "lucide-react";

// ================================================================ Companies
// Data: /api/directory (companies + every open role, compact, with its rule-based match score),
// /api/openings/{id} (one role's full breakdown and description, loaded when opened), /api/candidate, /api/notifications.

const BAND = {
  Excellent: "bg-emerald-600 text-white",
  Strong: "bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/15",
  Potential: "bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-600/15",
  Low: "bg-slate-100 text-slate-500",
};
const PART = { skills: "Skills", role: "Role", experience: "Experience", location: "Location", education: "Education" };
const SIZE = { large: ["Large", "bg-indigo-50 text-indigo-700 ring-indigo-600/15"], mid: ["Mid-size", "bg-sky-50 text-sky-700 ring-sky-600/15"],
  small: ["Smaller", "bg-slate-100 text-slate-600 ring-slate-500/10"] };
const SizeTag = ({ c }) => c.size && SIZE[c.size] ? <span title={`Why: ${c.size_why}`} className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[11.5px] font-medium ring-1 ring-inset ${SIZE[c.size][1]}`}>{SIZE[c.size][0]}</span> : null;
const freshOk = (o) => o.exp_ok && (/fresher|0\s*-|entry|graduate|intern/i.test(`${o.exp} ${o.title} ${o.kind}`));
const SOUTH = /chennai|coimbatore|madurai|trichy|tiruchirappalli|salem|erode|tiruppur|vellore|hosur|bengaluru|bangalore|mysuru|mysore|mangaluru|mangalore|hubli|hyderabad|secunderabad|visakhapatnam|vijayawada|kochi|cochin|thiruvananthapuram|trivandrum|kozhikode|calicut|thrissur|puducherry|tamil nadu|karnataka|kerala|telangana|andhra/i;
const REGION = { south: "South India", india: "Rest of India" };
const BOARD = { page: "their careers page", keka: "Keka", zoho: "Zoho Recruit", zohocom: "Zoho Recruit", freshteam: "Freshteam",
  greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby", workable: "Workable", recruitee: "Recruitee", breezy: "Breezy",
  teamtailor: "Teamtailor", personio: "Personio", bamboohr: "BambooHR", rippling: "Rippling" };

const ago = (iso) => {
  if (!iso) return "never";
  const m = Math.max(1, Math.round((Date.now() - new Date(iso)) / 60000));
  return m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : m < 43200 ? `${Math.round(m / 1440)} d ago`
    : new Date(iso).toLocaleDateString([], { day: "numeric", month: "short" });
};
const isRemote = (o) => o.work_mode === "remote" || /remote|work from home|anywhere/i.test(o.location || "");
const place = (o) => {
  const where = (o.location || "").replace(/\(?(remote|work from home|anywhere)\)?/gi, "").split(/;|\|/)[0].split(",").map((x) => x.trim()).filter(Boolean).slice(0, 2).join(", ");
  return isRemote(o) ? (where ? `${where} · Remote` : "Remote") : (where || "Location not given");
};
const live = (o) => o.last_seen && Date.now() - new Date(o.last_seen) < 3 * 864e5;
const CITY_ALIAS = { bangalore: "Bengaluru", bombay: "Mumbai", madras: "Chennai", gurgaon: "Gurugram", cochin: "Kochi", trivandrum: "Thiruvananthapuram", calicut: "Kozhikode" };
const cityOf = (c) => { const x = (c.city || "").split(",")[0].trim(); return CITY_ALIAS[x.toLowerCase()] || x; };
const hue = (n) => [...(n || "?")].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7) % 360;

export function CoMark({ name, size = "h-10 w-10 text-[13px]" }) {
  const h = hue(name);
  return (
    <div className={`grid shrink-0 place-items-center rounded-lg font-semibold ${size}`} style={{ background: `hsl(${h} 45% 95%)`, color: `hsl(${h} 35% 32%)` }}>
      {(name || "?").replace(/[^A-Za-z0-9 ]/g, "").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase() || "?"}
    </div>
  );
}

export function Score({ s, band, big }) {
  return <span className={`inline-flex shrink-0 items-center justify-center rounded-md font-semibold tabular-nums ${BAND[band] || BAND.Low} ${big ? "h-10 min-w-[3.5rem] px-2 text-[17px]" : "h-6 min-w-[2.75rem] px-1.5 text-[12.5px]"}`}>{s}%</span>;
}

// ---------------------------------------------------------------- one role's breakdown (loaded on open)
const detailCache = new Map();
function useDetail(api, id, on) {
  const [d, setD] = useState(() => detailCache.get(id) || null);
  const [err, setErr] = useState(false);
  useEffect(() => {
    if (!on || d) return;
    api.get(`/api/openings/${encodeURIComponent(id)}`).then((x) => { detailCache.set(id, x); setD(x); }).catch(() => setErr(true));
  }, [on, id]);  // eslint-disable-line react-hooks/exhaustive-deps
  return [d, err];
}

export function MatchPanel({ m }) {
  if (!m) return null;
  return (
    <div>
      <div className="flex items-center gap-3">
        <Score s={m.score} band={m.band} big />
        <div>
          <div className="text-[15px] font-semibold text-slate-900">{m.band} match</div>
          <div className="text-[13px] text-slate-500">{m.verdict}</div>
        </div>
      </div>
      <div className="mt-4 space-y-2.5">
        {Object.entries(m.parts).map(([k, [got, max, note]]) => (
          <div key={k} className="grid grid-cols-[5.5rem_minmax(0,1fr)_2.75rem] items-center gap-3">
            <span className="text-[13px] text-slate-600">{PART[k]}</span>
            <div className="min-w-0">
              <div className="h-1.5 overflow-hidden rounded-full bg-slate-100"><div className={`h-full rounded-full ${got / max >= 0.75 ? "bg-emerald-500" : got / max >= 0.4 ? "bg-amber-400" : "bg-rose-400"}`} style={{ width: `${Math.max(3, (got / max) * 100)}%` }} /></div>
              <div className="mt-1 text-[12px] leading-snug text-slate-500">{note}</div>
            </div>
            <span className="text-right text-[12.5px] tabular-nums text-slate-500">{got}/{max}</span>
          </div>
        ))}
      </div>
      {m.advice?.length > 0 && <div className="mt-4 rounded-lg bg-slate-50 px-3 py-2.5 text-[13px] text-slate-600">{m.advice.join(". ")}.</div>}
    </div>
  );
}

const Tag = ({ s, miss }) => <span className={`rounded px-1.5 py-px text-[12px] ${miss ? "bg-amber-50 text-amber-800" : "bg-slate-100 text-slate-600"}`}>{miss ? `needs ${s}` : s}</span>;

// ---------------------------------------------------------------- one role row; opens in place
function RoleRow({ o, co, api, open, onToggle, act, opened, showCompany, onCompany, narrow }) {
  const [d, err] = useDetail(api, o.id, open);
  const fresher = /fresher/i.test(o.exp);
  return (
    <div className={`border-b border-slate-100 last:border-0 ${open ? "bg-slate-50/50" : ""}`}>
      <button onClick={onToggle} className="flex w-full items-center gap-3.5 px-4 py-3.5 text-left transition hover:bg-slate-50 md:px-5">
        {showCompany && <CoMark name={co?.name || ""} />}
        <div className="min-w-0 flex-1">
          <div className="truncate text-[15px] font-semibold text-slate-900">{o.title}</div>
          <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[13px] text-slate-500">
            {showCompany && <span className="font-medium text-slate-700">{co?.name}</span>}
            {showCompany && <span className="text-slate-300">·</span>}
            <span>{place(o)}</span>
            <span className="text-slate-300">·</span>
            <span>{ago(o.first_seen)}</span>
            {!o.exp_ok && <><span className="text-slate-300">·</span><span className="text-rose-600">{o.exp}</span></>}
            {o.exp_ok && fresher && <><span className="text-slate-300">·</span><span className="text-emerald-700">freshers welcome</span></>}
            {act.isApplied?.(o.id) ? <><span className="text-slate-300">·</span><span className="inline-flex items-center gap-1 font-medium text-emerald-700"><CheckCircle2 className="h-3.5 w-3.5" />applied</span></>
              : opened && <><span className="text-slate-300">·</span><span className="text-amber-700">opened, not applied</span></>}
          </div>
          {(o.matched.length > 0 || o.missing.length > 0) && (
            <div className="mt-2 hidden flex-wrap gap-1 sm:flex">
              {o.matched.slice(0, 4).map((s) => <Tag key={s} s={s} />)}
              {o.missing.slice(0, 2).map((s) => <Tag key={s} s={s} miss />)}
            </div>
          )}
        </div>
        <Score s={o.score} band={o.band} />
        <ChevronDown className={`h-4 w-4 shrink-0 text-slate-400 transition ${open ? "rotate-180" : ""}`} />
      </button>
      {open && (
        <div className={`fade grid gap-5 px-4 pb-5 pt-1 ${narrow ? "" : "md:grid-cols-[minmax(0,1fr)_300px] md:px-5"}`}>
          <div className="min-w-0">
            {!d && !err && <div className="h-24 animate-pulse rounded-lg bg-slate-100" />}
            {err && <p className="text-[13px] text-slate-500">The full description opens on their site.</p>}
            {d && <p className="line-clamp-[9] whitespace-pre-line text-[13.5px] leading-relaxed text-slate-600">{d.description || "The full description is on their site (Apply opens it)."}</p>}
            <div className="mt-4 flex flex-wrap items-center gap-2">
              <button onClick={() => act.apply({ id: o.id, url: o.url, title: o.title, company: co?.name })} className="btn-dark">Apply on their site <ArrowUpRight className="h-4 w-4" /></button>
              {act.isApplied ? (act.isApplied(o.id)
                ? <span className="inline-flex items-center gap-1.5 text-[13px] font-medium text-emerald-700"><CheckCircle2 className="h-4 w-4" /> Applied</span>
                : <button onClick={() => act.applied(o)} className="btn-ghost"><Check className="h-4 w-4" /> I applied</button>)
                : opened && act.applied && <button onClick={() => act.applied(o)} className="btn-ghost"><Check className="h-4 w-4" /> I applied</button>}
              {showCompany && onCompany && <button onClick={() => onCompany(o.company_key)} className="btn-link">All roles at {co?.name}</button>}
            </div>
            <p className="mt-3 text-[12px] text-slate-400">
              {o.department ? `${o.department} · ` : ""}{o.posted_at ? `posted ${new Date(o.posted_at).toLocaleDateString([], { day: "numeric", month: "short" })} · ` : ""}
              {live(o) ? `still listed ${ago(o.last_seen)}` : `not re-verified since ${ago(o.last_seen)}`}
            </p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            {d ? <MatchPanel m={d.match} /> : <div className="h-40 animate-pulse rounded-lg bg-slate-100" />}
          </div>
        </div>
      )}
    </div>
  );
}

function RoleList({ list, coOf, api, act, opened, showCompany = true, onCompany, empty, step = 25, narrow }) {
  const [open, setOpen] = useState(null);
  const [show, setShow] = useState(step);
  useEffect(() => setShow(step), [list.length, step]);
  if (!list.length) return <div className="rounded-xl border border-dashed border-slate-300 bg-white px-6 py-12 text-center text-[14px] text-slate-500">{empty || "Nothing here yet."}</div>;
  return (
    <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
      {list.slice(0, show).map((o) => <RoleRow key={o.id} o={o} co={coOf[o.company_key]} api={api} open={open === o.id} onToggle={() => setOpen(open === o.id ? null : o.id)}
        act={act} opened={!!opened[o.id]} showCompany={showCompany} onCompany={onCompany} narrow={narrow} />)}
      {list.length > show && <button onClick={() => setShow(show + step)} className="w-full border-t border-slate-100 py-3 text-[13.5px] font-medium text-slate-600 hover:bg-slate-50">Show more ({list.length - show} left)</button>}
    </div>
  );
}

// ---------------------------------------------------------------- one company
function CompanyView({ c, ops, closed, coOf, api, act, opened, onBack, pane }) {
  const [q, setQ] = useState("");
  const [min, setMin] = useState(0);
  // your best roles first; among close matches the newest first (+8 in the last 2 weeks, +4 in the last month)
  const fresh = (o) => { const days = (Date.now() - new Date(o.posted_at || o.first_seen)) / 864e5; return days <= 14 ? 8 : days <= 31 ? 4 : 0; };
  const list = ops.filter((o) => (!q || `${o.title} ${o.location} ${o.department}`.toLowerCase().includes(q.toLowerCase())) && o.score >= min)
    .sort((a, b) => b.score + fresh(b) - (a.score + fresh(a)));
  const facts = [
    c.city && [MapPin, c.city],
    c.industry && [Globe, c.industry],
  ].filter(Boolean);
  return (
    <div className="fade">
      {!pane && <button onClick={onBack} className="btn-link mb-5"><ArrowLeft className="h-4 w-4" /> Companies</button>}
      <div className="flex flex-wrap items-start gap-4">
        <CoMark name={c.name} size={pane ? "h-12 w-12 text-[15px]" : "h-14 w-14 text-lg"} />
        <div className="min-w-0 flex-1 pr-8">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className={`${pane ? "text-[20px]" : "text-[26px]"} font-semibold tracking-tight text-slate-900`}>{c.name}</h1>
            {c.verified === "employer" && <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[12px] font-medium text-emerald-700"><ShieldCheck className="h-3.5 w-3.5" /> Real employer</span>}
            <SizeTag c={c} />
          </div>
          {c.size_why && <div className="mt-0.5 text-[12.5px] text-slate-500">Size: {c.size_why}</div>}
          <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13.5px] text-slate-500">
            {facts.map(([I, t], i) => <span key={i} className="inline-flex items-center gap-1"><I className="h-3.5 w-3.5" />{t}</span>)}
            <span>Hiring on {BOARD[c.board] || "their careers page"} · checked {ago(c.last_checked)}</span>
          </div>
        </div>
        <div className={`flex gap-2 ${pane ? "w-full" : ""}`}>
          {c.website && <a href={c.website} target="_blank" rel="noreferrer" className="btn-ghost">Website</a>}
          {c.careers_url && <a href={c.careers_url} target="_blank" rel="noreferrer" className="btn-dark">Careers page <ArrowUpRight className="h-4 w-4" /></a>}
        </div>
      </div>
      <div className={`${pane ? "mt-5" : "mt-6"} grid grid-cols-3 divide-x divide-slate-200 rounded-xl border border-slate-200 bg-white`}>
        {[[c.openings, "open roles"], [c.matches, "match you (60%+)"], [c.new_week, "new this week"]].map(([n, l]) => (
          <div key={l} className={pane ? "px-4 py-3" : "px-5 py-4"}><div className="text-[22px] font-semibold tabular-nums text-slate-900">{n}</div><div className="text-[12.5px] text-slate-500">{l}</div></div>
        ))}
      </div>
      <div className="mt-6 flex flex-wrap items-center gap-2">
        <SearchBox v={q} set={setQ} ph="Search roles" />
        <Select v={min} set={(v) => setMin(+v)} opts={[[0, "Any match"], [60, "60%+"], [75, "75%+"]]} />
      </div>
      <div className="mt-3"><RoleList list={list} coOf={coOf} api={api} act={act} opened={opened} showCompany={false} narrow={pane} empty="No roles stored for this company yet. Check their careers page." /></div>
      {c.stored < c.openings && <p className="mt-3 text-[12.5px] text-slate-500">{c.openings - c.stored} more roles on their page appear here after the next check.</p>}
      {closed.length > 0 && (
        <div className="mt-8">
          <h3 className="mb-2 text-[13px] font-semibold uppercase tracking-wide text-slate-500">Closed recently</h3>
          {closed.map((x) => <div key={x.id} className="flex justify-between py-1 text-[13.5px] text-slate-400"><span className="truncate line-through">{x.title}</span><span>{ago(x.closed_at)}</span></div>)}
        </div>
      )}
    </div>
  );
}

const SearchBox = ({ v, set, ph }) => (
  <div className="relative min-w-[220px] flex-1">
    <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
    <input value={v} onChange={(e) => set(e.target.value)} placeholder={ph} className="input !pl-9" />
  </div>
);
const Select = ({ v, set, opts }) => (
  <select value={v} onChange={(e) => set(e.target.value)} className="input !w-auto cursor-pointer pr-8">{opts.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
);

// ---------------------------------------------------------------- the page
export default function Companies({ api, act: act0, opened = {}, go, initialTab, careers, isStatic, toast }) {
  const [raw, setD] = useState(null);
  // fresher roles from the last month (or two); each company's numbers are counted over that window only
  const [days, setDays] = useState(() => +(sessionStorage.getItem("is_days") || 30));
  useEffect(() => sessionStorage.setItem("is_days", days), [days]);
  const d = useMemo(() => {
    if (!raw) return null;
    const cut = Date.now() - days * 864e5, week = Date.now() - 7 * 864e5;
    const when = (o) => new Date(o.posted_at || o.first_seen).getTime() || 0;
    const openings = (raw.openings || []).filter((o) => when(o) >= cut);
    const by = {};
    openings.forEach((o) => { (by[o.company_key] = by[o.company_key] || []).push(o); });
    const companies = (raw.companies || []).filter((c) => by[c.key] || c.applied).map((c) => {
      const rs = by[c.key] || [];
      return { ...c, openings: rs.length, stored: rs.length, matches: rs.filter((o) => o.score >= 60).length,
        strong: rs.filter((o) => o.score >= 75).length, best: Math.max(0, ...rs.map((o) => o.score)),
        new_week: rs.filter((o) => new Date(o.first_seen).getTime() >= week).length };
    });
    return { ...raw, openings, companies };
  }, [raw, days]);
  const [prof, setProf] = useState(null);
  const [tab, setTab] = useState(() => { const t = initialTab || sessionStorage.getItem("is_co_tab") || "companies"; return t === "foryou" ? "companies" : t; });
  const [sel, setSel] = useState(null);   // full-page company (phones, and "All roles at X")
  const [pick, setPick] = useState(null); // company in the right pane (wide screens)
  const [f, setF] = useState({ q: "", size: "", industry: "", city: "", all: false, fresh: false, freshers: false, south: false, sort: "matches" });
  const [show, setShow] = useState(36);
  const closePick = useCallback(() => setPick(null), []);
  // roles you applied to in this browser (shown at once, and on the GitHub site where the app can't be told)
  const [mine, setMine] = useState(() => new Set(Object.entries(marks.all()).filter(([, x]) => x.what === "applied").map(([k]) => k)));
  useEffect(() => {  // a helper marked a role applied on their computer: it shows here within 20 seconds
    const upd = () => setMine(new Set(Object.entries(marks.all()).filter(([, x]) => x.what === "applied").map(([k]) => k)));
    addEventListener("is-shared", upd);
    return () => removeEventListener("is-shared", upd);
  }, []);
  const [undone, setUndone] = useState(() => new Set());
  const [of, setOf] = useState({ q: "", min: 60, region: "", kind: "", fresh: false });
  useEffect(() => {
    api.get("/api/directory").then(setD).catch(() => setD({ companies: [], openings: [], closed: [] }));
    api.get("/api/candidate").then(setProf).catch(() => {});
  }, [api]);
  useEffect(() => sessionStorage.setItem("is_co_tab", tab), [tab]);
  useEffect(() => { window.scrollTo({ top: 0 }); }, [sel, tab]);

  const coOf = useMemo(() => Object.fromEntries((d?.companies || []).map((c) => [c.key, c])), [d]);
  const byCo = useMemo(() => {
    const m = {};
    (d?.openings || []).forEach((o) => { (m[o.company_key] = m[o.company_key] || []).push(o); });
    return m;
  }, [d]);
  const reloadDir = () => api.get("/api/directory").then(setD).catch(() => {});
  const act = {
    ...act0,
    isApplied: (id) => mine.has(id),
    applied: (o) => {
      const co = coOf[o.company_key];
      setMine(new Set([...mine, o.id]));
      setUndone((u) => { const n = new Set(u); n.delete(o.company_key); return n; });
      marks.set(o.id, "applied", "", {}, { title: o.title, company: co?.name || o.company || "", domain: co?.domain || "", url: o.url });
      if (!isStatic) api.post("/api/applied", { id: o.id, url: o.url, title: o.title, company: co?.name, company_key: o.company_key, how: "manual" }).then(reloadDir).catch(() => {});
      toast && toast(`Marked applied. ${co?.name || "This company"} moves to your Applied list.`);
    },
  };
  const undoCo = (c) => {
    const ids = (byCo[c.key] || []).map((o) => o.id);
    setMine(new Set([...mine].filter((x) => !ids.includes(x))));
    setUndone(new Set([...undone, c.key]));
    const m = marks.all(); ids.forEach((x) => { if (m[x]?.what === "applied") delete m[x]; }); localStorage.setItem("is_marks", JSON.stringify(m));
    if (!isStatic) api.post("/api/applied", { undo: true, company_key: c.key }).then(reloadDir).catch(() => {});
  };
  const cos = useMemo(() => appliedCos(), [mine]);  // applied anywhere else (Jobs, Startups pages, other computers)
  const appliedCo = (c) => !undone.has(c.key) && (!!c.applied || (byCo[c.key] || []).some((o) => mine.has(o.id)) || !!cos.find(c.name, c.domain));
  const industries = useMemo(() => [...new Set((d?.companies || []).map((c) => c.industry).filter(Boolean))].sort(), [d]);

  if (sel && coOf[sel]) {
    return <div className="mx-auto max-w-[1080px]"><CompanyView c={coOf[sel]} ops={byCo[sel] || []} closed={(d.closed || []).filter((x) => x.company_key === sel)} coOf={coOf} api={api} act={act} opened={opened} onBack={() => setSel(null)} /></div>;
  }

  const ops = d?.openings || [];
  const week = Date.now() - 7 * 864e5;
  const regionOf = (o) => (isRemote(o) ? "remote" : coOf[o.company_key]?.region || "other");
  const sizeRank = { large: 2, mid: 1, small: 0 };
  const fresherN = (c) => (byCo[c.key] || []).filter((o) => o.score >= 60 && freshOk(o)).length;
  const isSouth = (c) => c.region === "south" || SOUTH.test(c.city || "") || (byCo[c.key] || []).some((o) => o.score >= 60 && SOUTH.test(o.location || ""));
  const qq = f.q.trim().toLowerCase();
  // the same filters, without size: the size tabs count what the other filters leave
  const notApplied = (d?.companies || []).filter((c) => !appliedCo(c));
  const appliedList = (d?.companies || []).filter(appliedCo).sort((a, b) => ((b.applied?.at || "") > (a.applied?.at || "") ? 1 : -1));
  const pre = notApplied.filter((c) => (!qq || `${c.name} ${c.domain} ${c.city} ${c.industry} ${(byCo[c.key] || []).map((o) => o.title).join(" ")}`.toLowerCase().includes(qq))
    && (!f.industry || c.industry === f.industry) && (!f.city || cityOf(c) === f.city) && (f.all || c.matches > 0)
    && (!f.fresh || c.new_week > 0) && (!f.freshers || fresherN(c) > 0) && (!f.south || isSouth(c)));
  const companies = pre.filter((c) => !f.size || c.size === f.size)
    .sort({ matches: (a, b) => b.strong - a.strong || b.matches - a.matches || b.best - a.best, openings: (a, b) => b.openings - a.openings,
      size: (a, b) => sizeRank[b.size] - sizeRank[a.size] || (b.employees || 0) - (a.employees || 0) || b.total_openings - a.total_openings,
      fresh: (a, b) => b.new_week - a.new_week, checked: (a, b) => (b.last_checked || "").localeCompare(a.last_checked || ""),
      name: (a, b) => a.name.localeCompare(b.name) }[f.sort]);
  const roles = ops.filter((o) => !appliedCo(coOf[o.company_key] || {}) && o.score >= of.min && (!of.q || `${o.title} ${coOf[o.company_key]?.name} ${o.location} ${o.department} ${o.matched.join(" ")}`.toLowerCase().includes(of.q.toLowerCase()))
    && (!of.region || regionOf(o) === of.region) && (!of.kind || o.kind === of.kind) && (!of.fresh || new Date(o.first_seen) > week))
    .sort((a, b) => b.score - a.score);
  const matching = ops.filter((o) => o.score >= 60 && !appliedCo(coOf[o.company_key] || {})).length;

  const cur = pick ? coOf[pick] : null;
  const countBy = (get) => { const m = {}; notApplied.filter((c) => f.all || c.matches > 0).forEach((c) => { const k = get(c); if (k) m[k] = (m[k] || 0) + 1; }); return Object.entries(m).sort((a, b) => b[1] - a[1]).map(([k, n]) => ({ k, label: k, n })); };
  const cityBars = countBy(cityOf);
  const industryBars = countBy((c) => c.industry);
  const sizeBars = ["large", "mid", "small"].map((k) => ({ k, label: SIZE[k][0], n: pre.filter((c) => c.size === k).length }));
  const forYou = notApplied.filter((c) => c.matches > 0);
  const TABS = [["companies", "Companies", forYou.length],
    ["roles", "All roles", matching], ["applied", "Applied", appliedList.length], ["careers", "Careers-page jobs", null]];

  return (
    <div className="mx-auto max-w-[1240px]">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[26px] font-semibold tracking-tight text-slate-900">Companies</h1>
          <p className="mt-1 max-w-2xl text-[14px] text-slate-500">
            Established companies (mid-size and large) whose own job boards and careers pages are checked every few hours.
            Only fresher and intern roles in AI, data and software, in India, posted in the last {days === 30 ? "month" : "2 months"}.
            Startups are on the <button onClick={() => go && go("startups")} className="underline decoration-slate-300 underline-offset-2 hover:text-slate-900">Startups</button> page, never repeated here.
          </p>
          {prof && <button onClick={() => go && go("profile")} className="mt-1 text-[12.5px] text-slate-400 hover:text-slate-800">Matching against {(prof.skills_canonical || []).length} skills · {prof.level} · <span className="underline underline-offset-2">edit</span></button>}
        </div>
        {d && (
          <div className="flex gap-6 text-right">
            {[[notApplied.length, "not applied yet"], [notApplied.filter((c) => c.size !== "small").length, "mid & large"], [forYou.length, "have a role for you"], [appliedList.length, "applied"]].map(([n, l]) => (
              <div key={l}><div className="text-[20px] font-semibold tabular-nums text-slate-900">{n.toLocaleString("en-IN")}</div><div className="text-[12px] text-slate-500">{l}</div></div>
            ))}
          </div>
        )}
      </div>

      <div className="no-bar mt-6 flex gap-1 overflow-x-auto border-b border-slate-200">
        {TABS.map(([k, l, n]) => (
          <button key={k} onClick={() => { setTab(k); setSel(null); setPick(null); }} className={`relative -mb-px whitespace-nowrap border-b-2 px-3 pb-2.5 text-[14px] font-medium transition ${tab === k ? "border-slate-900 text-slate-900" : "border-transparent text-slate-500 hover:text-slate-800"}`}>
            {l}{n != null && <span className="ml-1.5 tabular-nums text-slate-400">{n}</span>}
          </button>
        ))}
      </div>

      {!d && tab !== "careers" && <div className="mt-6 space-y-2">{[0, 1, 2, 3].map((i) => <div key={i} className="h-20 animate-pulse rounded-xl bg-white" />)}</div>}

      {d && tab === "companies" && (
        <div className="mt-5">
          {/* charts: a click filters the list */}
          <div className="grid gap-3 md:grid-cols-3">
            <Bars title="Size (click one)" items={sizeBars} active={f.size} onPick={(k) => setF({ ...f, size: k })}
              note="Size comes from Wikidata (employees, stock listing) or, when unknown, how many roles they have open." />
            <Bars title="Cities (click one)" items={cityBars} active={f.city} onPick={(k) => setF({ ...f, city: k })} max={7} />
            <Funnel steps={[
              { label: "Companies not applied to yet", n: notApplied.length, onClick: () => setF({ ...f, all: true }) },
              { label: "…with a role matching you 60%+", n: forYou.length, tone: "bg-slate-500", onClick: () => setF({ ...f, all: false }) },
              { label: "…with a 75%+ role", n: notApplied.filter((c) => c.strong > 0).length, tone: "bg-emerald-600", onClick: () => setF({ ...f, all: false, sort: "matches" }) },
              { label: "…new roles this week", n: notApplied.filter((c) => c.new_week > 0).length, tone: "bg-sky-600", onClick: () => setF({ ...f, sort: "fresh" }) },
            ]} />
          </div>
          <div className="no-bar mt-5 flex gap-1 overflow-x-auto border-b border-slate-200">
            {[["", "All sizes", pre.length], ...["large", "mid", "small"].map((k) => [k, SIZE[k][0], pre.filter((c) => c.size === k).length])].map(([k, l, n]) => (
              <button key={k || "all"} onClick={() => setF({ ...f, size: k })} className={`-mb-px whitespace-nowrap border-b-2 px-3 pb-2.5 text-[14px] font-medium transition ${f.size === k ? "border-slate-900 text-slate-900" : "border-transparent text-slate-500 hover:text-slate-800"}`}>
                {l}<span className="ml-1.5 tabular-nums text-slate-400">{n}</span>
              </button>
            ))}
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <SearchBox v={f.q} set={(v) => setF({ ...f, q: v })} ph="Search a company, city or role (e.g. data analyst)" />
            <Select v={days} set={(v) => setDays(+v)} opts={[[30, "Posted in the last month"], [60, "Last 2 months"]]} />
            <Select v={f.sort} set={(v) => setF({ ...f, sort: v })} opts={[["matches", "Best for you"], ["fresh", "Newest roles"], ["size", "Biggest first"], ["openings", "Most roles"], ["checked", "Recently checked"], ["name", "A–Z"]]} />
          </div>
          <div className="mt-2.5 flex flex-wrap items-center gap-2 text-[13px]">
            {[["fresh", "New roles this week"], ["south", "South India"], ["all", "Also ones with no role for me"]].map(([k, l]) => (
              <button key={k} onClick={() => setF({ ...f, [k]: !f[k] })} className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-[13px] transition ${f[k] ? "border-slate-900 bg-slate-900 text-white" : "border-slate-200 bg-white text-slate-600 hover:border-slate-400"}`}>{f[k] && <Check className="h-3.5 w-3.5" />}{l}</button>
            ))}
            {(f.city || f.industry || f.q || f.size || f.fresh || f.freshers || f.south || f.all) && <button onClick={() => setF({ ...f, city: "", industry: "", q: "", size: "", fresh: false, freshers: false, south: false, all: false })} className="btn-link">Clear</button>}
            <span className="ml-auto text-slate-500">{companies.length.toLocaleString("en-IN")} companies</span>
          </div>
          <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {companies.slice(0, show).map((c) => {
              const top = (byCo[c.key] || []).slice().sort((a, b) => b.score - a.score)[0];
              return (
                <button key={c.key} onClick={() => setPick(c.key)} className="group flex flex-col rounded-xl border border-slate-200 bg-white p-4 text-left transition hover:-translate-y-px hover:border-slate-300 hover:shadow-md">
                  <div className="flex items-start gap-3">
                    <CoMark name={c.name} />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5"><span className="truncate text-[15px] font-semibold text-slate-900">{c.name}</span>{c.verified === "employer" && <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-600" title="Checked: a real employer" />}<span className="ml-auto"><SizeTag c={c} /></span></div>
                      <div className="truncate text-[12.5px] text-slate-500">{[c.city || REGION[c.region], c.industry, c.size !== "small" && c.size_why].filter(Boolean).join(" · ") || "India"}</div>
                    </div>
                  </div>
                  <div className="mt-3 grid grid-cols-3 gap-2 border-t border-slate-100 pt-3 text-[12px]">
                    <div><div className="font-semibold tabular-nums text-slate-900">{c.openings}</div><div className="text-slate-500">open roles</div></div>
                    <div><div className={`font-semibold tabular-nums ${c.matches ? "text-emerald-700" : "text-slate-300"}`}>{c.matches || "—"}</div><div className="text-slate-500">for you</div></div>
                    <div><div className={`font-semibold tabular-nums ${c.new_week ? "text-sky-700" : "text-slate-300"}`}>{c.new_week || "—"}</div><div className="text-slate-500">new this week</div></div>
                  </div>
                  {top && top.score >= 60 && <div className="mt-2.5 truncate rounded-lg bg-emerald-50/70 px-2.5 py-1.5 text-[12px] text-emerald-800"><b className="tabular-nums">{top.score}%</b> · {top.title}</div>}
                  {top && <div className="mt-1.5 text-[12px] text-slate-500">{top.posted_at ? `Posted ${new Date(top.posted_at).toLocaleDateString([], { day: "numeric", month: "short" })}` : `Seen ${ago(top.first_seen)}`}</div>}
                  <div className="mt-auto pt-2.5 text-[12px] font-medium text-slate-400 transition group-hover:text-slate-900">See all roles →</div>
                </button>
              );
            })}
            {!companies.length && <div className="col-span-full rounded-xl border border-dashed border-slate-300 bg-white px-6 py-12 text-center text-[14px] text-slate-500">No companies match these filters.</div>}
          </div>
          {companies.length > show && <button onClick={() => setShow(show + 36)} className="btn-ghost mx-auto mt-5 flex">Show more ({(companies.length - show).toLocaleString("en-IN")} left)</button>}
        </div>
      )}

      {d && tab === "applied" && (
        <div className="mt-6">
          <p className="text-[13.5px] text-slate-500">Companies you applied to or emailed. They are kept out of the other lists so only new companies show there.
            Applications are noticed by themselves: the Autofill extension sees their site confirm, a confirmation email arrives, or Gmail shows you emailed them. You can also press "I applied" on any role.</p>
          <div className="mt-4 overflow-hidden rounded-xl border border-slate-200 bg-white">
            {appliedList.map((c) => {
              const ap = c.applied || { roles: [], ...(cos.find(c.name, c.domain) || {}) };
              const local = (byCo[c.key] || []).filter((o) => mine.has(o.id)).map((o) => ({ title: o.title, how: "you marked it applied" }));
              const rs = [...(ap.roles || []), ...local.filter((x) => !(ap.roles || []).some((y) => y.title === x.title))];
              return (
                <div key={c.key} className="flex flex-wrap items-center gap-3 border-b border-slate-100 px-4 py-3.5 last:border-0">
                  <CoMark name={c.name} />
                  <button onClick={() => setPick(c.key)} className="min-w-0 flex-1 text-left">
                    <div className="flex items-center gap-2"><span className="truncate text-[15px] font-semibold text-slate-900 hover:underline">{c.name}</span><SizeTag c={c} /></div>
                    <div className="mt-0.5 text-[13px] text-slate-500">{rs.length ? rs.map((x) => x.title).filter(Boolean).join(", ") || "Applied" : "Applied"}</div>
                    <div className="mt-0.5 text-[12px] text-slate-400">{ap.at ? `${ago(ap.at)} · ` : ""}{ap.how || rs[0]?.how || "you marked it applied"}{c.matches ? ` · ${c.matches} other role${c.matches > 1 ? "s" : ""} match you` : ""}</div>
                  </button>
                  <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-1 text-[12px] font-medium text-emerald-700"><CheckCircle2 className="h-3.5 w-3.5" /> Applied</span>
                  <button onClick={() => undoCo(c)} title="Not applied: move it back to the lists" className="text-slate-400 hover:text-slate-800"><Undo2 className="h-4 w-4" /></button>
                </div>
              );
            })}
            {!appliedList.length && <div className="px-6 py-12 text-center text-[14px] text-slate-500">Nothing yet. When you apply to a company it moves here by itself, and the other lists show only companies you haven't approached.</div>}
          </div>
        </div>
      )}

      {d && tab === "roles" && (
        <div className="mt-6">
          <div className="flex flex-wrap items-center gap-2">
            <SearchBox v={of.q} set={(v) => setOf({ ...of, q: v })} ph="Search role, company, skill or city" />
            <Select v={days} set={(v) => setDays(+v)} opts={[[30, "Posted in the last month"], [60, "Last 2 months"]]} />
            <Select v={of.min} set={(v) => setOf({ ...of, min: +v })} opts={[[0, "Any match"], [60, "60%+ match"], [75, "75%+ match"], [90, "90%+ match"]]} />
            <Select v={of.region} set={(v) => setOf({ ...of, region: v })} opts={[["", "Anywhere"], ["remote", "Remote"], ["south", "South India"], ["india", "Rest of India"]]} />
            <Select v={of.kind} set={(v) => setOf({ ...of, kind: v })} opts={[["", "Any type"], ["internship", "Internship"], ["fresher", "Fresher job"], ["job", "Full-time"]]} />
          </div>
          <label className="mt-3 flex cursor-pointer items-center gap-2 text-[13px] text-slate-600"><input type="checkbox" className="check" checked={of.fresh} onChange={(e) => setOf({ ...of, fresh: e.target.checked })} /> Only new this week</label>
          <div className="mt-3"><RoleList list={roles} coOf={coOf} api={api} act={act} opened={opened} onCompany={setPick} empty="No roles match these filters." /></div>
        </div>
      )}

      {tab === "careers" && <div className="mt-6">{careers}</div>}

      <Modal open={!!cur} onClose={closePick} wide>
        {cur && <CompanyView key={cur.key} c={cur} ops={byCo[cur.key] || []} closed={(d.closed || []).filter((x) => x.company_key === cur.key)} coOf={coOf} api={api} act={act} opened={opened} pane />}
      </Modal>
    </div>
  );
}


// ---------------------------------------------------------------- notifications (bell in the header)
export function NotificationBell({ api, isStatic }) {
  const [list, setList] = useState([]);
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const load = () => api.get("/api/notifications").then(setList).catch(() => {});
  useEffect(() => { load(); const t = setInterval(load, 120000); return () => clearInterval(t); }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const close = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  const unread = list.filter((n) => n.state === "new").length;
  const set = (id, state) => {
    setList((l) => l.map((n) => (id === "all" ? (n.state === "new" ? { ...n, state: "read" } : n) : n.id === id ? { ...n, state } : n)));
    if (!isStatic) api.post(`/api/notifications/${id}`, { state }).catch(() => {});
  };
  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen(!open)} title="Notifications" className="hdr-icon">
        <Bell className="h-[17px] w-[17px]" />
        {unread > 0 && <span className="absolute right-0.5 top-0.5 grid h-4 min-w-4 place-items-center rounded-full bg-rose-600 px-1 text-[10px] font-semibold leading-none text-white">{unread > 9 ? "9+" : unread}</span>}
      </button>
      {open && (
        <div className="fade absolute right-0 z-50 mt-2 w-[380px] max-w-[calc(100vw-2rem)] overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl">
          <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3">
            <div className="text-[14.5px] font-semibold text-slate-900">New matches for you{unread > 0 && <span className="ml-1.5 font-normal text-slate-400">{unread} unread</span>}</div>
            {unread > 0 && <button onClick={() => set("all", "read")} className="text-[12.5px] font-medium text-slate-500 hover:text-slate-900">Mark all read</button>}
          </div>
          <div className="scroll-thin max-h-[70vh] overflow-y-auto">
            {list.filter((n) => n.state !== "dismissed").map((n) => (
              <div key={n.id} className={`border-b border-slate-100 px-4 py-3 last:border-0 ${n.state === "new" ? "bg-sky-50/40" : ""}`}>
                <div className="flex items-start gap-3">
                  <CoMark name={n.company} size="h-8 w-8 text-[11px]" />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-start gap-2"><span className="min-w-0 flex-1 text-[13.5px] font-semibold leading-snug text-slate-900">{n.title}</span><Score s={n.score} band={n.band} /></div>
                    <div className="text-[12.5px] text-slate-500">{n.company} · {n.location || "India"} · found {ago(n.discovered_at)}</div>
                    <div className="mt-1 text-[12.5px] text-slate-600">{n.why}. {n.experience}.</div>
                    <div className="mt-2 flex flex-wrap items-center gap-3 text-[12.5px]">
                      <a href={n.url} target="_blank" rel="noreferrer" onClick={() => set(n.id, n.state === "new" ? "read" : n.state)} className="inline-flex items-center gap-1 font-semibold text-slate-900 hover:underline">Apply <ArrowUpRight className="h-3.5 w-3.5" /></a>
                      <button onClick={() => set(n.id, n.state === "saved" ? "read" : "saved")} className={n.state === "saved" ? "font-medium text-sky-700" : "text-slate-500 hover:text-slate-900"}>{n.state === "saved" ? "Saved" : "Save"}</button>
                      <button onClick={() => set(n.id, "applied")} className={n.state === "applied" ? "inline-flex items-center gap-1 font-medium text-emerald-700" : "text-slate-500 hover:text-slate-900"}>{n.state === "applied" ? <><CheckCircle2 className="h-3.5 w-3.5" /> Applied</> : "Mark applied"}</button>
                      <button onClick={() => set(n.id, "dismissed")} className="ml-auto text-slate-400 hover:text-slate-700" title="Remove"><X className="h-3.5 w-3.5" /></button>
                    </div>
                  </div>
                </div>
              </div>
            ))}
            {!list.length && <div className="px-6 py-10 text-center text-[13.5px] text-slate-500">No notifications yet. When a new opening matches your resume strongly, it appears here.</div>}
          </div>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- your resume profile (Profile page)
function Chips({ items, onChange, placeholder, disabled }) {
  const [v, setV] = useState("");
  const add = () => { const t = v.trim(); if (t && !items.includes(t)) onChange([...items, t]); setV(""); };
  return (
    <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-slate-200 bg-white p-2">
      {items.map((s) => (
        <span key={s} className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-2 py-0.5 text-[13px] text-slate-700">{s}
          {!disabled && <button onClick={() => onChange(items.filter((x) => x !== s))} className="text-slate-400 hover:text-slate-900"><X className="h-3 w-3" /></button>}</span>
      ))}
      {!disabled && <span className="inline-flex items-center gap-1"><input value={v} onChange={(e) => setV(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }}
        placeholder={placeholder} className="w-36 bg-transparent px-1 py-0.5 text-[13px] outline-none placeholder:text-slate-400" />
        {v && <button onClick={add} className="text-slate-500 hover:text-slate-900"><Plus className="h-3.5 w-3.5" /></button>}</span>}
    </div>
  );
}

export function ResumeProfile({ api, isStatic, toast }) {
  const [p, setP] = useState(null);
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const file = useRef(null);
  useEffect(() => { api.get("/api/candidate").then(setP).catch(() => {}); }, [api]);
  if (!p) return null;
  const set = (k, v) => { setP({ ...p, [k]: v }); setDirty(true); };
  const upload = async (f) => {
    if (!f) return;
    setBusy(true);
    const fd = new FormData(); fd.append("file", f);
    try {
      const r = await fetch("/api/candidate/resume", { method: "POST", body: fd });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "upload failed");
      setP(j); setDirty(false); toast && toast("Resume read. Check the profile below; every match score now uses it.");
    } catch (e) { toast && toast(e.message); } finally { setBusy(false); }
  };
  const save = async () => {
    setBusy(true);
    try {
      const r = await fetch("/api/candidate", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(p) });
      setP(await r.json()); setDirty(false); toast && toast("Profile saved. Match scores are recalculated.");
    } finally { setBusy(false); }
  };
  const MODES = [["remote", "Remote"], ["hybrid", "Hybrid"], ["onsite", "In office"]];
  const TYPES = [["internship", "Internships"], ["fresher", "Fresher roles"], ["job", "Full-time jobs"]];
  const flip = (k, v) => set(k, (p[k] || []).includes(v) ? p[k].filter((x) => x !== v) : [...(p[k] || []), v]);
  return (
    <div className="card mb-6 p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-[18px] font-semibold text-slate-900">Resume profile for matching</h2>
          <p className="mt-1 max-w-xl text-[13.5px] text-slate-500">Every opening is scored against this. Upload a resume (PDF or DOCX) to rebuild it, then fix anything below. From: {p.source}{p.updated_at ? `, ${ago(p.updated_at)}` : ""}.</p>
        </div>
        {!isStatic && (
          <div className="flex gap-2">
            <input ref={file} type="file" accept=".pdf,.docx" className="hidden" onChange={(e) => upload(e.target.files[0])} />
            <button disabled={busy} onClick={() => file.current.click()} className="btn-ghost"><FileUp className="h-4 w-4" /> {busy ? "Reading…" : "Upload resume"}</button>
            <button disabled={!dirty || busy} onClick={save} className="btn-dark">Save changes</button>
          </div>
        )}
      </div>
      {isStatic && <p className="mt-3 rounded-xl bg-amber-50 px-3 py-2 text-[13px] text-amber-800">Uploading and editing work on the PC app (start.bat). Here you can see what is used.</p>}
      <div className="mt-5 grid gap-5 md:grid-cols-2">
        <div className="md:col-span-2"><div className="mb-1.5 text-[12px] font-medium uppercase tracking-wide text-slate-500">Skills <span className="normal-case tracking-normal text-slate-400">({(p.skills_canonical || []).length} recognised for matching: {(p.skills_canonical || []).join(", ")})</span></div>
          <Chips items={p.skills || []} onChange={(v) => set("skills", v)} placeholder="Add a skill" disabled={isStatic} /></div>
        <div><div className="mb-1.5 text-[12px] font-medium uppercase tracking-wide text-slate-500">Roles you want</div><Chips items={p.roles || []} onChange={(v) => set("roles", v)} placeholder="Add a role" disabled={isStatic} /></div>
        <div><div className="mb-1.5 text-[12px] font-medium uppercase tracking-wide text-slate-500">Cities you'd work in</div><Chips items={p.locations || []} onChange={(v) => set("locations", v)} placeholder="Add a city" disabled={isStatic} /></div>
        <div><div className="mb-1.5 text-[12px] font-medium uppercase tracking-wide text-slate-500">Work style</div>
          <div className="flex gap-1.5">{MODES.map(([k, l]) => <button key={k} disabled={isStatic} onClick={() => flip("work_modes", k)} className={`rounded-lg border px-3 py-1.5 text-[13px] ${(p.work_modes || []).includes(k) ? "border-slate-900 bg-slate-900 text-white" : "border-slate-200 text-slate-700"}`}>{l}</button>)}</div></div>
        <div><div className="mb-1.5 text-[12px] font-medium uppercase tracking-wide text-slate-500">Looking for</div>
          <div className="flex gap-1.5">{TYPES.map(([k, l]) => <button key={k} disabled={isStatic} onClick={() => flip("job_types", k)} className={`rounded-lg border px-3 py-1.5 text-[13px] ${(p.job_types || []).includes(k) ? "border-slate-900 bg-slate-900 text-white" : "border-slate-200 text-slate-700"}`}>{l}</button>)}</div></div>
        <div><div className="mb-1.5 text-[12px] font-medium uppercase tracking-wide text-slate-500">Years of full-time work</div>
          <input type="number" min="0" step="0.5" disabled={isStatic} value={p.experience_years ?? 0} onChange={(e) => set("experience_years", +e.target.value)} className="input !w-28" />
          <span className="ml-2 text-[13px] text-slate-500">internships don't count</span></div>
        <div><div className="mb-1.5 text-[12px] font-medium uppercase tracking-wide text-slate-500">Education</div>
          <div className="space-y-1 text-[13.5px] text-slate-700">{(p.education || []).map((e, i) => <div key={i}>{e.degree}{e.school ? `, ${e.school}` : ""}{e.years ? ` (${e.years})` : ""}</div>)}</div></div>
        <div className="md:col-span-2"><div className="mb-1.5 text-[12px] font-medium uppercase tracking-wide text-slate-500">Projects and experience read from the resume</div>
          <div className="grid gap-2 sm:grid-cols-2">
            {(p.projects || []).map((x, i) => <div key={"p" + i} className="rounded-xl bg-slate-50 px-3 py-2 text-[13px]"><div className="font-medium text-slate-800">{x.title}</div><div className="text-slate-500">{x.stack}{x.note ? ` · ${x.note}` : ""}</div></div>)}
            {(p.experience || []).map((x, i) => <div key={"e" + i} className="rounded-xl bg-slate-50 px-3 py-2 text-[13px]"><div className="font-medium text-slate-800">{x.role}</div><div className="text-slate-500">{x.company}{x.dates ? ` · ${x.dates}` : ""}</div></div>)}
          </div></div>
      </div>
    </div>
  );
}
