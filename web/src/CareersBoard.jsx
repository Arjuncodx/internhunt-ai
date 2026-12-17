import { useEffect, useMemo, useState } from "react";
import { ArrowUpRight, Building2, Check, ChevronDown, Clock, IndianRupee, MapPin, Search, ShieldCheck, Undo2, X } from "lucide-react";
import { daysOld } from "./jobui.jsx";
import { NewTag, newFirst } from "./ui.jsx";

const KIND = { internship: "Internship", fresher: "Fresher role", job: "Full-time job" };
const when = (r) => new Date(r.posted_at || r.found_at || Date.now());

// ================================================================ Careers pages
// Openings read straight from companies' own careers pages and job boards (not job sites).
// Layout: a list you scan on the left, the opening you picked on the right. Apply opens the company's page and moves
// the opening down to "Did you apply?"; "Yes" moves it to the Applied page.

export const fromCareers = (r) => (r.source || "").startsWith("careers:");

const BOARD = { page: "Company website", keka: "Keka", zoho: "Zoho Recruit", zohocom: "Zoho Recruit", freshteam: "Freshteam",
  greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby", workable: "Workable", recruitee: "Recruitee", breezy: "Breezy",
  teamtailor: "Teamtailor", personio: "Personio", bamboohr: "BambooHR", rippling: "Rippling" };
const boardOf = (r) => BOARD[(r.source || "").split(":")[1]] || "Company website";

// South India: states, and the cities you can pick (big ones first)
const STATES = [
  ["Tamil Nadu", /tamil nadu|chennai|coimbatore|madurai|trichy|tiruchirappalli|salem|tirunelveli|hosur|vellore|erode|tiruppur|thanjavur|kanchipuram|chengalpattu|sriperumbudur|guindy|tidel/i],
  ["Karnataka", /karnataka|bengaluru|bangalore|mysore|mysuru|mangalore|mangaluru|manipal|hubli|hubballi|belgaum|belagavi|davangere/i],
  ["Kerala", /kerala|kochi|cochin|ernakulam|trivandrum|thiruvananthapuram|kozhikode|calicut|thrissur|kollam|technopark|infopark|kakkanad/i],
  ["Telangana", /telangana|hyderabad|secunderabad|warangal|gachibowli|hitec/i],
  ["Andhra Pradesh", /andhra|visakhapatnam|vizag|vijayawada|guntur|tirupati|amaravati/i],
  ["Puducherry", /puducherry|pondicherry/i],
];
const SOUTH_CITIES = [
  ["Bengaluru", /bengaluru|bangalore/i], ["Chennai", /chennai|madras|guindy|sriperumbudur/i], ["Hyderabad", /hyderabad|secunderabad|gachibowli|hitec/i],
  ["Kochi", /kochi|cochin|ernakulam|infopark|kakkanad/i], ["Coimbatore", /coimbatore/i], ["Thiruvananthapuram", /trivandrum|thiruvananthapuram|technopark/i],
  ["Madurai", /madurai/i], ["Tiruchirappalli", /trichy|tiruchirappalli/i], ["Mysuru", /mysore|mysuru/i], ["Mangaluru", /mangalore|mangaluru/i],
  ["Kozhikode", /kozhikode|calicut/i], ["Visakhapatnam", /visakhapatnam|vizag/i], ["Vijayawada", /vijayawada/i], ["Salem", /\bsalem\b/i],
  ["Hosur", /hosur/i], ["Puducherry", /puducherry|pondicherry/i], ["Thrissur", /thrissur/i], ["Tirunelveli", /tirunelveli/i],
];
const CORE = ["Bengaluru", "Chennai", "Hyderabad", "Kochi", "Coimbatore", "Thiruvananthapuram", "Madurai", "Tiruchirappalli"];
const stateOf = (t) => (STATES.find(([, rx]) => rx.test(t || "")) || [""])[0];
const southCity = (t) => (SOUTH_CITIES.find(([, rx]) => rx.test(t || "")) || [""])[0];
const isRemote = (r) => r.work_mode === "remote" || /remote|work from home|anywhere/i.test(r.location || "");

const WHERE = [
  ["mine", "Remote + South India", "Remote anywhere in India, or in person in the south"],
  ["remote", "Remote", "Work from home, any company in India"],
  ["south", "In person · South India", "TN, Karnataka, Kerala, Telangana, Andhra, Puducherry"],
  ["india", "In person · rest of India", "Pune, Mumbai, Delhi NCR and other cities"],
  ["all", "Everything", "Every opening for you"],
];
const placeOf = (r) => (isRemote(r) ? "remote" : stateOf(r.location) ? "south" : "india");
const inWhere = (r, w) => w === "all" || (w === "mine" ? r._place !== "india" : r._place === w);

const MATCH = [[0, "Any fit"], [50, "Good fit 50%+"], [70, "Strong fit 70%+"]];
// nothing older than 30 days is shown: fresher roles fill fast
const POSTED = [["month", "Last 30 days", 30], ["week", "This week", 7], ["2d", "Last 2 days", 2]];
const COTYPE = { startup: "Startup", ai_company: "AI company", product_midsize: "Mid-size product", big_tech: "Big tech",
  big_it_services: "IT services", conglomerate: "Large group", other: "Other" };
const EMPTY = { text: "", where: "mine", cities: [], kinds: [], match: 50, posted: "month", boards: [], types: [] };

const ago = (iso) => {
  if (!iso) return "";
  const m = Math.max(1, Math.round((Date.now() - new Date(iso)) / 60000));
  return m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
};
const postedText = (r) => { const d = daysOld(r); return d === 0 ? "Today" : d === 1 ? "Yesterday" : d < 31 ? `${d} days ago` : when(r).toLocaleDateString([], { day: "numeric", month: "short" }); };
const payText = (p) => (!p || /not (listed|mentioned)|unknown|none/i.test(p) ? "" : p.replace(/\s+/g, " ").trim());
// several places ("Kolkata, WB; Bengaluru, KA"): the South Indian one first, then "+N more"
const placeText = (r) => {
  if (isRemote(r)) return "Remote · India";
  const parts = (r.location || "India").split(/;|\s\|\s/).map((p) => p.split(",").slice(0, 2).join(",").trim()).filter(Boolean);
  const first = parts.find((p) => stateOf(p)) || parts[0];
  return parts.length > 1 ? `${first} +${parts.length - 1} more` : first;
};
const initials = (n) => (n || "?").replace(/[^A-Za-z0-9 ]/g, "").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase() || "?";
const TONES = ["bg-[#e8eefc] text-[#2f4a8a]", "bg-[#e6f4ee] text-[#21614a]", "bg-[#fbeee4] text-[#8a4b21]", "bg-[#f1ecfb] text-[#55388f]", "bg-[#eef1f4] text-[#3c4a5c]"];
const tone = (n) => TONES[[...(n || "?")].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7) % TONES.length];

function Mark({ name, big }) {
  return <div className={`grid shrink-0 place-items-center rounded-xl font-semibold ${tone(name)} ${big ? "h-14 w-14 text-lg" : "h-10 w-10 text-[13px]"}`}>{initials(name)}</div>;
}

function Score({ r }) {
  const s = r.score ?? 0;
  const c = s >= 75 ? "text-emerald-700 bg-emerald-50 ring-emerald-600/15" : s >= 60 ? "text-sky-700 bg-sky-50 ring-sky-600/15" : "text-slate-600 bg-slate-50 ring-slate-500/15";
  return <span title={r.est ? "Estimated from keywords; the AI check comes within the hour" : "How well it fits your resume"}
    className={`inline-flex items-center rounded-md px-1.5 py-0.5 text-[12px] font-semibold tabular-nums ring-1 ring-inset ${c}`}>{s}%{r.est ? "*" : ""}</span>;
}

function Toggle({ on, children, onClick, n, disabled }) {
  return (
    <button onClick={onClick} disabled={disabled}
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border px-3 py-1.5 text-[13px] transition ${on ? "border-slate-900 bg-slate-900 text-white" : "border-slate-200 bg-white text-slate-700 hover:border-slate-400"} disabled:cursor-default disabled:border-slate-100 disabled:bg-transparent disabled:text-slate-300`}>
      {children}{n != null && <span className={`tabular-nums ${on ? "text-white/70" : "text-slate-400"}`}>{n}</span>}
    </button>
  );
}

function Row({ r, active, onPick, onApply }) {
  return (
    <div onClick={() => onPick(r)} className={`group relative flex cursor-pointer gap-3.5 border-b border-slate-100 px-4 py-3.5 transition last:border-0 ${active ? "bg-slate-50" : "hover:bg-slate-50/70"}`}>
      {active && <span className="absolute inset-y-2 left-0 w-[3px] rounded-r bg-slate-900" />}
      <Mark name={r.company} />
      <div className="min-w-0 flex-1">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1 truncate text-[15px] font-semibold text-slate-900">{r.title}</div>
          <Score r={r} />
        </div>
        <div className="mt-0.5 truncate text-[13.5px] text-slate-600">{r.company} <NewTag show={r.new_co} /> <span className="text-slate-300">·</span> {placeText(r)}</div>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12.5px] text-slate-500">
          <span className="font-medium text-slate-700">{KIND[r.kind] || "Job"}</span>
          {payText(r.pay) && <span className="inline-flex items-center gap-0.5"><IndianRupee className="h-3 w-3" />{payText(r.pay).replace(/^₹\s?/, "")}</span>}
          <span>{postedText(r)}</span>
          <span className="text-slate-400">{r._board}</span>
        </div>
      </div>
      <button onClick={(e) => { e.stopPropagation(); onApply(r); }}
        className="hidden shrink-0 self-center rounded-lg bg-slate-900 px-3 py-1.5 text-[13px] font-medium text-white opacity-0 transition hover:bg-black group-hover:opacity-100 sm:block">Apply</button>
    </div>
  );
}

function Detail({ r, act, openJob, opened }) {
  if (!r) return <div className="grid h-64 place-items-center text-sm text-slate-400">Pick an opening to see it here.</div>;
  const c = r._co;
  const facts = [
    [MapPin, placeText(r)],
    [Clock, `Posted ${postedText(r).toLowerCase()}`],
    payText(r.pay) && [IndianRupee, payText(r.pay)],
    [Building2, `${KIND[r.kind] || "Job"}${COTYPE[r.company_type] ? ` · ${COTYPE[r.company_type]}` : ""}`],
  ].filter(Boolean);
  return (
    <div key={r.id} className="fade">
      <div className="flex items-start gap-4">
        <Mark name={r.company} big />
        <div className="min-w-0">
          <div className="text-[13.5px] font-medium text-slate-500">{r.company}{c?.city ? ` · ${c.city}` : ""}</div>
          <h2 className="mt-0.5 text-[22px] font-semibold leading-snug tracking-tight text-slate-900">{r.title}</h2>
        </div>
      </div>
      <div className="mt-5 flex flex-wrap gap-2">
        {opened ? (
          <>
            <button onClick={() => act.applied(r)} className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2.5 text-[14px] font-semibold text-white transition hover:bg-emerald-700"><Check className="h-4 w-4" /> Yes, I applied</button>
            <button onClick={() => act.apply(r)} className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 px-4 py-2.5 text-[14px] font-medium text-slate-700 transition hover:bg-slate-50">Open their page again <ArrowUpRight className="h-4 w-4" /></button>
          </>
        ) : (
          <button onClick={() => act.apply(r)} className="inline-flex items-center gap-2 rounded-xl bg-slate-900 px-5 py-2.5 text-[14px] font-semibold text-white transition hover:bg-black">
            Apply on {r._board === "Company website" ? "their website" : r._board} <ArrowUpRight className="h-4 w-4" />
          </button>
        )}
        <button onClick={() => openJob(r.id)} className="rounded-xl border border-slate-200 px-4 py-2.5 text-[14px] font-medium text-slate-700 transition hover:bg-slate-50">Full details</button>
        <button onClick={() => act.skip(r)} className="rounded-xl px-3 py-2.5 text-[14px] font-medium text-slate-500 transition hover:text-slate-900">Not interested</button>
      </div>
      <dl className="mt-6 grid grid-cols-1 gap-3 rounded-2xl bg-slate-50 p-4 sm:grid-cols-2">
        {facts.map(([I, t], i) => <div key={i} className="flex items-center gap-2.5 text-[14px] text-slate-700"><I className="h-4 w-4 shrink-0 text-slate-400" />{t}</div>)}
      </dl>
      <div className="mt-6">
        <div className="flex items-center gap-2"><Score r={r} /><span className="text-[13px] font-medium text-slate-500">fit with your resume</span></div>
        {r.reason && !r.est
          ? <p className="mt-2 text-[14.5px] leading-relaxed text-slate-700">{r.reason.replace(/\s*\[[a-z_]+\]$/, "")}</p>
          : <p className="mt-2 text-[14px] text-slate-500">Estimated from keywords. The AI reads the full listing within the hour.</p>}
      </div>
      <div className="mt-6 border-t border-slate-100 pt-5 text-[13.5px] leading-relaxed text-slate-500">
        <div className="flex items-start gap-2"><ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
          <span>Found on {r.company}'s own {r._board === "Company website" ? "careers page" : `${r._board} job board`}. The company was checked: not a course seller, certificate-internship provider or staffing agency.</span></div>
        {c?.careers_url && <a href={c.careers_url} target="_blank" rel="noreferrer" className="mt-3 inline-flex items-center gap-1 font-medium text-slate-900 underline decoration-slate-300 underline-offset-4 hover:decoration-slate-900">
          See everything {r.company} is hiring for <ArrowUpRight className="h-3.5 w-3.5" /></a>}
      </div>
    </div>
  );
}

function Companies({ list, openings, text }) {
  const t = text.trim().toLowerCase();
  const rows = list.filter((c) => !t || `${c.name} ${c.domain} ${c.city}`.toLowerCase().includes(t));
  if (!rows.length) return <div className="px-6 py-16 text-center text-sm text-slate-500">No companies match.</div>;
  const cols = "md:grid-cols-[minmax(0,2.2fr)_minmax(0,1.4fr)_minmax(0,1fr)_8rem_9rem]";
  return (
    <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white">
      <div className={`hidden gap-4 border-b border-slate-100 bg-slate-50/70 px-4 py-2.5 text-[12px] font-medium uppercase tracking-wide text-slate-500 md:grid ${cols}`}>
        <span>Company</span><span>Based in</span><span>Hiring on</span><span className="text-right">For you</span><span />
      </div>
      {rows.slice(0, 200).map((c) => {
        const n = openings[(c.name || "").toLowerCase()] || 0;
        const st = stateOf(c.city);
        return (
          <div key={c.name + c.careers_url} className={`grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 border-b border-slate-100 px-4 py-3 last:border-0 ${cols}`}>
            <div className="flex min-w-0 items-center gap-3"><Mark name={c.name} /><div className="min-w-0"><div className="truncate text-[14.5px] font-semibold text-slate-900">{c.name}</div><div className="truncate text-[12.5px] text-slate-500">{c.domain}</div></div></div>
            <div className="hidden truncate text-[13.5px] text-slate-700 md:block">{c.city || "India"}{st ? <span className="text-slate-400"> · {st}</span> : ""}</div>
            <div className="hidden truncate text-[13.5px] text-slate-600 md:block">{BOARD[c.ats] || "Company website"}</div>
            <div className="hidden text-right text-[13.5px] tabular-nums md:block">{n ? <b className="text-slate-900">{n} opening{n > 1 ? "s" : ""}</b> : <span className="text-slate-400">{c.relevant} in your field</span>}</div>
            {c.careers_url
              ? <a href={c.careers_url} target="_blank" rel="noreferrer" className="inline-flex items-center justify-end gap-1 text-[13.5px] font-medium text-slate-900 hover:underline">Careers page <ArrowUpRight className="h-3.5 w-3.5" /></a>
              : <span />}
          </div>
        );
      })}
    </div>
  );
}

export default function CareersBoard({ jobs, openJob, api, act, opened = {} }) {
  const [co, setCo] = useState(null);
  const [view, setView] = useState("openings");
  const [f, setF] = useState(() => { const x = { ...EMPTY, ...JSON.parse(sessionStorage.getItem("is_careers3") || "{}") }; if (!POSTED.some((p) => p[0] === x.posted)) x.posted = "month"; return x; });
  const [sort, setSort] = useState("match");
  const [pick, setPick] = useState(null);
  const [more, setMore] = useState(false);
  const [show, setShow] = useState(40);
  useEffect(() => { api.get("/api/companies").then(setCo).catch(() => setCo({})); }, [api]);
  useEffect(() => sessionStorage.setItem("is_careers3", JSON.stringify(f)), [f]);
  const set = (k, v) => { setF((p) => ({ ...p, [k]: v })); setShow(40); };
  const flip = (k, v) => set(k, f[k].includes(v) ? f[k].filter((x) => x !== v) : [...f[k], v]);

  const byName = useMemo(() => Object.fromEntries((co?.companies_list || []).map((c) => [(c.name || "").toLowerCase(), c])), [co]);
  const all = useMemo(() => (jobs || [])
    .filter((r) => fromCareers(r) && r.user_status !== "applied" && !["sent", "replied"].includes(r.status))
    .map((r) => ({ ...r, _co: byName[(r.company || "").toLowerCase()], _place: placeOf(r), _city: southCity(r.location), _board: boardOf(r) })), [jobs, byName]);

  // every filter except the one named, so each option shows what you'd get by choosing it
  const pass = (r, skip) => {
    const t = f.text.trim().toLowerCase();
    return (!t || `${r.title} ${r.company} ${r.location} ${r.summary || ""}`.toLowerCase().includes(t))
      && (skip === "where" || inWhere(r, f.where))
      && (skip === "cities" || !f.cities.length || f.cities.includes(r._city))
      && (skip === "kinds" || !f.kinds.length || f.kinds.includes(r.kind))
      && (skip === "match" || (r.score ?? 0) >= f.match)
      && (skip === "posted" || daysOld(r) <= POSTED.find((p) => p[0] === f.posted)[2])
      && (skip === "boards" || !f.boards.length || f.boards.includes(r._board))
      && (skip === "types" || !f.types.length || f.types.includes(r.company_type || "other"));
  };
  const count = (skip, fn) => all.filter((r) => pass(r, skip) && fn(r)).length;
  const list = useMemo(() => {
    const l = all.filter((r) => pass(r));
    const by = sort === "new" ? (a, b) => when(b) - when(a) : (a, b) => (b.score ?? 0) - (a.score ?? 0) || when(b) - when(a);
    const cmp = sort === "new" ? by : newFirst(by);  // new companies first
    return l.sort((a, b) => (!!a.co_applied) - (!!b.co_applied) || cmp(a, b));  // company already applied to: last
  }, [all, f, sort]);  // eslint-disable-line react-hooks/exhaustive-deps
  const fresh = list.filter((r) => !opened[r.id]);
  const waiting = list.filter((r) => opened[r.id]);
  const current = list.find((r) => r.id === pick) || fresh[0] || waiting[0];

  const boards = useMemo(() => [...new Set(all.map((r) => r._board))].sort(), [all]);
  const showCities = f.where !== "remote" && f.where !== "india";
  const openings = useMemo(() => {
    const m = {};
    all.forEach((r) => { const k = (r.company || "").toLowerCase(); m[k] = (m[k] || 0) + 1; });
    return m;
  }, [all]);
  const companies = useMemo(() => (co?.companies_list || []).filter((c) => (openings[(c.name || "").toLowerCase()] || 0) || c.relevant)
    .sort((a, b) => (openings[(b.name || "").toLowerCase()] || 0) - (openings[(a.name || "").toLowerCase()] || 0)
      || (!!stateOf(b.city)) - (!!stateOf(a.city)) || (b.relevant || 0) - (a.relevant || 0)), [co, openings]);
  const active = f.cities.length + f.kinds.length + f.boards.length + f.types.length + (f.match !== EMPTY.match ? 1 : 0) + (f.posted !== "all" ? 1 : 0) + (f.text ? 1 : 0);
  const n = (v) => (v == null ? "…" : Number(v).toLocaleString("en-IN"));

  const apply = (r) => { setPick(r.id); act.apply(r); };
  if (!jobs) return <div className="py-20 text-center text-sm text-slate-400">Loading…</div>;

  return (
    <div className="mx-auto max-w-[1240px] md:px-2">
      {/* heading */}
      <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-4 border-b border-slate-200 pb-5">
        <div className="max-w-2xl">
          <h1 className="text-[28px] font-semibold tracking-tight text-slate-900">Careers pages</h1>
          <p className="mt-1.5 text-[15px] leading-relaxed text-slate-600">
            Openings taken straight from companies' own careers pages, not job sites. Course sellers, certificate internships
            and staffing agencies are removed.
          </p>
        </div>
        <div className="flex gap-7 text-[13px] text-slate-500">
          <div><div className="text-[18px] font-semibold tabular-nums text-slate-900">{n(co?.tracked)}</div>companies watched</div>
          <div><div className="text-[18px] font-semibold tabular-nums text-slate-900">{n(co?.south_companies)}</div>of them in South India</div>
          <div><div className="text-[18px] font-semibold text-slate-900">{co?.last_run_at ? ago(co.last_run_at) : co ? "Hourly" : "…"}</div>last checked</div>
        </div>
      </div>

      {/* where you want to work */}
      <div className="mt-5 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
        {WHERE.map(([k, l, sub]) => {
          const on = f.where === k;
          return (
            <button key={k} onClick={() => setF((p) => ({ ...p, where: k, cities: k === "remote" || k === "india" ? [] : p.cities }))}
              className={`rounded-xl border px-3.5 py-2.5 text-left transition ${on ? "border-slate-900 bg-slate-900 text-white" : "border-slate-200 bg-white hover:border-slate-400"}`}>
              <div className="flex items-baseline justify-between gap-2">
                <span className="text-[14px] font-semibold">{l}</span>
                <span className={`text-[13px] tabular-nums ${on ? "text-white/70" : "text-slate-400"}`}>{count("where", (r) => inWhere(r, k))}</span>
              </div>
              <div className={`mt-0.5 hidden truncate text-[12px] sm:block ${on ? "text-white/65" : "text-slate-500"}`}>{sub}</div>
            </button>
          );
        })}
      </div>

      {/* city, for working in person in South India */}
      {showCities && (
        <div className="mt-3 flex flex-wrap items-center gap-1.5">
          <span className="mr-1 text-[13px] font-medium text-slate-500">In person in</span>
          {SOUTH_CITIES.map(([c]) => {
            const k = count("cities", (r) => r._city === c);
            if (!k && !f.cities.includes(c) && !CORE.includes(c)) return null;
            return <Toggle key={c} on={f.cities.includes(c)} n={k} disabled={!k && !f.cities.includes(c)} onClick={() => flip("cities", c)}>{c}</Toggle>;
          })}
        </div>
      )}

      {/* search + the other filters */}
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <div className="relative min-w-[220px] flex-1">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <input value={f.text} onChange={(e) => set("text", e.target.value)} placeholder={view === "openings" ? "Search role, company or skill" : "Search company or city"}
            className="w-full rounded-xl border border-slate-200 bg-white py-2 pl-9 pr-3 text-[14px] outline-none transition focus:border-slate-400" />
        </div>
        {Object.entries(KIND).map(([k, l]) => <Toggle key={k} on={f.kinds.includes(k)} n={count("kinds", (r) => r.kind === k)} onClick={() => flip("kinds", k)}>{l}</Toggle>)}
        <span className="mx-1 hidden h-5 w-px bg-slate-200 sm:block" />
        {MATCH.map(([v, l]) => <Toggle key={v} on={f.match === v} onClick={() => set("match", v)}>{l}</Toggle>)}
        <button onClick={() => setMore(!more)} className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[13px] font-medium text-slate-600 hover:text-slate-900">
          More filters <ChevronDown className={`h-3.5 w-3.5 transition ${more ? "rotate-180" : ""}`} />
        </button>
        {active > 0 && <button onClick={() => setF({ ...EMPTY, where: f.where })} className="inline-flex items-center gap-1 rounded-lg px-2 py-1.5 text-[13px] text-slate-500 hover:text-slate-900"><X className="h-3.5 w-3.5" /> Clear</button>}
      </div>
      {more && (
        <div className="fade mt-3 grid gap-4 rounded-2xl border border-slate-200 bg-white p-4 md:grid-cols-3">
          <div><div className="mb-2 text-[12px] font-medium uppercase tracking-wide text-slate-500">Posted</div>
            <div className="flex flex-wrap gap-1.5">{POSTED.map(([k, l, d]) => <Toggle key={k} on={f.posted === k} n={count("posted", (r) => daysOld(r) <= d)} onClick={() => set("posted", k)}>{l}</Toggle>)}</div></div>
          <div><div className="mb-2 text-[12px] font-medium uppercase tracking-wide text-slate-500">Company</div>
            <div className="flex flex-wrap gap-1.5">{Object.entries(COTYPE).map(([k, l]) => { const k2 = count("types", (r) => (r.company_type || "other") === k); return k2 || f.types.includes(k) ? <Toggle key={k} on={f.types.includes(k)} n={k2} onClick={() => flip("types", k)}>{l}</Toggle> : null; })}</div></div>
          <div><div className="mb-2 text-[12px] font-medium uppercase tracking-wide text-slate-500">Found on</div>
            <div className="flex flex-wrap gap-1.5">{boards.map((b) => <Toggle key={b} on={f.boards.includes(b)} n={count("boards", (r) => r._board === b)} onClick={() => flip("boards", b)}>{b}</Toggle>)}</div></div>
        </div>
      )}

      {/* openings / companies */}
      <div className="mt-6 flex items-center justify-between gap-3">
        <div className="flex gap-5 text-[14px]">
          {[["openings", `${fresh.length} openings`], ["companies", `${companies.length} companies hiring`]].map(([k, l]) => (
            <button key={k} onClick={() => setView(k)} className={`border-b-2 pb-1.5 font-medium transition ${view === k ? "border-slate-900 text-slate-900" : "border-transparent text-slate-500 hover:text-slate-800"}`}>{l}</button>
          ))}
        </div>
        {view === "openings" && (
          <select value={sort} onChange={(e) => setSort(e.target.value)} className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-[13px] text-slate-700 outline-none">
            <option value="match">Best fit first</option><option value="new">Newest first</option>
          </select>
        )}
      </div>

      {view === "companies" ? <div className="mt-3"><Companies list={companies} openings={openings} text={f.text} /></div> : !list.length ? (
        <div className="mt-3 rounded-2xl border border-dashed border-slate-300 px-6 py-14 text-center">
          <div className="text-[15px] font-medium text-slate-800">Nothing matches these filters</div>
          <p className="mt-1 text-[14px] text-slate-500">New openings come in every hour. Try another city, or clear the filters.</p>
          <button onClick={() => setF(EMPTY)} className="mt-4 rounded-xl bg-slate-900 px-4 py-2 text-[14px] font-medium text-white hover:bg-black">Clear filters</button>
        </div>
      ) : (
        <div className="mt-3 grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)]">
          <div>
            <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white">
              {fresh.slice(0, show).map((r) => <Row key={r.id} r={r} active={current?.id === r.id} onApply={apply}
                onPick={(x) => (window.innerWidth < 1024 ? openJob(x.id) : setPick(x.id))} />)}
              {!fresh.length && <div className="px-4 py-8 text-center text-[14px] text-slate-500">You've opened every opening here. Say below which ones you applied to.</div>}
            </div>
            {fresh.length > show && <button onClick={() => setShow(show + 40)} className="mt-3 w-full rounded-xl border border-slate-200 bg-white py-2.5 text-[14px] font-medium text-slate-700 hover:bg-slate-50">Show {Math.min(40, fresh.length - show)} more</button>}

            {waiting.length > 0 && (
              <div className="mt-8">
                <div className="mb-1 flex items-baseline justify-between">
                  <h3 className="text-[15px] font-semibold text-slate-900">Did you apply?</h3>
                  <span className="text-[13px] text-slate-500">{waiting.length} opened</span>
                </div>
                <p className="mb-3 text-[13.5px] text-slate-500">You opened these. "Yes" moves them to Applied; "Not yet" puts them back in the list.</p>
                <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white">
                  {waiting.map((r) => (
                    <div key={r.id} className={`flex items-center gap-3 border-b border-slate-100 px-4 py-3 last:border-0 ${current?.id === r.id ? "bg-slate-50" : ""}`}>
                      <Mark name={r.company} />
                      <button onClick={() => (window.innerWidth < 1024 ? openJob(r.id) : setPick(r.id))} className="min-w-0 flex-1 text-left">
                        <div className="truncate text-[14.5px] font-medium text-slate-800">{r.title}</div>
                        <div className="truncate text-[13px] text-slate-500">{r.company} · opened {ago(new Date(opened[r.id]).toISOString())}</div>
                      </button>
                      <button onClick={() => act.applied(r)} className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-[13px] font-medium text-white hover:bg-emerald-700"><Check className="h-3.5 w-3.5" /> Yes</button>
                      <button onClick={() => act.notYet(r)} className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-[13px] text-slate-600 hover:bg-slate-50"><Undo2 className="h-3.5 w-3.5" /> Not yet</button>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
          <aside className="hidden lg:block">
            <div className="scroll-thin sticky top-4 max-h-[calc(100vh-2rem)] overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6">
              <Detail r={current} act={{ ...act, apply }} openJob={openJob} opened={!!(current && opened[current.id])} />
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}
