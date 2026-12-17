import { useEffect } from "react";
import { X } from "lucide-react";

// ---------------------------------------------------------------- pop-up window (Esc or a click outside closes it)
export function Modal({ open, onClose, children, wide }) {
  useEffect(() => {
    if (!open) return;
    const key = (e) => e.key === "Escape" && onClose();
    const y = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    window.addEventListener("keydown", key);
    return () => { window.removeEventListener("keydown", key); document.body.style.overflow = y; };
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-[60] flex items-start justify-center overflow-y-auto bg-slate-900/40 p-0 backdrop-blur-[2px] sm:p-6" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div role="dialog" aria-modal="true" className={`fade relative w-full ${wide ? "max-w-4xl" : "max-w-3xl"} min-h-screen bg-white p-5 shadow-2xl sm:min-h-0 sm:rounded-2xl sm:p-7`}>
        <button onClick={onClose} aria-label="Close" className="absolute right-3 top-3 grid h-9 w-9 place-items-center rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"><X className="h-5 w-5" /></button>
        {children}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- horizontal bars; a click filters by that bar
export function Bars({ title, items, active, onPick, max = 8, note }) {
  const top = items.slice(0, max);
  const big = Math.max(1, ...top.map((x) => x.n));
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4">
      <div className="mb-3 flex items-baseline justify-between gap-2">
        <h3 className="text-[13px] font-semibold text-slate-800">{title}</h3>
        {active && <button onClick={() => onPick("")} className="text-[12px] text-slate-500 underline decoration-slate-300 underline-offset-2 hover:text-slate-900">Clear</button>}
      </div>
      <div className="space-y-1.5">
        {top.map((x) => (
          <button key={x.k} onClick={() => onPick(active === x.k ? "" : x.k)} title={`Show only ${x.label}`}
            className={`group grid w-full grid-cols-[7.5rem_1fr_2.5rem] items-center gap-2 rounded-md px-1 py-0.5 text-left text-[12.5px] transition ${active === x.k ? "bg-slate-100" : "hover:bg-slate-50"}`}>
            <span className={`truncate ${active === x.k ? "font-semibold text-slate-900" : "text-slate-600"}`}>{x.label}</span>
            <span className="h-2 overflow-hidden rounded-full bg-slate-100">
              <span className={`block h-full rounded-full transition-all ${active && active !== x.k ? "bg-slate-300" : x.tone || "bg-slate-700"}`} style={{ width: `${Math.max(3, (100 * x.n) / big)}%` }} />
            </span>
            <span className="text-right tabular-nums text-slate-500">{x.n.toLocaleString("en-IN")}</span>
          </button>
        ))}
        {!top.length && <p className="text-[12.5px] text-slate-400">Nothing yet.</p>}
      </div>
      {note && <p className="mt-2 text-[11.5px] text-slate-400">{note}</p>}
    </div>
  );
}

// ---------------------------------------------------------------- funnel of steps (each a number + bar)
export function Funnel({ steps }) {
  const big = Math.max(1, steps[0]?.n || 1);
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4">
      <h3 className="mb-3 text-[13px] font-semibold text-slate-800">From name to application</h3>
      <div className="space-y-2">
        {steps.map((s) => (
          <button key={s.label} onClick={s.onClick} disabled={!s.onClick} className="block w-full text-left disabled:cursor-default">
            <div className="flex items-baseline justify-between text-[12.5px]"><span className="text-slate-600">{s.label}</span><b className="tabular-nums text-slate-900">{s.n.toLocaleString("en-IN")}</b></div>
            <div className="mt-1 h-2 overflow-hidden rounded-full bg-slate-100"><div className={`h-full rounded-full ${s.tone || "bg-slate-700"}`} style={{ width: `${Math.max(2, (100 * s.n) / big)}%` }} /></div>
          </button>
        ))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- dates
export function when(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d)) return "";
  const days = Math.floor((Date.now() - d) / 864e5);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 14) return `${days} days ago`;
  return d.toLocaleDateString([], { day: "numeric", month: "short", year: days > 300 ? "numeric" : undefined });
}

// a company that started hiring for you in the last few days (or a job site just showed it hiring): shown first
export function NewTag({ show }) {
  if (!show) return null;
  return <span className="inline-flex shrink-0 items-center rounded-full bg-sky-600 px-1.5 py-px text-[10.5px] font-semibold uppercase tracking-wide text-white" title="New company: started hiring for you in the last 3 days">New</span>;
}
// new companies first, then the chosen order
export const newFirst = (cmp) => (a, b) => (!!b.new_co - !!a.new_co) || cmp(a, b);

export const scoreTone = (n) => (n >= 75 ? "bg-emerald-50 text-emerald-700 ring-emerald-200" : n >= 60 ? "bg-amber-50 text-amber-700 ring-amber-200" : "bg-slate-50 text-slate-500 ring-slate-200");
