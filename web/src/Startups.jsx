import { useCallback, useEffect, useMemo, useState } from "react";
import { Bars, Funnel, Modal, scoreTone, when } from "./ui.jsx";
import { ArrowUpRight, Bookmark, Check, ChevronDown, Copy, ExternalLink, Link2, Mail, MapPin, MessageCircle, Search, X } from "lucide-react";
import { appliedCos, startupMarks } from "./store.js";

// ================================================================ Startups
// Every Indian startup whose own website was read (hunter/startups.py): what it does, where it is, the public emails
// on its pages, its careers page and open roles. Sorted for you: AI / LLM first, then software and data work.

const STATES = ["Tamil Nadu", "Kerala", "Karnataka", "Telangana", "Andhra Pradesh", "Puducherry"];
const FOCUS = {
  best: { label: "Best for me", test: () => true, score: (s) => s.fit },
  ai: { label: "AI / LLM", test: (s) => s.llm >= 0.2 || s.ai >= 0.35, score: (s) => Math.round(100 * Math.max(s.llm, s.ai * 0.85)) },
  software: { label: "Software", test: (s) => s.software >= 0.35, score: (s) => Math.round(100 * s.software) },
  data: { label: "Data", test: (s) => s.data >= 0.3, score: (s) => Math.round(100 * s.data) },
};
const KIND = { careers: "Careers / HR", general: "General", person: "Named contact" };
const STATE_LABEL = { "": "Not started", saved: "Saved", emailed: "Emailed", applied: "Applied", replied: "Replied", skip: "Not interested" };

const hue = (n) => [...(n || "?")].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7) % 360;
function Mark({ name, size = "h-10 w-10 text-[13px]" }) {
  const h = hue(name);
  return <div className={`grid shrink-0 place-items-center rounded-lg font-semibold ${size}`} style={{ background: `hsl(${h} 45% 95%)`, color: `hsl(${h} 35% 32%)` }}>
    {(name || "?").replace(/[^A-Za-z0-9 ]/g, "").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase() || "?"}</div>;
}
const host = (u) => (u || "").replace(/^https?:\/\/(www\.)?/, "").replace(/\/.*$/, "");
const tags = (s) => [s.llm >= 0.2 && "LLM / GenAI", s.llm < 0.2 && s.ai >= 0.35 && "AI / ML", s.software >= 0.35 && "Software", s.data >= 0.3 && "Data"].filter(Boolean);
const bet = (s, f) => Math.round(0.45 * FOCUS[f].score(s) + 0.4 * s.reach + 0.15 * s.best_role + (s.state === "Tamil Nadu" ? 12 : STATES.includes(s.state) ? 4 : 0));

// ---------------------------------------------------------------- the email (only facts from your profile)
// Every claim comes from your profile (profile/master.yaml via /api/candidate): project and internship lines are
// your own resume bullets, picked to suit what this startup does. Nothing is invented.
const PICK = {  // which of your resume lines to lead with, by what the startup works on
  ai: [/rag|llm|voice|multilingual|semantic/i, /ocr|extract/i, /dashboard|react|fastapi/i],
  data: [/dashboard|data|unif/i, /ocr|extract|information/i, /semantic|search|rag/i],
  software: [/react|fastapi|full stack|web app|streamlit/i, /deploy|automat|workflow/i, /rag|search/i],
};
const SKILLS = {
  ai: /llm|rag|langchain|nlp|prompt|gemini|hugging|pinecone|semantic|machine learning|python/i,
  data: /python|data|visual|machine learning|sql|analytics|gis|ocr|information/i,
  software: /python|react|fastapi|rest|api|aws|streamlit|c\+\+|automation/i,
};
const low1 = (t) => (t ? t[0].toLowerCase() + t.slice(1) : t).replace(/\s*\([^()]*\)\s*\.?$/, "").replace(/\.$/, "");
const note1 = (n) => (n || "").replace(/\s*\([^()]*\)\s*$/, "");  // "1st Place, FarmwiseAI ... (Team Initiators)" -> no inner brackets
const skill1 = (x) => (x.match(/\(([^()]+)\)$/) || [])[1] || x;  // "Large Language Models (LLMs)" -> "LLMs"

function draft(s, focus, prof, P) {
  const name = prof?.name || P?.profile?.full_name || "";
  const edu = (prof?.education || [])[0] || {};
  const pitch = prof?.pitch || {};
  const kind = focus !== "best" ? focus : s.llm >= 0.2 || s.ai >= 0.35 ? "ai" : s.data > s.software ? "data" : "software";
  const area = { ai: "AI and LLM products", software: "software products", data: "data and analytics" }[kind];
  const role = (s.roles || []).find((r) => r.score >= 60);
  const projs = pitch.projects?.length ? pitch.projects : (prof?.projects || []).map((p) => ({ ...p, bullets: [] }));
  const exps = pitch.experience?.length ? pitch.experience : (prof?.experience || []).map((e) => ({ ...e, bullets: [] }));
  const short = (t) => (t || "").split(":")[0].trim();
  // one line per project / internship, each with the bullet that suits this startup best
  const best = (bullets) => { for (const rx of PICK[kind]) { const b = bullets.find((x) => rx.test(x)); if (b) return b; } return bullets[0]; };
  const proof = [];
  const lead = projs[0];
  if (lead) proof.push(`- ${short(lead.title)}${lead.note ? ` (${note1(lead.note)})` : ""}: ${low1(best(lead.bullets || []) || `built with ${lead.stack}`)}`);
  const ex = exps[0];
  if (ex) proof.push(`- ${ex.role}, ${ex.company}${ex.dates ? ` (${ex.dates})` : ""}: ${low1(best(ex.bullets || []) || "")}`.replace(/: $/, ""));
  const p2 = projs[1];
  if (p2) proof.push(`- ${short(p2.title)}: ${low1(best(p2.bullets || []) || `built with ${p2.stack}`)}`);
  const skills = (prof?.skills || []).filter((x) => SKILLS[kind].test(x)).map(skill1).slice(0, 6);
  const grad = (String(edu.years || "").match(/(20\d\d)\s*$/) || [])[1];
  const hook = role
    ? `I saw the ${role.title} opening on your careers page and wanted to write to you directly, because it is the kind of work I have been doing: taking an AI idea all the way to a working product.`
    : `I came across ${s.name} while looking for teams building ${area}, and I'd like to ask whether you have room for an intern or fresher who can contribute from the first week.`;
  const subject = role
    ? `${role.title} - ${name} | ${short(lead?.title || "")}${lead?.note && /1st|place|winner/i.test(lead.note) ? ", 1st Place FarmwiseAI" : ""}`
    : `Intern / fresher for ${area} - ${name} | built ${short(lead?.title || "")}`;
  const lines = [
    `Hi ${s.name} team,`,
    "",
    hook,
    "",
    proof.length ? "A quick look at what I have built:" : "",
    ...proof,
    "",
    `I'm ${name.split(" ")[0]}, a ${edu.degree || "student"}${edu.school ? ` student at ${edu.school}` : ""}${grad ? `, graduating in ${grad}` : ""}.` +
      (skills.length ? ` I work with ${skills.slice(0, -1).join(", ")}${skills.length > 1 ? " and " : ""}${skills[skills.length - 1]}.` : ""),
    "",
    `I'd be glad to show what I can do, with a short call, a small task or a trial project, whatever suits you. My resume is attached${pitch.github ? ` and my code is on ${pitch.github.replace(/^https?:\/\//, "")}` : ""}.`,
    role ? "" : "If you are not hiring right now, I'd be grateful if you could keep me in mind or point me to the right person.",
    "",
    "Thanks,",
    name,
    edu.degree ? `${edu.degree}${edu.school ? `, ${edu.school}` : ""}` : "",
    [P?.profile?.phone, P?.profile?.linkedin, pitch.github].filter(Boolean).join(" | "),
  ];
  return { subject: subject.replace(/\s+\|\s*$/, ""), body: lines.filter((l, i) => !(l === "" && lines[i - 1] === "")).join("\n").replace(/\n{3,}/g, "\n\n").trim() };
}
const gmail = (to, d) => `https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(to)}&su=${encodeURIComponent(d.subject)}&body=${encodeURIComponent(d.body)}`;

// ---------------------------------------------------------------- one startup (right pane)
function Detail({ s, focus, prof, P, onState, onClose, toast }) {
  const best = s.emails[0];
  const [to, setTo] = useState(best?.email || "");
  useEffect(() => setTo(s.emails[0]?.email || ""), [s.key]);  // eslint-disable-line react-hooks/exhaustive-deps
  const d = draft(s, focus, prof, P);
  const bars = [["LLM / GenAI", s.llm], ["AI / ML", s.ai], ["Software", s.software], ["Data", s.data]];
  const copy = (t) => navigator.clipboard?.writeText(t).then(() => toast && toast("Copied."));
  return (
    <div className="fade">
      <div className="flex items-start gap-3">
        <Mark name={s.name} size="h-12 w-12 text-[15px]" />
        <div className="min-w-0 flex-1 pr-8">
          <h2 className="text-[20px] font-semibold leading-tight text-slate-900">{s.name}</h2>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-slate-500">
            <a href={s.website} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 hover:text-slate-900">{host(s.website)} <ExternalLink className="h-3 w-3" /></a>
            {s.linkedin && <a href={s.linkedin} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 hover:text-slate-900"><Link2 className="h-3.5 w-3.5" /> LinkedIn</a>}
          </div>
        </div>
      </div>

      <div className="mt-4 flex items-start gap-2 text-[13.5px] text-slate-600">
        <MapPin className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
        <span>{[s.city, s.district && s.district !== s.city ? `${s.district} district` : "", s.state].filter(Boolean).join(", ") || "Location not on their site"}{s.pincode ? ` · PIN ${s.pincode}` : ""}</span>
      </div>
      {s.about && <p className="mt-3 text-[14px] leading-relaxed text-slate-700">{s.about}</p>}
      {s.tags && <div className="mt-3 flex flex-wrap gap-1.5">{[...new Set(s.tags.split(/\s*,\s*/).filter(Boolean))].slice(0, 8).map((t) => <span key={t} className="rounded-md bg-slate-100 px-2 py-0.5 text-[12px] text-slate-600">{t}</span>)}</div>}

      {/* contact */}
      <section className="mt-6">
        <h3 className="mb-2 text-[12px] font-semibold uppercase tracking-wide text-slate-500">Contact</h3>
        {s.emails.length ? (
          <div className="overflow-hidden rounded-xl border border-slate-200">
            {s.emails.map((e) => (
              <label key={e.email} className={`flex cursor-pointer items-center gap-3 border-b border-slate-100 px-3 py-2.5 last:border-0 ${to === e.email ? "bg-slate-50" : ""}`}>
                <input type="radio" name="to" className="accent-slate-900" checked={to === e.email} onChange={() => setTo(e.email)} />
                <span className="min-w-0 flex-1 truncate text-[14px] text-slate-800">{e.email}</span>
                <span className={`rounded px-1.5 py-px text-[11.5px] ${e.kind === "careers" ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-500"}`}>{KIND[e.kind]}</span>
                <button onClick={(ev) => { ev.preventDefault(); copy(e.email); }} title="Copy" className="text-slate-400 hover:text-slate-700"><Copy className="h-3.5 w-3.5" /></button>
              </label>
            ))}
          </div>
        ) : <p className="rounded-xl bg-slate-50 px-3 py-2.5 text-[13.5px] text-slate-500">No email is written on their site. Use their careers page{ s.linkedin ? " or LinkedIn" : ""}.</p>}
        <div className="mt-3 flex flex-wrap gap-2">
          {to && <a href={gmail(to, d)} target="_blank" rel="noreferrer" onClick={() => toast && toast("Gmail opened with the email written. Attach your resume, read it, press Send, then mark it Emailed here.")}
            className="btn-dark"><Mail className="h-4 w-4" /> Write email</a>}
          {s.careers_url && <a href={s.careers_url} target="_blank" rel="noreferrer" className="btn-ghost">Careers page <ArrowUpRight className="h-4 w-4" /></a>}
        </div>
        {to && (
          <details className="group mt-3">
            <summary className="btn-link cursor-pointer list-none text-[13px]">Preview the email</summary>
            <div className="mt-2 rounded-xl border border-slate-200 bg-white p-3 text-[13px]">
              <div className="mb-2 flex items-center justify-between gap-2"><b className="font-medium text-slate-800">{d.subject}</b><button onClick={() => copy(`${d.subject}\n\n${d.body}`)} className="text-slate-400 hover:text-slate-700"><Copy className="h-3.5 w-3.5" /></button></div>
              <pre className="whitespace-pre-wrap font-sans leading-relaxed text-slate-600">{d.body}</pre>
            </div>
          </details>
        )}
      </section>

      {/* tracking */}
      <section className="mt-6">
        <h3 className="mb-2 text-[12px] font-semibold uppercase tracking-wide text-slate-500">Your progress</h3>
        <div className="flex flex-wrap gap-1.5">
          {[["saved", Bookmark, "Save"], ["emailed", Mail, "Emailed"], ["applied", Check, "Applied"], ["replied", MessageCircle, "Got a reply"], ["skip", X, "Not interested"]].map(([k, I, l]) => (
            <button key={k} onClick={() => onState(s, s.user_state === k ? "" : k)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[13px] transition ${s.user_state === k ? "border-slate-900 bg-slate-900 text-white" : "border-slate-200 bg-white text-slate-600 hover:border-slate-400"}`}>
              <I className="h-3.5 w-3.5" />{l}</button>
          ))}
        </div>
        {s.user_at && <p className="mt-1.5 text-[12px] text-slate-400">{STATE_LABEL[s.user_state]} on {new Date(s.user_at).toLocaleDateString([], { day: "numeric", month: "short" })}</p>}
      </section>

      {/* roles: yours first (by match, then newest), the rest folded */}
      <section className="mt-6">
        <div className="mb-2 flex items-baseline justify-between">
          <h3 className="text-[12px] font-semibold uppercase tracking-wide text-slate-500">Open roles {s.roles_count ? `(${s.roles_count})` : ""}</h3>
          {s.roles_count > 0 && <span className="text-[12px] text-slate-500"><b className="text-emerald-700">{s.roles_good}</b> match you 60%+</span>}
        </div>
        {s.roles.length ? (
          <>
            <RoleTable roles={s.roles.filter((r) => r.score >= 60)} empty="None of their open roles fit your resume well. The others are below." />
            {s.roles.some((r) => r.score < 60) && (
              <details className="mt-2">
                <summary className="btn-link cursor-pointer list-none text-[13px]">Other roles at {s.name} ({s.roles.filter((r) => r.score < 60).length})</summary>
                <div className="mt-2"><RoleTable roles={s.roles.filter((r) => r.score < 60)} /></div>
              </details>
            )}
          </>
        ) : <p className="text-[13.5px] text-slate-500">{s.careers_url ? "No roles read from their careers page yet. It is checked again within a day." : "No careers page found. Email them directly."}{s.fresher_signal ? " Their careers page mentions interns or freshers." : ""}</p>}
      </section>

      {/* why */}
      <section className="mt-6 grid gap-5 sm:grid-cols-2">
        <div>
          <h3 className="mb-2 text-[12px] font-semibold uppercase tracking-wide text-slate-500">What they work on</h3>
          {bars.map(([l, v]) => (
            <div key={l} className="mb-1.5 grid grid-cols-[5.5rem_1fr] items-center gap-2 text-[12.5px] text-slate-600">
              <span>{l}</span><div className="h-1.5 overflow-hidden rounded-full bg-slate-100"><div className="h-full rounded-full bg-slate-700" style={{ width: `${Math.max(2, v * 100)}%` }} /></div>
            </div>
          ))}
          <p className="mt-1 text-[11.5px] text-slate-400">From the words on their own site.</p>
        </div>
        <div>
          <h3 className="mb-2 text-[12px] font-semibold uppercase tracking-wide text-slate-500">Chance to hear back</h3>
          <div className="text-[22px] font-semibold tabular-nums text-slate-900">{s.reach}<span className="text-[13px] font-normal text-slate-400">/100</span></div>
          <ul className="mt-1 space-y-0.5 text-[12.5px] text-slate-600">{s.reach_why.map((w) => <li key={w}>· {w}</li>)}</ul>
          <p className="mt-1 text-[11.5px] text-slate-400">An estimate from what their site shows, not a promise.</p>
        </div>
      </section>
      <p className="mt-6 text-[11.5px] text-slate-400">Read from their website {s.read_at ? new Date(s.read_at).toLocaleDateString([], { day: "numeric", month: "short" }) : ""}. Found via {s.sources.split(",").map((x) => x.replace("startup:", "").replace("commoncrawl:", "").replace("_", " ")).join(", ")}.</p>
    </div>
  );
}

// ---------------------------------------------------------------- roles table (match, title, place, posted)
function RoleTable({ roles, empty }) {
  if (!roles.length) return <p className="rounded-xl bg-slate-50 px-3 py-2.5 text-[13px] text-slate-500">{empty}</p>;
  return (
    <div className="overflow-hidden rounded-xl border border-slate-200">
      {roles.map((r) => (
        <a key={r.id} href={r.url} target="_blank" rel="noreferrer" className="group flex items-center gap-3 border-b border-slate-100 px-3 py-2.5 last:border-0 hover:bg-slate-50">
          <span className={`w-12 shrink-0 rounded-md py-1 text-center text-[12.5px] font-semibold tabular-nums ring-1 ring-inset ${scoreTone(r.score)}`}>{r.score}%</span>
          <div className="min-w-0 flex-1">
            <div className="truncate text-[14px] font-medium text-slate-800 group-hover:text-slate-950">{r.title}</div>
            <div className="truncate text-[12px] text-slate-500">
              {r.location || "Location not given"}{r.kind === "internship" ? " · Internship" : ""}
              {" · "}{r.posted_at ? `posted ${when(r.posted_at)}` : `seen ${when(r.first_seen)}`}
            </div>
          </div>
          <span className="hidden shrink-0 items-center gap-1 text-[12.5px] font-medium text-slate-500 group-hover:text-slate-900 sm:inline-flex">Apply <ArrowUpRight className="h-3.5 w-3.5" /></span>
        </a>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- one startup card
function Card({ s, onOpen }) {
  const best = s.roles[0];
  return (
    <button onClick={onOpen} className="group flex h-full flex-col rounded-xl border border-slate-200 bg-white p-4 text-left transition hover:-translate-y-px hover:border-slate-300 hover:shadow-md">
      <div className="flex items-start gap-3">
        <Mark name={s.name} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <span className="truncate text-[15px] font-semibold text-slate-900">{s.name}</span>
            {s.user_state ? <span className="shrink-0 rounded bg-slate-900 px-1.5 py-px text-[10.5px] font-medium text-white">{STATE_LABEL[s.user_state]}</span>
              : s.applied && <span className="shrink-0 rounded bg-emerald-600 px-1.5 py-px text-[10.5px] font-medium text-white">Applied</span>}
          </div>
          <div className="mt-0.5 flex items-center gap-1 text-[12.5px] text-slate-500"><MapPin className="h-3 w-3 shrink-0" /><span className="truncate">{[s.city || s.district, s.state].filter(Boolean).join(", ") || "Location not on their site"}</span></div>
        </div>
      </div>
      <p className="mt-2.5 line-clamp-2 min-h-[2.6em] text-[13px] leading-snug text-slate-600">{s.about || host(s.website)}</p>
      <div className="mt-2.5 flex flex-wrap gap-1">
        {tags(s).map((t) => <span key={t} className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[11.5px] text-slate-600">{t}</span>)}
        {s.fresher_signal ? <span className="rounded-md bg-sky-50 px-1.5 py-0.5 text-[11.5px] text-sky-700">Interns / freshers</span> : null}
      </div>
      <div className="mt-auto grid grid-cols-3 gap-2 border-t border-slate-100 pt-3 text-[12px]">
        <div><div className={`font-semibold tabular-nums ${s.roles_count ? "text-slate-900" : "text-slate-300"}`}>{s.roles_count || "—"}</div><div className="text-slate-500">open roles</div></div>
        <div><div className={`font-semibold tabular-nums ${s.roles_good ? "text-emerald-700" : "text-slate-300"}`}>{s.roles_good || "—"}</div><div className="text-slate-500">for you</div></div>
        <div><div className={`font-semibold ${s.emails.length ? "text-slate-900" : "text-slate-300"}`}>{s.emails.length ? (s.emails[0].kind === "careers" ? "HR" : "Yes") : "—"}</div><div className="text-slate-500">email</div></div>
      </div>
      {best && best.score >= 60 && <div className="mt-2.5 truncate rounded-lg bg-emerald-50/70 px-2.5 py-1.5 text-[12px] text-emerald-800"><b className="tabular-nums">{best.score}%</b> · {best.title}</div>}
    </button>
  );
}

// ---------------------------------------------------------------- the page
const EMPTY = { q: "", state: "south", district: "", email: false, hiring: false, fresher: false, open: false, all: false, sort: "best" };

export default function Startups({ api, isStatic, toast, P }) {
  const [d, setD] = useState(null);
  const [prof, setProf] = useState(null);
  const [appliedOpen, setAppliedOpen] = useState(false);
  const [days, setDays] = useState(() => +(sessionStorage.getItem("is_days") || 30));
  useEffect(() => sessionStorage.setItem("is_days", days), [days]);
  const [focus, setFocus] = useState(() => sessionStorage.getItem("is_st_focus") || "ai");
  const [f, setF] = useState(() => { try { return { ...EMPTY, ...JSON.parse(sessionStorage.getItem("is_st_f") || "{}") }; } catch { return EMPTY; } });
  const [sel, setSel] = useState(null);
  const [show, setShow] = useState(36);
  useEffect(() => { api.get("/api/startups").then(setD).catch(() => setD({ startups: [], counts: {} })); api.get("/api/candidate").then(setProf).catch(() => {}); }, [api]);
  useEffect(() => { sessionStorage.setItem("is_st_focus", focus); sessionStorage.setItem("is_st_f", JSON.stringify(f)); setShow(36); }, [focus, f]);
  const close = useCallback(() => setSel(null), []);

  // fresher roles from the last month (or two) only; counts follow the window
  const [shTick, setShTick] = useState(0);  // marks from the other computers (store.js startupMarks)
  useEffect(() => { const u = () => setShTick((t) => t + 1); addEventListener("is-shared", u); return () => removeEventListener("is-shared", u); }, []);
  const all = useMemo(() => {
    const cut = Date.now() - days * 864e5;
    const sm = startupMarks.latest();
    return (d?.startups || []).map((s0) => {
      const x = sm[s0.key];
      const s = x && x.at > (Date.parse(s0.user_at || "") || 0) ? { ...s0, user_state: x.state, user_at: x.state ? new Date(x.at).toISOString() : "", user_by: x.by } : s0;
      const rs = (s.roles || []).filter((r) => (new Date(r.posted_at || r.first_seen).getTime() || 0) >= cut);
      return { ...s, roles: rs, roles_count: rs.length, roles_good: rs.filter((r) => r.score >= 60).length, best_role: rs.length ? Math.max(...rs.map((r) => r.score)) : 0 };
    });
  }, [d, days, shTick]);
  const real = f.all ? all : all.filter((s) => s.genuine);
  const inState = (s) => f.state === "all" || (f.state === "south" ? STATES.includes(s.state) : s.state === f.state);
  // startups you emailed / applied to / heard back from live on their own tab, so the list shows only new ones
  const cos = useMemo(() => appliedCos(), [shTick]);  // applied on the Jobs / Companies pages or another computer
  const approached = (s) => !!s.applied || ["emailed", "applied", "replied"].includes(s.user_state) || !!cos.find(s.name, s.key);
  const appliedList = all.filter(approached).sort((a, b) => ((b.applied?.at || b.user_at || "") > (a.applied?.at || a.user_at || "") ? 1 : -1));
  const base = real.filter((s) => !approached(s) && FOCUS[focus].test(s));
  const stateCounts = useMemo(() => { const c = {}; base.forEach((s) => { c[s.state || ""] = (c[s.state || ""] || 0) + 1; }); return c; }, [d, focus, f.all]);  // eslint-disable-line react-hooks/exhaustive-deps
  const districts = useMemo(() => {
    const c = {};
    base.filter(inState).forEach((s) => { if (s.district) c[s.district] = (c[s.district] || 0) + 1; });
    return Object.entries(c).sort((a, b) => b[1] - a[1]);
  }, [d, focus, f.state, f.all]);  // eslint-disable-line react-hooks/exhaustive-deps
  const list = base.filter((s) => inState(s) && (!f.district || s.district === f.district)
    && (!f.q || `${s.name} ${s.about} ${s.city} ${s.district} ${s.tags || ""} ${s.roles.map((r) => r.title).join(" ")}`.toLowerCase().includes(f.q.toLowerCase()))
    && (!f.email || s.emails.length) && (!f.hiring || s.roles_count) && (!f.fresher || s.fresher_signal)
    && (!f.open || !["emailed", "applied", "replied", "skip"].includes(s.user_state)) && s.user_state !== (f.open ? "skip" : "__"))
    .sort({ best: (a, b) => bet(b, focus) - bet(a, focus), reach: (a, b) => b.reach - a.reach, fit: (a, b) => FOCUS[focus].score(b) - FOCUS[focus].score(a),
      roles: (a, b) => b.roles_good - a.roles_good || b.roles_count - a.roles_count, name: (a, b) => a.name.localeCompare(b.name) }[f.sort]);
  const cur = sel ? all.find((s) => s.key === sel) : null;
  const setState = (s, st) => {
    setD({ ...d, startups: d.startups.map((x) => (x.key === s.key ? { ...x, user_state: st, user_at: st ? new Date().toISOString() : "" } : x)) });
    startupMarks.set(s.key, st, s.name, s.website || (s.key.includes(".") ? `https://${s.key}` : ""));  // shared with the other computers (the website), kept for the hourly run
    setShTick((t) => t + 1);
    if (!isStatic) api.post(`/api/startups/${encodeURIComponent(s.key)}/state`, { state: st }).catch(() => toast && toast("Couldn't save. Is the app running?"));
  };
  const reading = d?.counts?.new || 0;
  const contacted = appliedList.length;
  const chip = (k, l, n) => <button onClick={() => setF({ ...f, [k]: !f[k] })} className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-[13px] transition ${f[k] ? "border-slate-900 bg-slate-900 text-white" : "border-slate-200 bg-white text-slate-600 hover:border-slate-400"}`}>{f[k] && <Check className="h-3.5 w-3.5" />}{l}{n != null && <span className={f[k] ? "text-slate-300" : "text-slate-400"}>{n}</span>}</button>;

  // charts: where (state, then district inside one state) and what they do; a click filters
  const placeBars = f.state === "south" || f.state === "all"
    ? Object.entries(stateCounts).filter(([k]) => k && (f.state === "all" || STATES.includes(k))).sort((a, b) => (b[0] === "Tamil Nadu") - (a[0] === "Tamil Nadu") || b[1] - a[1])
      .map(([k, n]) => ({ k, label: k, n, tone: k === "Tamil Nadu" ? "bg-emerald-600" : undefined }))
    : districts.map(([k, n]) => ({ k, label: k, n }));
  const pickPlace = (k) => (f.state === "south" || f.state === "all" ? setF({ ...f, state: k || "south", district: "" }) : setF({ ...f, district: k }));
  const inPlace = real.filter(inState);
  const focusBars = Object.entries(FOCUS).filter(([k]) => k !== "best").map(([k, v]) => ({ k, label: v.label, n: inPlace.filter(v.test).length }));
  const steps = [
    { label: "Startups with hiring signs", n: base.filter(inState).length },
    { label: "…with an email to write to", n: base.filter(inState).filter((s) => s.emails.length).length, onClick: () => setF({ ...f, email: !f.email }) },
    { label: "…with open roles read", n: base.filter(inState).filter((s) => s.roles_count).length, tone: "bg-slate-500", onClick: () => setF({ ...f, hiring: !f.hiring }) },
    { label: "…with a role matching you 60%+", n: base.filter(inState).filter((s) => s.roles_good).length, tone: "bg-emerald-600", onClick: () => setF({ ...f, sort: "roles" }) },
  ];

  return (
    <div className="mx-auto max-w-[1240px]">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[26px] font-semibold tracking-tight text-slate-900">Startups</h1>
          <p className="mt-1 max-w-2xl text-[14px] text-slate-500">Indian startups whose own websites were read: what they do, where, who to email and what's open. Only ones with real hiring signs are shown: open roles, a careers page or a careers inbox. Roles listed are fresher / intern roles in AI, data and software from the last {days === 30 ? "month" : "2 months"}.</p>
        </div>
        {d && (
          <div className="flex gap-6 text-right">
            {[[real.length, f.all ? "startups" : "hiring signs"], [all.length, "read in all"], [all.reduce((n, s) => n + s.roles_good, 0), "roles for you"], [contacted, "contacted"]].map(([n, l]) => (
              <div key={l}><div className="text-[20px] font-semibold tabular-nums text-slate-900">{n.toLocaleString("en-IN")}</div><div className="text-[12px] text-slate-500">{l}</div></div>
            ))}
          </div>
        )}
      </div>
      {reading > 0 && <p className="mt-3 flex items-center gap-2 rounded-lg bg-sky-50 px-3 py-2 text-[13px] text-sky-800"><span className="h-2 w-2 animate-pulse rounded-full bg-sky-500" />Reading {reading.toLocaleString("en-IN")} more startup websites now. Reload later for more.</p>}

      {/* focus */}
      <div className="no-bar mt-6 flex gap-1 overflow-x-auto border-b border-slate-200">
        {Object.entries(FOCUS).map(([k, v]) => (
          <button key={k} onClick={() => setFocus(k)} className={`-mb-px whitespace-nowrap border-b-2 px-3 pb-2.5 text-[14px] font-medium transition ${focus === k ? "border-slate-900 text-slate-900" : "border-transparent text-slate-500 hover:text-slate-800"}`}>
            {v.label}<span className="ml-1.5 tabular-nums text-slate-400">{d ? real.filter(v.test).length : "…"}</span>
          </button>
        ))}
      </div>

      {/* charts */}
      {d && (
        <div className="mt-5 grid gap-3 md:grid-cols-3">
          <Bars title={f.state === "south" || f.state === "all" ? "Where (click a state)" : `Districts in ${f.state}`} items={placeBars}
            active={f.state === "south" || f.state === "all" ? "" : f.district} onPick={pickPlace} max={7}
            note={f.state !== "south" && f.state !== "all" ? <button className="underline" onClick={() => setF({ ...f, state: "south", district: "" })}>Back to all South India</button> : null} />
          <Bars title="What they work on (click to switch)" items={focusBars} active={focus === "best" ? "" : focus} onPick={(k) => setFocus(k || "best")} />
          <Funnel steps={steps} />
        </div>
      )}

      {/* filters */}
      <div className="mt-5 flex flex-wrap items-center gap-2">
        <div className="relative min-w-[220px] flex-1">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <input value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} placeholder="Search name, city, role, technology" className="input !pl-9" />
        </div>
        <select value={f.state} onChange={(e) => setF({ ...f, state: e.target.value, district: "" })} className="input !w-auto cursor-pointer max-sm:!w-full">
          <option value="south">South India{d ? ` (${STATES.reduce((n, s) => n + (stateCounts[s] || 0), 0)})` : ""}</option>
          {STATES.map((s) => <option key={s} value={s}>{s}{d ? ` (${stateCounts[s] || 0})` : ""}</option>)}
          <option value="all">All India{d ? ` (${base.length})` : ""}</option>
          {Object.entries(stateCounts).filter(([s]) => s && !STATES.includes(s)).sort((a, b) => b[1] - a[1]).map(([s, n]) => <option key={s} value={s}>{s} ({n})</option>)}
        </select>
        <select value={f.district} onChange={(e) => setF({ ...f, district: e.target.value })} className="input !w-auto cursor-pointer max-sm:!w-full" disabled={!districts.length}>
          <option value="">All districts</option>
          {districts.map(([k, n]) => <option key={k} value={k}>{k} ({n})</option>)}
        </select>
        <select value={days} onChange={(e) => setDays(+e.target.value)} className="input !w-auto cursor-pointer max-sm:!w-full" title="Only fresher / intern roles posted in this time">
          <option value={30}>Roles from the last month</option><option value={60}>Last 2 months</option>
        </select>
        <select value={f.sort} onChange={(e) => setF({ ...f, sort: e.target.value })} className="input !w-auto cursor-pointer max-sm:!w-full">
          <option value="best">Best bets</option><option value="roles">Most roles for me</option><option value="reach">Chance to hear back</option>
          <option value="fit">Closest to {FOCUS[focus].label}</option><option value="name">A–Z</option>
        </select>
      </div>
      <div className="mt-2.5 flex flex-wrap items-center gap-2">
        {chip("hiring", "Has open roles")}{chip("email", "Has an email")}{chip("fresher", "Takes interns / freshers")}
        {chip("all", "Show all, even without hiring signs")}
        {JSON.stringify(f) !== JSON.stringify(EMPTY) && <button onClick={() => setF(EMPTY)} className="btn-link ml-1 text-[13px]">Clear</button>}
        <span className="ml-auto text-[13px] text-slate-500">{d ? `${list.length.toLocaleString("en-IN")} startups` : "Loading startups…"}</span>
      </div>

      {!d && <div className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{[0, 1, 2, 3, 4, 5].map((i) => <div key={i} className="h-48 animate-pulse rounded-xl bg-white" />)}</div>}
      {d && appliedList.length > 0 && (
        <details className="group mt-4 rounded-xl border border-emerald-200 bg-emerald-50/40" open={appliedOpen} onToggle={(e) => setAppliedOpen(e.currentTarget.open)}>
          <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-3 text-[14px] font-medium text-emerald-900">
            <Check className="h-4 w-4" /> Applied or emailed: {appliedList.length} startup{appliedList.length > 1 ? "s" : ""}
            <span className="font-normal text-emerald-800/70">(kept out of the list below, so only new ones show there)</span>
            <ChevronDown className="ml-auto h-4 w-4 transition group-open:rotate-180" />
          </summary>
          <div className="grid gap-3 px-4 pb-4 sm:grid-cols-2 lg:grid-cols-3">
            {appliedList.map((s) => <Card key={s.key} s={s} onOpen={() => setSel(s.key)} />)}
          </div>
        </details>
      )}
      {d && (list.length ? (
        <>
          <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {list.slice(0, show).map((s) => <Card key={s.key} s={s} onOpen={() => setSel(s.key)} />)}
          </div>
          {list.length > show && <button onClick={() => setShow(show + 36)} className="btn-ghost mx-auto mt-5 flex">Show more ({(list.length - show).toLocaleString("en-IN")} left)</button>}
        </>
      ) : <div className="mt-4 rounded-xl border border-dashed border-slate-300 bg-white px-6 py-14 text-center text-[14px] text-slate-500">No startups match these filters{reading ? " yet. More are being read now." : "."}</div>)}

      <Modal open={!!cur} onClose={close}>
        {cur && <Detail s={cur} focus={focus} prof={prof} P={P} onState={setState} toast={toast} />}
      </Modal>
    </div>
  );
}
