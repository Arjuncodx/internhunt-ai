import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle, ArrowRight, ArrowUpRight, Briefcase, Check, CheckCircle2, ChevronDown, Clock, Copy, Download,
  ExternalLink, EyeOff, FileText, GraduationCap, Info, Lock, Mail, MapPin, MessageSquare, Plus, Puzzle,
  RefreshCw, Search, Send, Sparkles, Trash2, Upload, User, Wallet, X, Zap,
} from "lucide-react";
import { DOC_TAGS, IMPORTANT, LS, SECTIONS, askExt, b64Url, extVersion, files, marks, postExt, profileSync, shared, startupMarks, toB64, who, appliedCos, coName } from "./store.js";
import Find from "./Find.jsx";
import { Facts, HowLine, JobRow, KIND, Logo, MainButton, Match, daysOld, isRemote, placeOf, stage } from "./jobui.jsx";
import CareersBoard from "./CareersBoard.jsx";
import Companies, { NotificationBell, ResumeProfile } from "./Intel.jsx";
import Startups from "./Startups.jsx";

// ================================================================ data
// STATIC = the website built by GitHub (and shown by start.bat on localhost). All data comes from data.enc, unlocked
// in the browser with your password. Sending happens in Gmail; "I applied" / "not interested" / answers are shared
// at once with everyone using the website (store.js `shared`) and the hourly search picks them up from there.
export const STATIC = import.meta.env.VITE_STATIC === "1";
export const DATA = { pages: null };
const meta = () => (DATA.pages || {})._meta || {};

const j = async (r) => {
  if (r.status === 401) { location.reload(); return new Promise(() => {}); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || data.message || `HTTP ${r.status}`);
  return data;
};
const api = STATIC ? {
  get: (u) => {
    const d = DATA.pages || {};
    if (u in d) return Promise.resolve(structuredClone(d[u]));
    return Promise.reject(new Error("not available"));
  },
  post: () => Promise.reject(new Error("read-only")),
} : {
  get: (u) => fetch(u).then(j),
  post: (u, body) => fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }).then(j),
};

// ================================================================ helpers
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleDateString([], { day: "numeric", month: "short" }) : "");
const fmtTime = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "");
const ago = (iso) => {
  if (!iso) return "";
  const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m} min ago`;
  if (m < 1440) return `${Math.round(m / 60)} h ago`;
  return `${Math.round(m / 1440)} days ago`;
};

function CopyBtn({ text, label = "Copy", cls = "btn-ghost" }) {
  const [ok, setOk] = useState(false);
  return (
    <button className={cls} onClick={(e) => { e.stopPropagation(); navigator.clipboard.writeText(text || ""); setOk(true); setTimeout(() => setOk(false), 1500); }}>
      {ok ? <Check className="h-4 w-4 text-emerald-600" /> : <Copy className="h-4 w-4" />} {ok ? "Copied" : label}
    </button>
  );
}

function Toast({ msg, onDone }) {
  useEffect(() => { if (msg) { const t = setTimeout(onDone, 6500); return () => clearTimeout(t); } }, [msg, onDone]);
  if (!msg) return null;
  return <div className="fade fixed bottom-6 left-1/2 z-50 w-[min(560px,92vw)] -translate-x-1/2 rounded-2xl bg-ink px-5 py-3.5 text-sm leading-relaxed text-white shadow-xl">{msg.text}</div>;
}

const Loading = () => <div className="py-20 text-center text-sm text-slate-400">Loading…</div>;

function PageHead({ title, sub, right }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
      <div><h1 className="text-[26px] font-bold tracking-tight text-slate-900">{title}</h1>{sub && <p className="mt-1 max-w-2xl text-slate-500">{sub}</p>}</div>
      {right}
    </div>
  );
}

// ================================================================ profile + documents + extension sync
function useProfile() {
  const [base, setBase] = useState(null);           // from your resume (master.yaml) + saved answers
  const [edits, setEdits] = useState(() => LS.get("is_profile", {}));
  const [custom, setCustom] = useState(() => LS.get("is_custom", null));
  const [docs, setDocs] = useState([]);
  const [ext, setExt] = useState(extVersion());
  const [learned, setLearned] = useState({});

  useEffect(() => {
    api.get("/api/autofill").then(setBase).catch(() => setBase({ profile: {}, from_resume: [], custom: [], jobs: [] }));
    files.all().then(setDocs).catch(() => {});
    const t = setInterval(() => setExt(extVersion()), 1500);
    return () => clearInterval(t);
  }, []);

  const profile = useMemo(() => ({ ...(base?.profile || {}), ...edits }), [base, edits]);
  const qa = custom ?? base?.custom ?? [];
  const resume = docs.find((d) => d.id === "resume") || (base?.resume ? { ...base.resume, cloud: true, type: "application/pdf" } : null);
  const others = docs.filter((d) => d.id !== "resume");
  const covers = useMemo(() => Object.fromEntries((base?.jobs || []).map((x) => [x.id, x.cover])), [base]);

  const sync = useCallback(() => {
    if (!base || !extVersion()) return;
    postExt({
      type: "sync", profile, custom: qa, jobs: base.jobs || [],
      resume: resume ? { name: resume.name, b64: resume.b64, type: resume.type || "application/pdf" } : null,
      docs: others.map((d) => ({ name: d.name, tag: d.tag, b64: d.b64, type: d.type })),
    });
  }, [base, profile, qa, resume, others]);
  useEffect(() => { sync(); }, [sync, ext]);
  useEffect(() => { if (ext) askExt({ type: "get" }, "state").then((s) => s && setLearned(s.learned || {})); }, [ext]);

  // shared with everyone using the website: every change goes online 2 seconds after you stop typing
  const timer = useRef(null);
  const changed = () => {
    profileSync.touch();
    clearTimeout(timer.current);
    timer.current = setTimeout(() => profileSync.push().catch(() => {}), 2000);
  };

  return {
    ready: !!base, base, profile, qa, resume, others, covers, ext, learned,
    save: (e) => { const n = { ...edits, ...e }; setEdits(n); LS.set("is_profile", n); changed(); },
    reset: (k) => { const n = { ...edits }; delete n[k]; setEdits(n); LS.set("is_profile", n); changed(); },
    setQa: (list) => { setCustom(list); LS.set("is_custom", list); changed(); },
    // the newest shared profile (from the sync loop in App): take it if it is newer than this computer's
    fromShared: (r) => {
      const at = profileSync.at();
      if (!at) {  // first time on this computer: join what is shared, keep anything only this computer has
        const mine = LS.get("is_profile", {}), myQa = LS.get("is_custom", null);
        const p = { ...(r?.profile || {}) };
        let c = r ? (r.custom ?? null) : myQa, extra = false;
        for (const [k, v] of Object.entries(mine)) if (String(v ?? "").trim() && !String(p[k] ?? "").trim()) { p[k] = v; extra = true; }
        if (r && myQa?.length) {
          const have = new Set((c || []).map((x) => x.q.toLowerCase()));
          const add = myQa.filter((x) => !have.has(x.q.toLowerCase()));
          if (add.length) { c = [...(c || []), ...add]; extra = true; }
        }
        profileSync.take(p, c, r?.at || 1);
        setEdits(p); setCustom(c);
        if (extra || (!r && (Object.keys(mine).length || myQa?.length))) changed();
        return !!r;
      }
      if (!r || (r.at || 0) <= at) return false;
      profileSync.take(r.profile, r.custom, r.at);
      setEdits(r.profile || {}); setCustom(r.custom ?? null);
      return true;
    },
    addFile: async (f) => { await files.put(f); setDocs(await files.all()); },
    delFile: async (id) => { await files.del(id); setDocs(await files.all()); },
    forget: (key) => askExt({ type: "forget", key }, "state").then((s) => s && setLearned(s.learned || {})),
    // one file with everything on this page, to give to someone who applies with you (or to move to a new PC)
    exportAll: async () => {
      const have = new Set(qa.map((x) => x.q.toLowerCase()));
      const fromExt = Object.entries(learned).filter(([k]) => !have.has(k.toLowerCase())).map(([q, a]) => ({ q, a: String(a) }));
      const data = { app: "internsearch-profile", version: 1, at: new Date().toISOString(),
        profile: edits, custom: [...qa, ...fromExt], files: await files.all() };
      const url = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: "application/json" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = `internsearch-profile-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
    },
    importAll: async (file) => {
      const data = JSON.parse(await file.text());
      if (data.app !== "internsearch-profile") throw new Error("not an InternSearch profile file");
      setEdits(data.profile || {}); LS.set("is_profile", data.profile || {});
      setCustom(data.custom || []); LS.set("is_custom", data.custom || []);
      changed();
      for (const f of await files.all()) await files.del(f.id);
      for (const f of data.files || []) await files.put(f);
      setDocs(await files.all());
      return (data.files || []).length;
    },
  };
}

// ================================================================ actions (same buttons on the PC app and the GitHub site)
function useActions(toast, reload, P) {
  return {
    apply: async (r) => {  // open the job page; the extension fills the form there
      marks.opened(r.id);
      const job = { id: r.id, title: r.title, company: r.company, url: r.url, cover: P.covers[r.id] || P.profile.why_hire || "" };
      if (extVersion()) await askExt({ type: "open", job }, "expecting", 800);
      window.open(r.url, "_blank");
      toast(extVersion()
        ? "Opened in a new tab. A purple InternSearch box there shows each step: open the form, it fills itself, you check and press their Submit. It is marked Applied by itself once their site confirms."
        : "Opened in a new tab. Install the Autofill extension (Autofill page): it fills the form and marks the job Applied when you submit.");
      reload();
    },
    applied: (r) => {
      if (!STATIC) return api.post(`/api/jobs/${r.id}/status`, { user_status: "applied" }).then(() => { toast("Marked as applied."); reload(); });
      marks.set(r.id, "applied", r.code, {}, r); toast("Marked as applied."); reload();
    },
    notYet: (r) => { marks.unopen(r.id); toast("Moved back to the list."); reload(); },
    compose: (r) => {  // an HR email with no email written yet: open Gmail with one ready (attach the resume there)
      marks.opened(r.id);
      const name = P.profile.full_name || "";
      const body = `Hi,

I'd like to apply for the ${r.title} role at ${r.company}.

${P.covers[r.id] || P.profile.why_hire || ""}

My resume is attached. Thank you for considering my application.

${name}
${P.profile.phone_local || ""}
${P.profile.linkedin || ""}`;
      const u = `https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(r.contact_email)}&su=${encodeURIComponent(`Application for ${r.title}${name ? ` - ${name}` : ""}`)}&body=${encodeURIComponent(body)}`;
      window.open(u, "_blank");
      toast("Gmail opened with the email written. Attach your resume (paperclip), read it, press Send. InternSearch sees the sent email within the hour and moves the job to Applied.");
      reload();
    },
    skip: (r) => {
      if (!STATIC) return api.post(`/api/jobs/${r.id}/skip`).then(() => { toast("Hidden."); reload(); });
      marks.set(r.id, "skipped", r.code, {}, r); toast("Hidden. It won't show again."); reload();
    },
    send: (r) => {
      if (STATIC) {
        window.open(r.draft_url, "_blank");
        marks.opened(r.id);
        toast(`Gmail opened your drafts. Open the email to ${r.contact_email}, read it, press Send. InternSearch notices within the hour.`);
        return;
      }
      if (!confirm(`Send this application to ${r.contact_email} now?`)) return;
      api.post(`/api/jobs/${r.id}/approve`).then((x) => { toast(x.message || "Sending now."); reload(); }).catch((e) => toast(e.message));
    },
    answer: (r, answers) => {
      const filled = r.needs_info.map((q, i) => [q, i, (answers[i] || "").trim()]).filter(([, , v]) => v);
      if (!filled.length) return toast("Type an answer first.");
      if (STATIC) {
        marks.set(r.id, "answered", r.code, { answers: Object.fromEntries(filled.map(([, i, v]) => [i + 1, v])) }, r);
        toast("Saved for everyone. Within the hour the application is rewritten with your answer.");
        return reload();
      }
      return api.post(`/api/jobs/${r.id}/answer`, { answers: Object.fromEntries(filled.map(([q, , v]) => [q, v])) })
        .then(() => { toast("Saved. The application is being rewritten with your answer."); reload(); });
    },
  };
}

// ================================================================ Home: what InternSearch did, and what is waiting for you
function Flow({ n, title, text, tone, onClick, cta }) {
  return (
    <button onClick={onClick} disabled={!onClick} className={`card flex min-w-0 flex-1 flex-col p-4 text-left transition ${onClick ? "hover:border-brand-300 hover:shadow-md" : "cursor-default"}`}>
      <div className={`text-2xl font-bold tabular-nums ${tone}`}>{n}</div>
      <div className="mt-0.5 font-semibold text-slate-900">{title}</div>
      <div className="mt-1 text-[13px] leading-snug text-slate-500">{text}</div>
      {cta && <div className="mt-auto pt-2 text-[13px] font-semibold text-brand-600">{cta} →</div>}
    </button>
  );
}

function Home({ jobs, ov, stats, P, act, go, opened, pending }) {
  if (!jobs) return <Loading />;
  const open = jobs.filter((r) => stage(r, opened[r.id]) !== "applied");
  const emails = open.filter((r) => stage(r) === "email");
  const qs = open.filter((r) => stage(r) === "question");
  const started = open.filter((r) => stage(r, opened[r.id]) === "opened");
  const hr = open.filter((r) => r.how === "email" && stage(r) === "apply");
  const applied = jobs.filter((r) => stage(r) === "applied").length;
  const todo = emails.length + qs.length + started.length;
  const fresh = [...open].filter((r) => daysOld(r) <= 2).sort((a, b) => (!!a.co_applied) - (!!b.co_applied) || (a.est - b.est) || (b.score ?? 0) - (a.score ?? 0));
  const best = (fresh.length >= 4 ? fresh : open).filter((r) => r.kind === "internship").slice(0, 6);
  const missing = IMPORTANT.filter((k) => !String(P.profile[k] || "").trim());
  const steps = [
    { done: !!P.ext, title: "Install the Autofill extension", text: "Application forms fill themselves, and it notices when you submit (so Applied updates by itself).", go: "autofill", cta: "Set up (2 min)" },
    { done: missing.length === 0, title: "Complete your profile", text: missing.length ? `Missing: ${missing.slice(0, 4).map((k) => SECTIONS.flatMap((s) => s[1]).find((f) => f[0] === k)?.[1].toLowerCase()).join(", ")}${missing.length > 4 ? "…" : ""}` : "Everything forms usually ask is filled in.", go: "profile", cta: "Fill in" },
    { done: !!P.resume, title: "Resume ready", text: P.resume ? `${P.resume.name} is attached to forms and emails.` : "Upload your resume PDF.", go: "profile", cta: "Upload" },
  ];
  const errs = (() => {
    const ev = ov?.events || [];
    const start = ev.findIndex((e) => e.text === "Hourly run started");
    return [...new Set(ev.slice(0, start === -1 ? ev.length : start + 1).filter((e) => e.kind === "error").map((e) => e.text))].slice(0, 2);
  })();
  return (
    <div className="fade space-y-6">
      <PageHead title={`Hi ${P.profile.first_name || ""} 👋`} sub="New internships and fresher jobs are added every hour. Fake, pay-to-join and old (over 30 days) ones are removed." />
      {errs.length > 0 && (
        <div className="card border-rose-200 bg-rose-50 p-4">
          <div className="flex items-center gap-2 font-semibold text-rose-800"><AlertTriangle className="h-5 w-5" /> The last search had a problem</div>
          {errs.map((t) => <p key={t} className="mt-1 text-sm text-rose-900">{t}</p>)}
        </div>
      )}

      <section className="card p-5">
        <h2 className="mb-3 text-lg font-semibold">How to use this site</h2>
        <ol className="space-y-2">
          {[
            ["Find a role", `Jobs has ${open.length} internships and fresher jobs from the last 30 days. Startups and Companies list more, straight from company websites.`, "find", "Open Jobs"],
            ["Check it isn't taken", "Look in Applied first. If the company is there, one of you already applied, so pick another.", "applied", "Open Applied"],
            ["Apply", "Press Apply to open their form (the Autofill extension fills it), or email the HR address shown.", "todo", todo ? `To do (${todo})` : "Open To do"],
            ["Press “Mark applied”", "Do this right after you apply. It shows up in Applied for everyone, so nobody applies there twice.", "applied", `Applied (${applied})`],
          ].map(([t, x, g, cta], i) => (
            <li key={t} className="flex items-center gap-3 rounded-xl bg-slate-50 px-4 py-3">
              <div className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-slate-900 text-sm font-bold text-white">{i + 1}</div>
              <div className="min-w-0 flex-1"><div className="font-medium text-slate-900">{t}</div><div className="text-sm text-slate-500">{x}</div></div>
              <button className="btn-primary !py-1.5 shrink-0" onClick={() => go(g)}>{cta} <ArrowRight className="h-4 w-4" /></button>
            </li>
          ))}
        </ol>
      </section>

      {steps.some((s) => !s.done) && (
        <div className="card p-5">
          <div className="mb-3 font-semibold">Set up once so applying takes seconds</div>
          <div className="space-y-2">
            {steps.map((s, i) => (
              <div key={s.title} className="flex items-center gap-3 rounded-xl bg-slate-50 px-4 py-3">
                <div className={`grid h-7 w-7 shrink-0 place-items-center rounded-full text-sm font-bold ${s.done ? "bg-emerald-500 text-white" : "bg-white text-slate-500 ring-1 ring-slate-200"}`}>{s.done ? <Check className="h-4 w-4" /> : i + 1}</div>
                <div className="min-w-0 flex-1"><div className={`font-medium ${s.done ? "text-slate-400 line-through" : ""}`}>{s.title}</div><div className="truncate text-sm text-slate-500">{s.text}</div></div>
                {!s.done && <button className="btn-primary !py-1.5" onClick={() => go(s.go)}>{s.cta} <ArrowRight className="h-4 w-4" /></button>}
              </div>
            ))}
          </div>
        </div>
      )}


      {todo > 0 && (
        <section>
          <div className="mb-2 flex items-baseline justify-between"><h2 className="text-lg font-semibold">Waiting for you</h2><button className="btn-link" onClick={() => go("todo")}>Open to-do ({todo}) <ArrowRight className="h-4 w-4" /></button></div>
          <div className="card divide-y divide-slate-100 overflow-hidden">{[...emails, ...qs, ...started].slice(0, 4).map((r) => <JobRow key={r.id} r={r} act={act} opened={opened[r.id]} />)}</div>
        </section>
      )}
      <section>
        <div className="mb-2 flex items-baseline justify-between"><h2 className="text-lg font-semibold">{fresh.length >= 4 ? "New internships for you (last 2 days)" : "Best internships for you"}</h2><button className="btn-link" onClick={() => go("find")}>See all <ArrowRight className="h-4 w-4" /></button></div>
        {best.length ? <div className="card divide-y divide-slate-100 overflow-hidden">{best.map((r) => <JobRow key={r.id} r={r} act={act} opened={opened[r.id]} />)}</div>
          : <div className="card p-8 text-center text-slate-500">No internships yet. The next hourly search will add some.</div>}
      </section>
      <LearnCard learn={stats?.learn} act={act} />
    </div>
  );
}

// Skills that keep coming up in jobs that fit you but aren't on your profile (hunter/learn.py)
function LearnCard({ learn, act }) {
  const [open, setOpen] = useState("");
  const items = learn?.skills || [];
  if (!items.length) return null;
  const big = Math.max(1, ...items.map((x) => x.jobs));
  return (
    <section>
      <div className="mb-2 flex items-baseline justify-between gap-3">
        <h2 className="flex items-center gap-2 text-lg font-semibold"><GraduationCap className="h-5 w-5 text-brand-600" /> What to learn next</h2>
        <span className="text-xs text-slate-400">from {learn.jobs_read} jobs that fit you (last 45 days)</span>
      </div>
      <div className="card p-5">
        <p className="mb-3 text-sm text-slate-500">Skills these jobs ask for that your profile doesn't show yet. Learning the top one (and putting a project with it on your resume) opens the most doors. Click one to see jobs asking for it.</p>
        <div className="space-y-1.5">
          {items.map((x) => (
            <div key={x.skill}>
              <button onClick={() => setOpen(open === x.skill ? "" : x.skill)}
                className={`grid w-full grid-cols-[8.5rem_1fr_5.5rem] items-center gap-3 rounded-md px-1 py-1 text-left text-sm transition ${open === x.skill ? "bg-slate-100" : "hover:bg-slate-50"}`}>
                <span className="truncate font-medium text-slate-700">{x.skill}</span>
                <span className="h-2 overflow-hidden rounded-full bg-slate-100"><span className="block h-full rounded-full bg-brand-500" style={{ width: `${Math.max(4, (100 * x.jobs) / big)}%` }} /></span>
                <span className="text-right tabular-nums text-slate-500">{x.jobs} job{x.jobs === 1 ? "" : "s"}</span>
              </button>
              {open === x.skill && (
                <div className="mb-2 ml-1 mt-1 space-y-1 border-l-2 border-slate-200 pl-3 text-[13px]">
                  <div className="text-slate-400">{x.required} of them list it as required{x.jobs > x.required ? `, ${x.jobs - x.required} as nice to have` : ""}. For example:</div>
                  {x.examples.map((e) => (
                    <button key={e.id} onClick={() => act.open(e.id)} className="block text-left text-brand-700 hover:underline">{e.title} · {e.company}</button>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

function SyncBar({ n }) {
  // one clear line on every page: are your Applied clicks reaching the others?
  const [err, setErr] = useState(shared.err());
  useEffect(() => { const f = () => setErr(shared.err()); addEventListener("is-share-err", f); return () => removeEventListener("is-share-err", f); }, []);
  if (!n && !err) return null;
  if (!n && err === "offline") return null;
  const broken = err === "refused" || err === "nokey";
  const what = `${n} of your marks (Applied / Not interested)`;
  return (
    <div className={`mx-auto mb-5 flex max-w-5xl flex-wrap items-start gap-3 rounded-xl border p-4 ${broken ? "border-red-200 bg-red-50" : "border-amber-200 bg-amber-50/70"}`}>
      <Info className={`mt-0.5 h-5 w-5 shrink-0 ${broken ? "text-red-600" : "text-amber-600"}`} />
      <div className="min-w-0 flex-1 text-sm leading-relaxed text-slate-700">
        {err === "refused" ? <>
          <b className="text-red-700">Applied is NOT reaching the others right now.</b> GitHub refused this website's sharing key.
          {n ? <> {what} are saved on this device and will upload by themselves once it is fixed.</> : null}
          <div className="mt-1 text-[13px] text-slate-600">To fix (repo owner, once): make a new GitHub token with <b>Issues: Read and write</b> on this repo, save it as the <b>SYNC_TOKEN</b> secret, then run the hourly workflow once.</div>
        </> : err === "nokey" ? <>
          <b className="text-red-700">This copy of the website can't share Applied with the others.</b> {n ? <>{what} are only on this device. </> : null}
          Open the online website (the GitHub link) to mark jobs, so everyone sees them.
        </> : <>
          <b>{what} are waiting to be shared</b> (no internet just now). They upload by themselves.
        </>}
      </div>
    </div>
  );
}

// ================================================================ To do: everything that needs you, in order
function TodoSection({ n, title, text, children, empty }) {
  return (
    <section>
      <div className="mb-2 flex items-start gap-3">
        <div className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-brand-600 text-sm font-bold text-white">{n}</div>
        <div><h2 className="text-lg font-semibold leading-7">{title}</h2><p className="text-sm text-slate-500">{text}</p></div>
      </div>
      {children || <div className="card px-5 py-6 text-sm text-slate-400">{empty}</div>}
    </section>
  );
}

function EmailCard({ r, act }) {
  const p = r.pack;
  const [open, setOpen] = useState(false);
  return (
    <div className="card overflow-hidden">
      <div className="flex cursor-pointer gap-4 px-5 py-4 hover:bg-slate-50/80" onClick={() => act.open(r.id)}>
        <Logo name={r.company} />
        <div className="min-w-0 flex-1">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0"><div className="truncate font-semibold">{r.title}</div><div className="truncate text-sm text-slate-500">{r.company} · via {r.origin}</div></div>
            <Match r={r} />
          </div>
          <div className="mt-2"><Facts r={r} /></div>
        </div>
      </div>
      <div className="border-t border-slate-100 bg-slate-50/60 px-5 py-4">
        <div className="text-sm"><span className="text-slate-500">To:</span> <b>{r.contact_email}</b> <span className="text-slate-500">· your resume is attached</span></div>
        {p && <div className="mt-1 text-sm"><span className="text-slate-500">Subject:</span> {p.subject}</div>}
        {p && <pre className={`mt-2 whitespace-pre-wrap rounded-xl border border-slate-200 bg-white p-3 font-[inherit] text-sm leading-relaxed text-slate-700 ${open ? "" : "line-clamp-4"}`}>{p.email}</pre>}
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <MainButton r={r} st="email" act={act} />
          {p && <button className="btn-ghost" onClick={() => setOpen(!open)}>{open ? "Show less" : "Read the whole email"}</button>}
          <button className="btn-link ml-auto" onClick={() => act.skip(r)}><EyeOff className="h-3.5 w-3.5" /> Don't send</button>
        </div>
      </div>
    </div>
  );
}

function Todo({ jobs, queues, act, opened }) {
  if (!jobs) return <Loading />;
  const open = jobs.filter((r) => stage(r, opened[r.id]) !== "applied");
  const emails = open.filter((r) => stage(r) === "email");
  const qs = open.filter((r) => stage(r) === "question");
  const started = open.filter((r) => stage(r, opened[r.id]) === "opened");
  const hr = open.filter((r) => r.how === "email" && stage(r) === "apply").slice(0, 10);
  return (
    <div className="fade space-y-8">
      <PageHead title="To do" sub="Only things that need you. Do them top to bottom. A job moves to Applied by itself once the company's site confirms your submission, or once you send the email from Gmail." />
      <TodoSection n={1} title={`Emails to HR, ready to send (${emails.length})`}
        text={STATIC ? "Written for you with your resume attached, waiting in your Gmail Drafts. Read it, change anything, press Send in Gmail." : "Written for you with your resume attached. Read it, then press Send."}
        empty="Nothing waiting. When a job has an HR email, the email to them is written within the hour.">
        {emails.length > 0 && <div className="space-y-3">{emails.map((r) => <EmailCard key={r.id} r={{ ...queues[r.id], ...r }} act={act} />)}</div>}
      </TodoSection>
      <TodoSection n={2} title={`Questions to answer (${qs.length})`} text="The job asks something your profile doesn't say (expected stipend, start date…). Answer once; it's reused for other jobs."
        empty="No questions right now.">
        {qs.length > 0 && <div className="card divide-y divide-slate-100 overflow-hidden">{qs.map((r) => <JobRow key={r.id} r={r} act={act} opened={opened[r.id]} />)}</div>}
      </TodoSection>
      <TodoSection n={3} title={`Forms you started but didn't submit (${started.length})`}
        text="You opened these application forms but no submission was seen yet. Press Continue: the form opens and fills itself again; press their Submit button and it moves to Applied by itself."
        empty="None. Press Apply on a job to start one.">
        {started.length > 0 && <div className="card divide-y divide-slate-100 overflow-hidden">{started.map((r) => <JobRow key={r.id} r={r} act={act} opened />)}</div>}
      </TodoSection>
      {hr.length > 0 && (
        <TodoSection n={4} title="HR emails found, email not written yet" text="These posts give an HR email. The email to them is written in the coming hourly runs; you can also write it yourself now.">
          <div className="card divide-y divide-slate-100 overflow-hidden">{hr.map((r) => <JobRow key={r.id} r={r} act={act} opened={opened[r.id]} />)}</div>
        </TodoSection>
      )}
    </div>
  );
}

// ================================================================ Applied
function Applied({ apps, jobs, act }) {
  // Every company you or the others applied to or emailed, from every page and every computer, in one list.
  const [all, setAll] = useState(null);
  const [tick, setTick] = useState(0);
  const [sts, setSts] = useState([]);
  useEffect(() => {
    api.get("/api/applied/all").then(setAll).catch(() => setAll([]));
    api.get("/api/startups").then((d) => setSts(d?.startups || [])).catch(() => {});
  }, []);
  useEffect(() => { const f = () => setTick((t) => t + 1); addEventListener("is-shared", f); return () => removeEventListener("is-shared", f); }, []);
  const rows = useMemo(() => {
    if (!apps || !jobs) return null;
    const out = [], seen = new Set();
    const add = (r) => {  // one line per company + role; a company with no role named once
      const k = `${coName(r.company)}|${(r.title || "").toLowerCase()}`;
      if (!coName(r.company) || seen.has(k) || (!r.title && [...seen].some((x) => x.startsWith(coName(r.company) + "|")))) return;
      seen.add(k); out.push(r);
    };
    const t = (x) => (x ? new Date(x).getTime() || 0 : 0);
    for (const a of apps) add({ id: a.id, company: a.company, title: a.title, how: `Emailed ${a.to_addr}`, when: t(a.emailed_at), reply: a.reply_kind });
    for (const r of jobs) if (stage(r) === "applied") add({ id: r.id, company: r.company, title: r.title, how: marks.by(r.id) ? `${marks.by(r.id)} marked it applied` : "Marked applied", when: t(r.marked_at || marks.all()[r.id]?.at), url: r.url });
    for (const [id, x] of Object.entries(marks.all())) if (x.what === "applied" && x.co) add({ company: x.co, title: x.title || "", how: x.by ? `${x.by} marked it applied` : "Marked applied", when: t(x.at), url: x.url || "" });
    // startups: the same rule as the Startups page (your marks on any computer, or what the hourly run recorded)
    const sm = startupMarks.latest(), TK = ["emailed", "applied", "replied"], verb = (st) => (st === "emailed" ? "emailed them" : st === "replied" ? "got a reply" : "applied");
    for (const s of sts) {
      const x = sm[s.key], st = x && x.at > (Date.parse(s.user_at || "") || 0) ? x.state : s.user_state;
      if (!TK.includes(st) && !s.applied) continue;
      const by = x && TK.includes(x.state) ? x.by : s.user_by || "";
      add({ company: s.name || s.key, title: "", how: `${by ? `${by} ` : ""}${TK.includes(st) ? verb(st) : (s.applied?.how || "applied")} (Startups page)`,
        when: t((x && TK.includes(x.state) && x.at) || s.user_at || s.applied?.at), url: s.website || (s.key.includes(".") ? `https://${s.key}` : "") });
    }
    const stKeys = new Set(sts.map((s) => s.key));  // marks for startups not in today's data (still listed)
    for (const [k, x] of Object.entries(startupMarks.latest())) if (!stKeys.has(k) && ["emailed", "applied", "replied"].includes(x.state))
      add({ company: x.name || k, title: "", how: `${x.by ? `${x.by} ` : ""}${x.state === "emailed" ? "emailed them" : x.state === "replied" ? "got a reply" : "applied"} (Startups page)`, when: t(x.at), url: k.includes(".") ? `https://${k}` : "" });
    for (const c of all || []) {
      if (c.roles?.length) for (const r of c.roles) add({ company: c.company, title: r.title, how: r.how, when: t(r.at || c.at), url: r.url || "" });
      else add({ company: c.company, title: "", how: c.how, when: t(c.at), url: c.website ? `https://${c.website.replace(/^https?:\/\//, "")}` : "" });
    }
    return out.sort((x, y) => y.when - x.when);
  }, [apps, jobs, all, sts, tick]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!rows) return <Loading />;
  const reply = (k) => (!k ? null : k === "bounce" ? ["Email bounced", "text-rose-600"]
    : k === "rejection" ? ["Not selected", "text-slate-600"] : ["They replied: " + k, "font-semibold text-emerald-700"]);
  return (
    <div className="fade">
      <PageHead title={`Applied (${rows.length})`} sub="Every company any of you applied to or emailed, from the Jobs, Companies and Startups pages. Check here before applying, so nobody applies to the same place twice." />
      {rows.length ? (
        <div className="card divide-y divide-slate-100 overflow-hidden">
          {rows.map((r, i) => {
            const rp = reply(r.reply);
            const body = <>
              <Logo name={r.company} />
              <div className="min-w-0 flex-1">
                <div className="font-semibold text-slate-900">{r.company}</div>
                <div className="text-sm text-slate-500">{r.title ? `${r.title} · ` : ""}{r.how}</div>
              </div>
              <div className="text-right text-sm">{rp && <div className={rp[1]}>{rp[0]}</div>}<div className="text-xs text-slate-400">{r.when ? fmtDate(new Date(r.when).toISOString()) : ""}</div></div>
            </>;
            return r.id ? <button key={i} onClick={() => act.open(r.id)} className="flex w-full items-center gap-4 px-5 py-4 text-left hover:bg-slate-50">{body}</button>
              : r.url ? <a key={i} href={r.url} target="_blank" rel="noreferrer" className="flex w-full items-center gap-4 px-5 py-4 hover:bg-slate-50">{body}</a>
              : <div key={i} className="flex w-full items-center gap-4 px-5 py-4">{body}</div>;
          })}
        </div>
      ) : <div className="card px-6 py-14 text-center text-slate-500">Nothing yet. When you apply somewhere, press <b>Mark applied</b> on that job or startup and it shows up here for everyone.</div>}
    </div>
  );
}

// ================================================================ Profile & documents
function Field({ k, label, kind, P }) {
  const v = P.profile[k] ?? "";
  const fromResume = (P.base?.from_resume || []).includes(k) && !(k in LS.get("is_profile", {}));
  const edited = k in LS.get("is_profile", {});
  const empty = !String(v).trim();
  const set = (x) => P.save({ [k]: x });
  const wide = kind === "wide" || kind === "area";
  return (
    <label className={`block ${wide ? "sm:col-span-2" : ""}`}>
      <span className="mb-1 flex items-center gap-2 text-sm font-medium text-slate-700">
        {label}
        {fromResume && !empty && <span className="chip bg-emerald-50 !px-1.5 !py-0 text-[10.5px] text-emerald-700">from resume</span>}
        {edited && <button type="button" className="chip bg-slate-100 !px-1.5 !py-0 text-[10.5px] text-slate-500 hover:text-slate-800" onClick={(e) => { e.preventDefault(); P.reset(k); }}>undo edit</button>}
        {empty && IMPORTANT.includes(k) && <span className="chip bg-amber-50 !px-1.5 !py-0 text-[10.5px] text-amber-700">often asked</span>}
      </span>
      {Array.isArray(kind) ? (
        <select className="input" value={v} onChange={(e) => set(e.target.value)}>{kind.map((o) => <option key={o} value={o}>{o || "Choose…"}</option>)}</select>
      ) : kind === "area" ? (
        <textarea className="input min-h-24" value={v} onChange={(e) => set(e.target.value)} />
      ) : (
        <input className="input" type={kind === "date" ? "date" : "text"} value={v} onChange={(e) => set(e.target.value)} />
      )}
    </label>
  );
}

function Profile({ P, toast }) {
  const [tag, setTag] = useState(DOC_TAGS[0]);
  const [q, setQ] = useState(""), [a, setA] = useState("");
  if (!P.ready) return <Loading />;
  const missing = IMPORTANT.filter((k) => !String(P.profile[k] || "").trim()).length;
  const pct = Math.round(100 * (IMPORTANT.length - missing) / IMPORTANT.length);
  const upload = async (file, id, extra = {}) => {
    if (!file) return;
    if (file.size > 10 * 1024 * 1024) return toast("That file is bigger than 10 MB.");
    if (id === "resume" && file.type !== "application/pdf") return toast("The resume must be a PDF.");
    await P.addFile({ id, name: file.name, type: file.type, size: file.size, b64: await toB64(file), at: Date.now(), ...extra });
    toast(id === "resume" ? "New resume saved. Autofill attaches it from now on." : "Document saved. Autofill attaches it when a form asks for it.");
  };
  const learned = Object.entries(P.learned || {});
  return (
    <div className="fade space-y-6">
      <PageHead title="Profile & documents" sub="Everything application forms ask for, in one place. Filled from your resume; change anything here. Autofill uses it on every form." />
      <ResumeProfile api={api} isStatic={STATIC} toast={toast} />
      <div className="card flex flex-wrap items-center gap-4 p-5">
        <div className="relative grid h-14 w-14 place-items-center rounded-full" style={{ background: `conic-gradient(#4f46e5 ${pct * 3.6}deg, #e2e8f0 0)` }}>
          <div className="grid h-11 w-11 place-items-center rounded-full bg-white text-sm font-bold">{pct}%</div>
        </div>
        <div className="min-w-0 flex-1">
          <div className="font-semibold">{missing ? `${missing} common question${missing > 1 ? "s" : ""} still empty` : "Profile complete"}</div>
          <div className="text-sm text-slate-500">{shared.canWrite() ? "Saved automatically and shared with everyone using this website" : "Saved automatically on this device"}{P.ext ? " and in the Autofill extension" : ""}. Fields marked <span className="chip bg-amber-50 !px-1.5 !py-0 text-[10.5px] text-amber-700">often asked</span> come up in most forms.</div>
        </div>
        <span className={`chip py-1 ${P.ext ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-500"}`}><Puzzle className="h-3.5 w-3.5" /> {P.ext ? "Extension connected" : "Extension not installed"}</span>
      </div>

      <ShareProfile P={P} toast={toast} />

      {/* documents */}
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="card p-5">
          <div className="mb-1 flex items-center gap-2 font-semibold"><FileText className="h-5 w-5 text-brand-600" /> Resume</div>
          <p className="mb-3 text-sm text-slate-500">Attached automatically to every form that has a resume / CV upload.</p>
          {P.resume ? (
            <div className="flex items-center gap-3 rounded-xl bg-slate-50 px-3 py-2.5">
              <FileText className="h-8 w-8 text-rose-500" />
              <div className="min-w-0 flex-1"><div className="truncate text-sm font-medium">{P.resume.name}</div><div className="text-xs text-slate-500">{P.resume.cloud ? "From your InternSearch setup" : "Uploaded on this device"}</div></div>
              <a className="btn-ghost !px-2.5 !py-1.5" href={b64Url(P.resume)} download={P.resume.name} title="Download"><Download className="h-4 w-4" /></a>
              {!P.resume.cloud && <button className="btn-ghost !px-2.5 !py-1.5" title="Go back to the original" onClick={() => P.delFile("resume")}><Trash2 className="h-4 w-4" /></button>}
            </div>
          ) : <div className="rounded-xl bg-amber-50 px-3 py-2.5 text-sm text-amber-800">No resume yet.</div>}
          <label className="btn-primary mt-3 cursor-pointer"><Upload className="h-4 w-4" /> Upload a new resume (PDF)<input type="file" accept="application/pdf" hidden onChange={(e) => upload(e.target.files[0], "resume")} /></label>
          {STATIC && <p className="mt-2 text-xs text-slate-400">Emails written by the hourly search attach the resume saved there. To change that one too: replace profile\resumes\resume_main.pdf on your PC and run <code>python -m hunter cloud-push</code>.</p>}
        </div>
        <div className="card p-5">
          <div className="mb-1 flex items-center gap-2 font-semibold"><Briefcase className="h-5 w-5 text-brand-600" /> Other documents</div>
          <p className="mb-3 text-sm text-slate-500">Certificates, marksheets, ID… Autofill attaches one when a form's upload box mentions its type.</p>
          <div className="space-y-2">
            {P.others.map((d) => (
              <div key={d.id} className="flex items-center gap-3 rounded-xl bg-slate-50 px-3 py-2">
                <FileText className="h-5 w-5 text-slate-400" />
                <div className="min-w-0 flex-1"><div className="truncate text-sm font-medium">{d.name}</div><div className="text-xs text-slate-500">{d.tag}</div></div>
                <a className="btn-ghost !px-2.5 !py-1.5" href={b64Url(d)} download={d.name}><Download className="h-4 w-4" /></a>
                <button className="btn-ghost !px-2.5 !py-1.5" onClick={() => P.delFile(d.id)}><Trash2 className="h-4 w-4" /></button>
              </div>
            ))}
            {!P.others.length && <div className="text-sm text-slate-400">None yet.</div>}
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <select className="input !w-auto" value={tag} onChange={(e) => setTag(e.target.value)}>{DOC_TAGS.map((t) => <option key={t}>{t}</option>)}</select>
            <label className="btn-ghost cursor-pointer"><Plus className="h-4 w-4" /> Add file<input type="file" hidden onChange={(e) => upload(e.target.files[0], `doc:${Date.now()}`, { tag: tag.split(" / ")[0] })} /></label>
          </div>
        </div>
      </div>

      {/* details */}
      {SECTIONS.map(([title, fields]) => (
        <div key={title} className="card p-5">
          <div className="mb-4 font-semibold">{title}</div>
          <div className="grid gap-4 sm:grid-cols-2">{fields.map(([k, label, kind]) => <Field key={k} k={k} label={label} kind={kind} P={P} />)}</div>
        </div>
      ))}

      <div className="card p-5">
        <div className="mb-1 font-semibold">Your own questions & answers</div>
        <p className="mb-3 text-sm text-slate-500">For questions some forms ask ("Are you okay with night shifts?"). Autofill uses an answer when a form's question is close to yours.</p>
        <div className="space-y-2">
          {P.qa.map((x, i) => (
            <div key={i} className="flex items-start gap-2 rounded-xl bg-slate-50 px-3 py-2 text-sm">
              <div className="min-w-0 flex-1"><div className="font-medium">{x.q}</div><div className="text-slate-600">{x.a}</div></div>
              <button className="text-slate-400 hover:text-rose-600" onClick={() => P.setQa(P.qa.filter((_, k) => k !== i))}><X className="h-4 w-4" /></button>
            </div>
          ))}
        </div>
        <div className="mt-3 grid gap-2 sm:grid-cols-[1fr_1fr_auto]">
          <input className="input" placeholder="Question" value={q} onChange={(e) => setQ(e.target.value)} />
          <input className="input" placeholder="Your answer" value={a} onChange={(e) => setA(e.target.value)} />
          <button className="btn-dark" disabled={!q.trim() || !a.trim()} onClick={() => { P.setQa([...P.qa, { q: q.trim(), a: a.trim() }]); setQ(""); setA(""); }}><Plus className="h-4 w-4" /> Add</button>
        </div>
        {learned.length > 0 && (
          <div className="mt-5">
            <div className="mb-2 text-sm font-semibold text-slate-700">Learned by the extension <span className="font-normal text-slate-400">(from fields you typed yourself; used next time)</span></div>
            <div className="space-y-1.5">{learned.map(([k, v]) => (
              <div key={k} className="flex items-center gap-2 rounded-xl border border-slate-100 px-3 py-2 text-sm">
                <span className="min-w-0 flex-1 truncate capitalize text-slate-600">{k}</span><span className="max-w-[45%] truncate font-medium">{v}</span>
                <button className="text-slate-400 hover:text-rose-600" title="Forget" onClick={() => P.forget(k)}><X className="h-4 w-4" /></button>
              </div>
            ))}</div>
          </div>
        )}
      </div>
    </div>
  );
}

function ShareProfile({ P, toast }) {
  const [open, setOpen] = useState(false);
  const load = async (file) => {
    if (!file) return;
    if (!confirm("Replace the profile, documents and answers on this device with the ones in this file?")) return;
    try {
      const n = await P.importAll(file);
      toast(`Profile loaded${n ? ` with ${n} document${n > 1 ? "s" : ""}` : ""}. Autofill uses it from now on.`);
    } catch {
      toast("That file isn't an InternSearch profile.");
    }
  };
  return (
    <div className="card p-5">
      <button className="flex w-full items-center gap-2 text-left font-semibold" onClick={() => setOpen(!open)}>
        <User className="h-5 w-5 text-brand-600" /> <span className="flex-1">Use this profile on another computer</span>
        <ChevronDown className={`h-4 w-4 text-slate-400 transition ${open ? "rotate-180" : ""}`} />
      </button>
      {open && (
        <div className="mt-3 space-y-3 text-sm text-slate-600">
          <p>{shared.canWrite()
            ? "Your details and questions & answers are already shared with everyone using this website. Documents (resume you uploaded here, certificates…) are not: to give them to someone else's computer:"
            : "This page is saved only in this browser. To fill forms from someone else's computer too:"}</p>
          <ol className="ml-5 list-decimal space-y-1">
            <li>Here, press <b>Save profile to a file</b>.</li>
            <li>Send that file to them directly (WhatsApp, or email to them only). It has personal details: never post it anywhere.</li>
            <li>On their computer, open this website, go to Profile &amp; documents and press <b>Load profile from a file</b>.</li>
          </ol>
          <div className="flex flex-wrap gap-2 pt-1">
            <button className="btn-primary" onClick={() => P.exportAll().then(() => toast("Saved. Check your Downloads folder."))}><Download className="h-4 w-4" /> Save profile to a file</button>
            <label className="btn-ghost cursor-pointer"><Upload className="h-4 w-4" /> Load profile from a file<input type="file" accept="application/json,.json" hidden onChange={(e) => { load(e.target.files[0]); e.target.value = ""; }} /></label>
          </div>
          <p className="text-xs text-slate-400">Loading replaces what is on this page. Do it again whenever the profile changes.</p>
        </div>
      )}
    </div>
  );
}

// ================================================================ Autofill setup
function Autofill({ P }) {
  const zip = STATIC ? "internsearch-autofill.zip" : "/api/extension.zip";
  const steps = [
    ["Download the extension", <>Click <a className="font-semibold text-brand-700 underline" href={zip} download>Download extension</a> and unzip it (right-click → Extract All). On this PC you can also skip this and use the folder <code className="rounded bg-slate-100 px-1">D:\internsearch\extension</code>.</>],
    ["Open Chrome's extensions page", <>Type <code className="rounded bg-slate-100 px-1">chrome://extensions</code> in the address bar (Edge: <code className="rounded bg-slate-100 px-1">edge://extensions</code>) and switch on <b>Developer mode</b> (top right).</>],
    ["Load it", <>Click <b>Load unpacked</b> and choose the unzipped folder. Pin the ⚡ icon from the puzzle-piece menu.</>],
    ["Come back here", <>Reload this page. Your profile, resume and cover letters are copied into the extension automatically.</>],
  ];
  return (
    <div className="fade space-y-6">
      <PageHead title="Autofill" sub="A small browser extension that opens and fills application forms (Internshala, LinkedIn, Naukri, Greenhouse, Lever, Workday, Google Forms, company sites) with your profile and resume, shows you a list of every field it filled, and notices when the site confirms your submission. You press Submit yourself; it never does." />
      <div className={`card flex items-center gap-3 p-5 ${P.ext ? "border-emerald-200 bg-emerald-50/60" : "border-amber-200 bg-amber-50/60"}`}>
        {P.ext ? <CheckCircle2 className="h-6 w-6 text-emerald-600" /> : <AlertTriangle className="h-6 w-6 text-amber-600" />}
        <div className="flex-1"><div className="font-semibold">{P.ext ? `Installed and connected (v${P.ext})` : "Not installed in this browser yet"}</div>
          <div className="text-sm text-slate-600">{P.ext ? "Your profile, resume and cover letters are in sync. Press Apply on any internship." : "Takes about 2 minutes, once."}</div></div>
        {!P.ext && <a className="btn-primary" href={zip} download><Download className="h-4 w-4" /> Download extension</a>}
      </div>
      {!P.ext && (
        <div className="card p-5">
          <div className="mb-4 font-semibold">Install (once)</div>
          <ol className="space-y-4">{steps.map(([t, d], i) => (
            <li key={t} className="flex gap-3"><div className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-brand-600 text-sm font-bold text-white">{i + 1}</div><div><div className="font-medium">{t}</div><div className="text-sm leading-relaxed text-slate-600">{d}</div></div></li>
          ))}</ol>
        </div>
      )}
      <div className="card p-5">
        <div className="mb-4 font-semibold">How applying works</div>
        <div className="grid gap-4 md:grid-cols-4">
          {[[Zap, "Press Apply", "on an internship here. Its application page opens in a new tab."],
            [Sparkles, "It fills itself", "Name, phone, college, CGPA, links, cover letter, resume… Green = filled."],
            [AlertTriangle, "You do the yellow", "Fields it can't answer turn yellow. What you type there is remembered for next time."],
            [Send, "You submit", "Check everything and press their Submit button. When their site confirms, the job moves to Applied here by itself."]].map(([Icon, t, d]) => (
            <div key={t} className="rounded-xl bg-slate-50 p-4"><Icon className="mb-2 h-5 w-5 text-brand-600" /><div className="font-semibold">{t}</div><div className="mt-1 text-sm text-slate-600">{d}</div></div>
          ))}
        </div>
        <p className="mt-4 text-sm text-slate-500"><b>Internshala and most sites need you to be logged in</b> there first (InternSearch never logs in for you). On a page you opened yourself, click the ⚡ <b>Autofill this form</b> button at the bottom right, or the extension icon.</p>
      </div>
      <div className="card p-5">
        <div className="mb-2 font-semibold">What's a "cover letter"?</div>
        <p className="text-sm leading-relaxed text-slate-600">A short paragraph (4–5 lines) saying why you fit this job. Many forms have a box like <i>"Why should we hire you?"</i> or <i>"Cover letter"</i>. InternSearch writes one for each good match using only facts from your resume; the extension puts it in that box. For jobs without one, it uses your default cover letter from Profile.</p>
      </div>
    </div>
  );
}

// ================================================================ job details panel
function Panel({ id, onClose, act, P, opened }) {
  const [r, setR] = useState(null);
  const [vals, setVals] = useState({});
  useEffect(() => { setR(null); api.get(`/api/jobs/${id}`).then(setR).catch(() => setR({ missing: true })); }, [id]);
  useEffect(() => { const k = (e) => e.key === "Escape" && onClose(); addEventListener("keydown", k); return () => removeEventListener("keydown", k); }, [onClose]);
  const listed = act.find(id) || {};
  const job = r && !r.missing ? { ...listed, ...r, est: listed.est, score: listed.score ?? r.score, kind: listed.kind || r.kind } : listed;
  const p = r?.pack;
  const st = job.id ? stage(job, opened[id]) : "apply";
  const cover = p?.cover_note || P.covers[id];
  const how = {
    apply: job.how === "email"
      ? ["Email their HR", STATIC ? "The post gives an HR email. Press Email HR: Gmail opens with the email written; attach your resume and send. (A ready email with the resume attached also appears in your Gmail Drafts within the hour.)" : "The post gives an HR email. The email to them is being written; it appears in To do."]
      : ["Apply on their website", P.ext ? "Press Apply: their page opens. A purple InternSearch box guides you: it opens the form, fills it (green), you fill the yellow fields and press their Submit. It moves to Applied by itself once their site confirms." : "Press Apply to open their page. Install the Autofill extension: it fills the form and moves the job to Applied when you submit."],
    opened: ["Not submitted yet", "You opened their form but no submission was seen. Press Continue: it opens and fills again. Once you press their Submit and the site confirms, this moves to Applied by itself."],
    email: ["Send the email", STATIC ? "The email is written and your resume is attached, waiting in Gmail Drafts. Open it, read it, press Send." : "The email is written and your resume is attached. Read it below, then press Send email."],
    question: ["Answer to finish the application", "The job asks something your profile doesn't say. Answer once; it's saved for other jobs too."],
    applied: ["Applied", "Replies from the company show up on the Applied page."],
  }[st];
  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-slate-900/30" onClick={onClose}>
      <div className="drawer scroll-thin h-full w-full max-w-2xl overflow-y-auto bg-white" onClick={(e) => e.stopPropagation()}>
        {!job.id ? <Loading /> : (
          <div className="p-6 md:p-8">
            <div className="mb-5 flex items-start gap-4">
              <Logo name={job.company} size="h-12 w-12" />
              <div className="min-w-0 flex-1">
                <h2 className="text-xl font-bold text-slate-900">{job.title}</h2>
                <div className="text-slate-500">{job.company}</div>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-sm"><span className={`chip ${(KIND[job.kind] || KIND.job)[1]}`}>{(KIND[job.kind] || KIND.job)[0]}</span><span className="text-slate-400">via {job.origin}</span></div>
                <div className="mt-3"><Facts r={job} big /></div>
                {st === "apply" && <div className="mt-2"><HowLine r={job} /></div>}
              </div>
              <Match r={job} />
              <button onClick={onClose} className="btn-ghost !p-2" title="Close"><X className="h-5 w-5" /></button>
            </div>

            <div className="mb-6 rounded-2xl bg-brand-50/70 p-5">
              <div className="text-xs font-bold uppercase tracking-wide text-brand-700">What to do</div>
              <div className="mt-1 text-lg font-semibold">{how[0]}</div>
              <p className="mt-1 text-sm text-slate-600">{how[1]}</p>
              {st === "question" && (
                <div className="mt-3 space-y-2">
                  {job.needs_info.map((q, i) => (
                    <label key={q} className="block"><span className="mb-1 block text-sm font-medium capitalize">{q}</span>
                      <input className="input" value={vals[i] || ""} onChange={(e) => setVals({ ...vals, [i]: e.target.value })} placeholder="Your answer" /></label>
                  ))}
                  <button className="btn-primary" onClick={() => act.answer(job, vals)}><Check className="h-4 w-4" /> Save answer</button>
                </div>
              )}
              <div className="mt-4 flex flex-wrap gap-2">
                {st !== "question" && <MainButton r={job} st={st} act={act} />}
                {st !== "apply" && st !== "opened" && st !== "applied" && <button className="btn-ghost" onClick={() => act.apply(job)}><ExternalLink className="h-4 w-4" /> Apply on website instead</button>}
                {st !== "applied" && <button className="btn-ghost text-slate-500" onClick={() => { act.skip(job); onClose(); }}><EyeOff className="h-4 w-4" /> Not interested</button>}
              </div>
            </div>

            <dl className="mb-6 grid grid-cols-[120px_1fr] gap-x-4 gap-y-3 text-sm">
              <dt className="text-slate-500">Why it fits you</dt><dd>{job.est ? "Not checked by the AI yet (estimate from keywords)." : (job.reason || "–").replace(/\s*\[[a-z_]+\]$/, "")}</dd>
              {job.summary && <><dt className="text-slate-500">The work</dt><dd>{job.summary}</dd></>}
              <dt className="text-slate-500">Where</dt><dd>{job.location || "Not stated"}{job.work_mode ? ` · ${job.work_mode === "onsite" ? "in office" : job.work_mode}` : ""}</dd>
              <dt className="text-slate-500">Posted</dt><dd>{job.posted || "–"} · found on {job.origin}</dd>
              <dt className="text-slate-500">Job page</dt><dd><a className="inline-flex items-center gap-1 text-brand-700 hover:underline" href={job.url} target="_blank" rel="noreferrer">Open the original post <ArrowUpRight className="h-3.5 w-3.5" /></a></dd>
              {job.contact_email && <><dt className="text-slate-500">HR email</dt><dd className="flex items-center gap-2">{job.contact_email} <CopyBtn text={job.contact_email} cls="btn-link" /></dd></>}
            </dl>

            {r?.emails?.map((e, i) => <Block key={i} title={`Email you sent on ${fmtDate(e.sent_at)}`}><div className="mb-1 font-medium">{e.subject}</div><pre className="whitespace-pre-wrap font-[inherit] text-slate-700">{e.body}</pre></Block>)}
            {r?.replies?.length > 0 && <Block title="Their reply">{r.replies.map((x, i) => <p key={i}><b className="capitalize">{x.kind}</b>: {x.summary}</p>)}</Block>}
            {(cover || P.profile.why_hire) && st !== "applied" && (
              <Block title={cover ? "Cover letter for this job" : "Cover letter (your default one)"}
                hint={cover ? "Goes into boxes like “Why should we hire you?”. Autofill puts it in for you."
                  : "A tailored one isn't written for this job yet, so autofill uses your default (edit it in Profile)."} copy={cover || P.profile.why_hire}>
                <p className="leading-relaxed text-slate-700">{cover || P.profile.why_hire}</p>
              </Block>
            )}
            {p && !r?.emails?.length && job.contact_email && <Block title="The email written for you" copy={`${p.subject}\n\n${p.email}`}><div className="mb-2 font-medium">{p.subject}</div><pre className="whitespace-pre-wrap font-[inherit] leading-relaxed text-slate-700">{p.email}</pre></Block>}
            {p?.interview?.length > 0 && <Fold title="Interview questions to prepare">{p.interview.map((qa, i) => <div key={i} className="mb-3"><div className="font-medium">{qa.q}</div><p className="text-slate-600">{qa.a}</p></div>)}</Fold>}
            {p?.gaps?.length > 0 && <Fold title="Skills they want that your resume doesn't show">{p.gaps.join(", ")}</Fold>}
            {st !== "applied" && (
              <Fold title="Applied some other way? (phone, another computer, in person)">
                <p className="mb-3 text-slate-600">Applications are marked by themselves when the site confirms (Autofill extension), a confirmation email arrives, or Gmail shows you sent the email. Only if you applied where InternSearch can't see it:</p>
                <button className="btn-ghost" onClick={() => act.applied(job)}><Check className="h-4 w-4" /> Yes, I applied elsewhere — move it to Applied</button>
              </Fold>
            )}
            {r?.description && <Fold title="Full job description"><pre className="whitespace-pre-wrap font-[inherit] leading-relaxed text-slate-700">{r.description}</pre></Fold>}
          </div>
        )}
      </div>
    </div>
  );
}

function Block({ title, hint, copy, children }) {
  return (
    <section className="mb-5">
      <div className="mb-2 flex items-center justify-between gap-3"><div><h3 className="text-sm font-semibold text-slate-900">{title}</h3>{hint && <p className="text-xs text-slate-500">{hint}</p>}</div>{copy && <CopyBtn text={copy} />}</div>
      <div className="rounded-2xl border border-slate-200 p-4 text-sm">{children}</div>
    </section>
  );
}

function Fold({ title, children }) {
  return (
    <details className="group mb-3 rounded-2xl border border-slate-200">
      <summary className="flex cursor-pointer list-none items-center justify-between px-4 py-3 text-sm font-semibold text-slate-900">{title}<ChevronDown className="h-4 w-4 transition group-open:rotate-180" /></summary>
      <div className="px-4 pb-4 text-sm">{children}</div>
    </details>
  );
}

// ================================================================ shell
// which job an application the extension saw belongs to: the job it was opened for, else the same page, else the
// company and role named in the page title
const pageKey = (u) => { try { const x = new URL(u); return (x.hostname.replace(/^www\./, "") + x.pathname).replace(/\/$/, "").toLowerCase(); } catch { return ""; } };
const toks = (s) => new Set(((s || "").toLowerCase().match(/[a-z0-9]{3,}/g) || []).filter((w) => !/^(the|and|for|pvt|ltd|private|limited|job|jobs|intern|internship|fresher|india|apply|com|www)$/.test(w)));
function matchApplied(it, jobs) {
  if (it.job?.id) { const r = jobs.find((x) => x.id === it.job.id); if (r) return r; }
  const k = pageKey(it.url);
  const r = k && jobs.find((x) => x.url && pageKey(x.url) === k);
  if (r) return r;
  const page = toks(`${it.title} ${it.url}`);
  let best = null, bestS = 0;
  for (const x of jobs) {
    const c = [...toks(x.company)], t = [...toks(x.title)];
    if (!c.length || !c.every((w) => page.has(w))) continue;  // the company must be named
    const s = t.filter((w) => page.has(w)).length / Math.max(1, t.length);
    if (s > bestS) { best = x; bestS = s; }
  }
  return bestS >= 0.5 ? best : null;
}

// one line at the top of every page: what this page is for and what to do here
const HINT = {
  find: "internships and fresher jobs from the last 30 days, best match first. Open one, press Apply, then press Mark applied.",
  startups: "Indian startups hiring freshers. Email them or open their careers page, then press Applied so the others see it.",
  companies: "companies with open roles on their own careers pages. Open a role, apply there, then press Mark applied.",
  todo: "jobs waiting for you: emails to HR ready to send, questions to answer, forms you started.",
  applied: "everything any of you applied to. Check here before applying so nobody applies twice.",
  profile: "your details. The Autofill extension uses them to fill application forms.",
  autofill: "the browser extension that fills application forms for you. Install once.",
};

export default function App() {
  const [page, setPage] = useState(() => location.hash.slice(1) || "home");
  const [job, setJob] = useState(null);
  const [ov, setOv] = useState(null);
  const [rawJobs, setRawJobs] = useState(null);
  const [queues, setQueues] = useState({});
  const [apps, setApps] = useState(null);
  const [stats, setStats] = useState(null);
  const [running, setRunning] = useState(false);
  const [toastMsg, setToast] = useState(null);
  const [tick, setTick] = useState(0);
  const toast = useCallback((m) => setToast({ text: m, t: Date.now() }), []);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  const go = (p) => { setPage(p); location.hash = p; window.scrollTo(0, 0); };
  useEffect(() => { const f = () => { const p = location.hash.slice(1); if (p) { setPage(p); window.scrollTo(0, 0); } }; addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  const closeJob = useCallback(() => setJob(null), []);
  const P = useProfile();
  const Pref = useRef(P);
  Pref.current = P;

  useEffect(() => {
    api.get("/api/jobs").then(setRawJobs).catch(() => setRawJobs([]));
    api.get("/api/applications").then(setApps).catch(() => setApps([]));
    api.get("/api/overview").then(setOv).catch(() => {});
    api.get("/api/stats").then(setStats).catch(() => {});
    Promise.all(["approval", "needs_info"].map((s) => api.get(`/api/queue/${s}`).catch(() => [])))
      .then(([a, n]) => setQueues(Object.fromEntries([...a, ...n].map((r) => [r.id, r]))));
  }, [tick]);

  // your local marks (applied / not interested) on top of the data, until the hourly search has them
  const m = useMemo(() => marks.all(), [tick]); // eslint-disable-line react-hooks/exhaustive-deps
  const opened = useMemo(() => marks.openedAll(), [tick]); // eslint-disable-line react-hooks/exhaustive-deps
  const jobs = useMemo(() => rawJobs && rawJobs
    .filter((r) => m[r.id]?.what !== "skipped" && r.user_status !== "hidden")
    .map((r) => ({ ...(queues[r.id] || {}), ...r,
      ...(m[r.id]?.answered && r.status === "needs_info" ? { status: "queued", needs_info: [] } : {}),
      ...(m[r.id]?.what === "applied" ? { user_status: "applied", marked_at: new Date(m[r.id].at).toISOString() } : {}) }))
    .sort((a, b) => (a.est - b.est) || (b.score || 0) - (a.score || 0)), [rawJobs, queues, m]);
  // a company you or a helper already applied to, on any page and any computer: its jobs say so and go last
  const [coTick, setCoTick] = useState(0);
  useEffect(() => { const u = () => setCoTick((t) => t + 1); addEventListener("is-shared", u); return () => removeEventListener("is-shared", u); }, []);
  const jobsShown = useMemo(() => {
    if (!jobs) return jobs;
    const cos = appliedCos();
    const mine = new Map();
    for (const r of jobs) if (r.user_status === "applied") mine.set(coName(r.company), { at: r.marked_at || "", how: marks.by(r.id) ? `${marks.by(r.id)} marked it applied` : "marked applied" });
    return jobs.map((r) => {
      if (r.user_status === "applied" || r.co_applied) return r;
      const hit = mine.get(coName(r.company)) || cos.find(r.company, r.domain);
      return hit ? { ...r, co_applied: hit } : r;
    }).sort((a, b) => (!!a.co_applied) - (!!b.co_applied));
  }, [jobs, coTick]); // eslint-disable-line react-hooks/exhaustive-deps  // a company already applied to goes last
  // changes not yet saved online (no internet, or sharing not switched on)
  const pending = STATIC ? Object.values(m).filter((x) => !x.sharedOk).length + startupMarks.unsynced().length : 0;
  // everyone's marks (you, your helpers): fetched every 20 seconds and when you come back to the tab
  useEffect(() => {
    if (!STATIC || !rawJobs || !shared.on()) return;
    let stop = false;
    const codeToId = Object.fromEntries(rawJobs.map((r) => [r.id.slice(0, 6).toUpperCase(), r.id]));
    const tickSync = async () => {
      try {
        let pushed = false;
        for (const [id, x] of marks.unsynced())  // retry what didn't get online before
          if (await shared.push({ id, code: x.code, what: x.what, at: x.at })) {
            const n = marks.all();
            if (n[id] && n[id].at === x.at) { n[id].sharedOk = true; LS.set("is_marks", n); pushed = true; }
          }
        for (const [key, x] of startupMarks.unsynced())  // Startups page marks that didn't get online before
          if (await shared.push({ what: "startup", key, state: x.state, at: x.at, by: x.by || who.get() })) {
            const n = startupMarks.all();
            if (n[key] && n[key].at === x.at) { n[key].sharedOk = true; LS.set("is_startup_marks", n); }
          }
        await profileSync.push();  // a profile change that didn't get online before
        const before = shared.recs().length;
        const recs = await shared.pull();
        if (stop) return;
        if (recs) Pref.current.fromShared(profileSync.latest(recs));
        if ((recs && marks.merge(recs, codeToId)) || pushed) reload();
        if (recs && recs.length !== before) dispatchEvent(new Event("is-shared"));  // Companies / Startups pages refresh
      } catch { /* offline: try again next time */ }
    };
    tickSync();
    const t = setInterval(tickSync, shared.canWrite() ? 20000 : 120000);  // without the key GitHub allows 60 reads an hour
    addEventListener("focus", tickSync);
    return () => { stop = true; clearInterval(t); removeEventListener("focus", tickSync); };
  }, [rawJobs]); // eslint-disable-line react-hooks/exhaustive-deps
  const act = { ...useActions(toast, reload, P), open: setJob, find: (id) => (jobsShown || []).find((x) => x.id === id) };

  // Applications the Autofill extension saw you submit ("application submitted" on their page): marked applied
  // here automatically, so nobody has to press "I applied".
  useEffect(() => {
    if (!rawJobs) return;
    let stop = false;
    const check = async () => {
      const got = await askExt({ type: "applied-get" }, "applied-log");
      if (stop || !got || !got.items?.length) return;
      const done = [], names = [];
      for (const it of got.items) {
        const r = matchApplied(it, rawJobs);
        if (r) {
          if (r.user_status !== "applied" && m[r.id]?.what !== "applied") {
            if (STATIC) marks.set(r.id, "applied", r.code, { auto: true }, r);
            else await api.post(`/api/jobs/${r.id}/status`, { user_status: "applied" }).catch(() => {});
            names.push(`${r.title} at ${r.company}`);
          }
          done.push(it.key);
        } else if (!STATIC) {  // a role from the Companies / Startups pages: the app matches it to the company
          const x = await api.post("/api/applied", { id: it.job?.id || "", url: it.url, title: `${it.job?.title || ""} ${it.title || ""}`,
            company: it.job?.company || "", how: "extension" }).catch(() => null);
          if (x?.match) { names.push(`${x.match.title} at ${x.match.company}`); done.push(it.key); }
          else if (Date.now() - it.at > 7 * 86400e3) done.push(it.key);
        } else if (Date.now() - it.at > 7 * 86400e3) done.push(it.key);  // a job InternSearch never listed
      }
      if (done.length) postExt({ type: "applied-ack", keys: done });
      if (names.length) { toast(`Marked as applied automatically: ${names.join(", ")}.`); reload(); }
    };
    check();
    const t = setInterval(check, 20000);
    addEventListener("focus", check);
    return () => { stop = true; clearInterval(t); removeEventListener("focus", check); };
  }, [rawJobs]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {  // PC app only: show when a search is running and refresh when it ends
    if (STATIC) return;
    let was = false;
    const t = setInterval(() => api.get("/api/search/status").then((s) => { if (was && !s.running) reload(); was = s.running; setRunning(s.running); }).catch(() => {}), 4000);
    return () => clearInterval(t);
  }, [reload]);
  const run = () => api.post("/api/search").then(() => { setRunning(true); toast("Searching now. This takes a few minutes."); }).catch((e) => toast(e.message));

  const openJobs = (jobs || []).filter((r) => stage(r, opened[r.id]) !== "applied");
  const todoN = openJobs.filter((r) => ["email", "question", "opened"].includes(stage(r, opened[r.id]))).length;
  const NAV = [
    ["home", "Home"],
    ["find", "Jobs"],
    ["startups", "Startups"],
    ["companies", "Companies"],
    ["todo", "To do", todoN],
    ["applied", "Applied"],
    ["profile", "Profile"],
    ["autofill", "Autofill", P.ext ? null : "!"],
  ];
  const navPage = page === "careers" ? "companies" : ["internships", "jobs", "browse"].includes(page) ? "find" : page;
  const last = STATIC ? meta().generated_at : ov?.schedule?.last_run;

  return (
    <div className="min-h-screen bg-[#f6f7f9]">
      <header className="sticky top-0 z-40 border-b border-slate-200/80 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1280px] flex-wrap items-center gap-x-6 px-4 md:h-16 md:flex-nowrap md:px-6">
          <button onClick={() => go("home")} className="flex h-14 items-center gap-2 md:h-auto">
            <div className="grid h-8 w-8 place-items-center rounded-lg bg-slate-900 text-white"><Zap className="h-4 w-4" /></div>
            <span className="text-[17px] font-semibold tracking-tight text-slate-900">InternSearch</span>
          </button>
          <nav className="no-bar order-3 -mx-4 flex w-[calc(100%+2rem)] gap-1 overflow-x-auto border-t border-slate-100 px-3 md:order-none md:mx-0 md:w-auto md:flex-1 md:border-0 md:px-0">
            {NAV.map(([k, label, n]) => (
              <button key={k} onClick={() => go(k)}
                className={`relative inline-flex h-11 items-center gap-1.5 whitespace-nowrap px-3 text-[14px] font-medium transition md:h-16 ${navPage === k ? "text-slate-900" : "text-slate-500 hover:text-slate-900"}`}>
                {label}
                {n != null && n !== 0 && <span className={`grid h-[18px] min-w-[18px] place-items-center rounded-full px-1 text-[11px] font-semibold tabular-nums ${n === "!" ? "bg-amber-100 text-amber-700" : "bg-slate-900 text-white"}`}>{n}</span>}
                {navPage === k && <span className="absolute inset-x-3 bottom-0 h-[2px] rounded-full bg-slate-900" />}
              </button>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-1.5 md:ml-0">
            <span className="mr-2 hidden items-center gap-1.5 text-[12.5px] text-slate-500 xl:inline-flex" title="Nothing is ever sent without you">
              <span className={`h-1.5 w-1.5 rounded-full ${running ? "animate-pulse bg-amber-500" : "bg-emerald-500"}`} />
              {running ? "Searching now…" : last ? `Updated ${ago(last)}` : "Checks every hour"}
            </span>
            <NotificationBell api={api} isStatic={STATIC} />
            {!STATIC && <button className="hdr-icon" title="Search for new jobs now" disabled={running} onClick={run}><RefreshCw className={`h-[17px] w-[17px] ${running ? "animate-spin" : ""}`} /></button>}
            {STATIC && <button className="hdr-icon" title="Lock" onClick={() => { localStorage.removeItem("is_key"); location.reload(); }}><Lock className="h-[17px] w-[17px]" /></button>}
          </div>
        </div>
      </header>
      <main className="min-h-[70vh] px-4 py-6 md:px-6 md:py-8">
        {STATIC && <SyncBar n={pending} />}
        {HINT[navPage] && <p className="mx-auto mb-4 max-w-5xl rounded-lg bg-white px-4 py-2.5 text-[13.5px] text-slate-600 ring-1 ring-slate-200"><b className="text-slate-900">{NAV.find((n) => n[0] === navPage)?.[1]}:</b> {HINT[navPage]}</p>}
        {page === "startups" && <Startups api={api} isStatic={STATIC} toast={toast} P={P} />}
        {(page === "companies" || page === "careers") && <Companies api={api} act={act} opened={opened} go={go} isStatic={STATIC} toast={toast} initialTab={page === "careers" ? "careers" : null}
          careers={<CareersBoard jobs={jobsShown} openJob={setJob} api={api} act={act} opened={opened} />} />}
        <div className="mx-auto max-w-5xl md:px-2">
          {page === "home" && <Home jobs={jobsShown} ov={ov} stats={stats} P={P} act={act} go={go} opened={opened} pending={pending} />}
          {["find", "internships", "jobs", "browse"].includes(page) && <Find jobs={jobsShown} act={act} opened={opened} initialKind={page === "jobs" ? "fresher" : page === "internships" ? "internship" : null} />}
          {page === "todo" && <Todo jobs={jobsShown} queues={queues} act={act} opened={opened} />}
          {page === "applied" && <Applied apps={apps} jobs={jobsShown} act={act} />}
          {page === "profile" && <Profile P={P} toast={toast} />}
          {page === "autofill" && <Autofill P={P} />}
        </div>
        <p className="mx-auto mt-10 max-w-5xl text-center text-[12px] text-slate-400"><Lock className="mr-1 inline h-3 w-3" />Nothing is ever sent without you.</p>
      </main>
      {job && <Panel id={job} onClose={closeJob} act={act} P={P} opened={opened} />}
      <Toast msg={toastMsg} onDone={() => setToast(null)} />
    </div>
  );
}

export { fmtTime };
