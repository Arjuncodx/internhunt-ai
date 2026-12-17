import { CalendarClock, CheckCircle2, Clock, ExternalLink, EyeOff, FileText, Hourglass, Mail, MapPin, MessageSquare, Send, Wallet, Zap } from "lucide-react";
import { extVersion } from "./store.js";
import { NewTag } from "./ui.jsx";

// ================================================================ pieces every job list uses
const STATIC = import.meta.env.VITE_STATIC === "1";
const hue = (s) => [...(s || "?")].reduce((a, c) => a + c.charCodeAt(0), 0) % 360;

export const isRemote = (r) => r.work_mode === "remote" || /remote|work from home|anywhere/i.test(r.location || "");
export const KIND = { internship: ["Internship", "bg-brand-50 text-brand-700"], fresher: ["Fresher job", "bg-sky-50 text-sky-700"], job: ["Job", "bg-slate-100 text-slate-600"] };

const DAY = 86400e3;
export const daysOld = (r) => {
  const d = new Date(r.posted_at || r.found_at || Date.now());
  const start = new Date(); start.setHours(0, 0, 0, 0);
  return d >= start ? 0 : Math.ceil((start - d) / DAY);
};
export const postedText = (r) => {
  if (!r.posted_at) return r.found_at ? `found ${agoDays(daysOld({ posted_at: r.found_at }))}` : "";
  return `posted ${agoDays(daysOld(r))}`;
};
const agoDays = (n) => (n === 0 ? "today" : n === 1 ? "yesterday" : n < 14 ? `${n} days ago` : `${Math.floor(n / 7)} weeks ago`);

export const placeOf = (r) => {
  if (isRemote(r)) return "Remote";
  const loc = (r.location || "").replace(/\(\+\d+ others?\)/i, "").replace(/[\s,–-]*india$/i, "").trim();
  return loc ? loc.split(",").slice(0, 2).join(",") : "Place not stated";
};

const SHORT_SOURCE = (o) => (o || "").replace("Company careers page", "Company site");

export function Logo({ name, size = "h-11 w-11" }) {
  const h = hue(name);
  return (
    <div className={`grid ${size} shrink-0 place-items-center rounded-xl text-sm font-bold`}
      style={{ background: `hsl(${h} 70% 94%)`, color: `hsl(${h} 45% 32%)` }}>
      {(name || "?").replace(/[^A-Za-z0-9]/g, "").slice(0, 2).toUpperCase() || "?"}
    </div>
  );
}

export function Match({ r }) {
  if (r.score == null) return null;
  const v = r.score;
  const c = v >= 80 ? "text-emerald-600" : v >= 65 ? "text-brand-600" : "text-slate-400";
  return (
    <div className="w-14 shrink-0 text-right" title={r.est ? "Estimated from keywords. The AI check refines it within a few hours." : "How well it fits your resume (AI check)"}>
      <div className={`text-lg font-bold leading-none tabular-nums ${c}`}>{r.est && "~"}{v}%</div>
      <div className="mt-1 text-[11px] text-slate-400">match</div>
    </div>
  );
}

// the facts you decide on, readable without opening the job
export function Facts({ r, big }) {
  const cls = big ? "text-sm" : "text-[13px]";
  return (
    <div className={`flex flex-wrap items-center gap-x-4 gap-y-1 ${cls} text-slate-700`}>
      <span className={`inline-flex items-center gap-1.5 ${r.unpaid ? "text-rose-600" : r.stipend ? "font-semibold text-emerald-700" : "text-slate-400"}`}>
        <Wallet className="h-4 w-4" />{r.unpaid ? "Unpaid" : r.stipend || "Stipend not stated"}
      </span>
      <span className={`inline-flex items-center gap-1.5 ${r.duration ? "font-semibold text-slate-800" : "text-slate-400"}`}>
        <Hourglass className="h-4 w-4" />{r.duration || "Duration not stated"}
      </span>
      <span className="inline-flex items-center gap-1.5"><MapPin className="h-4 w-4 text-slate-400" />{placeOf(r)}</span>
      <span className="inline-flex items-center gap-1.5 text-slate-500"><Clock className="h-4 w-4 text-slate-400" />{postedText(r)}</span>
    </div>
  );
}

// how you apply to this job, in one line
export function HowLine({ r }) {
  if (r.how === "email") return <span className="inline-flex items-center gap-1.5 text-[13px] text-emerald-700"><Mail className="h-3.5 w-3.5" /> HR email: <b className="font-semibold">{r.contact_email}</b></span>;
  if (r.how === "form") return <span className="inline-flex items-center gap-1.5 text-[13px] text-slate-600"><FileText className="h-3.5 w-3.5" /> Apply through their form (autofill)</span>;
  return <span className="inline-flex items-center gap-1.5 text-[13px] text-slate-600"><ExternalLink className="h-3.5 w-3.5" /> Apply on {r.is_post ? "the link in the post" : SHORT_SOURCE(r.origin)}{extVersion() ? " (autofill)" : ""}</span>;
}

// ================================================================ what happens next with a job
// applied  : the site confirmed (extension), Gmail shows you sent it, or a confirmation email arrived
// email    : an email to their HR is written (and in Gmail Drafts with your resume): you review + send
// question : the job asks something your profile doesn't say
// opened   : you opened their form but no submission was seen yet
// apply    : nothing started
export function stage(r, opened) {
  if (r.user_status === "applied" || ["sent", "replied"].includes(r.status)) return "applied";
  if (r.status === "approval" && r.contact_email) return "email";
  if (r.status === "needs_info" && r.needs_info?.length) return "question";
  if (opened) return "opened";
  return "apply";
}

// a company you or a helper already applied to: say so, and ask before applying there again
export function MainButton({ r, st, act, small }) {
  if (!r.co_applied || st === "applied") return <MainButton0 r={r} st={st} act={act} small={small} />;
  const when = r.co_applied.at ? new Date(r.co_applied.at).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "";
  const again = (fn) => (x) => {
    if (confirm(`${r.company} was already applied to${when ? ` on ${when}` : ""} (${r.co_applied.how || "applied"}). Applying again to the same company usually hurts. Apply anyway?`)) fn(x);
  };
  const a2 = { ...act, apply: again(act.apply), compose: again(act.compose), send: again(act.send) };
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <span className="chip bg-amber-50 py-1 text-amber-800" title={r.co_applied.how || ""}><CheckCircle2 className="h-3.5 w-3.5" /> Already applied to {r.company}{when ? ` · ${when}` : ""}</span>
      <MainButton0 r={r} st={st} act={a2} small={small} />
    </span>
  );
}

function MainButton0({ r, st, act, small }) {
  const cls = small ? "!px-3 !py-1.5" : "";
  const stop = (fn) => (e) => { e.stopPropagation(); fn(); };
  if (st === "applied") return <span className="chip bg-emerald-50 py-1 text-emerald-700"><CheckCircle2 className="h-3.5 w-3.5" /> Applied</span>;
  if (st === "email") return STATIC && !r.draft_url
    ? <span className="text-xs text-slate-500">Email to HR being prepared…</span>
    : <button className={`btn-primary ${cls}`} onClick={stop(() => act.send(r))}><Send className="h-4 w-4" /> {STATIC ? "Review & send email" : "Send email"}</button>;
  if (st === "question") return <button className={`btn-primary ${cls}`} onClick={stop(() => act.open(r.id))}><MessageSquare className="h-4 w-4" /> Answer {r.needs_info.length} question{r.needs_info.length > 1 ? "s" : ""}</button>;
  if (st === "opened") return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <span className="chip bg-amber-50 py-1 text-amber-800"><CalendarClock className="h-3.5 w-3.5" /> Started, not submitted yet</span>
      <button className={`btn-ghost ${cls}`} onClick={stop(() => act.apply(r))}><Zap className="h-4 w-4" /> Continue</button>
      {act.notYet && <button className="btn-link" onClick={stop(() => act.notYet(r))}>Not yet, keep it on top</button>}
    </span>
  );
  if (r.how === "email") return <button className={`btn-primary ${cls}`} onClick={stop(() => act.compose(r))}><Mail className="h-4 w-4" /> Email HR</button>;
  return <button className={`btn-primary ${cls}`} onClick={stop(() => act.apply(r))}><Zap className="h-4 w-4" /> Apply{extVersion() ? " · autofill" : ""}</button>;
}

export function JobRow({ r, act, opened }) {
  const st = stage(r, opened);
  const [kl, kc] = KIND[r.kind] || KIND.job;
  return (
    <div onClick={() => act.open(r.id)} className="group flex cursor-pointer gap-4 px-5 py-4 transition hover:bg-slate-50/80">
      <Logo name={r.company} />
      <div className="min-w-0 flex-1">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="truncate text-[15.5px] font-semibold text-slate-900 group-hover:text-brand-700">{r.title}</div>
            <div className="flex flex-wrap items-center gap-x-2 text-sm text-slate-500">
              <span className="truncate">{r.company}</span>
              <NewTag show={r.new_co} />
              <span className={`chip ${kc}`}>{kl}</span>
              <span className="text-xs text-slate-400">via {r.origin}</span>
            </div>
          </div>
          <Match r={r} />
        </div>
        <div className="mt-2"><Facts r={r} /></div>
        <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-2">
          <MainButton r={r} st={st} act={act} small />
          {st === "apply" && <HowLine r={r} />}
          {st !== "applied" && <button className="btn-link ml-auto" onClick={(e) => { e.stopPropagation(); act.skip(r); }}><EyeOff className="h-3.5 w-3.5" /> Not interested</button>}
        </div>
      </div>
    </div>
  );
}
