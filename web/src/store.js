// Your profile edits, documents and what you did on this device. Kept in this browser (localStorage + IndexedDB),
// and copied into the InternSearch Autofill extension so it can fill application forms.

export const LS = {
  get: (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set: (k, v) => localStorage.setItem(k, JSON.stringify(v)),
};

// ---------------------------------------------------------------- files (IndexedDB)
const db = () => new Promise((res, rej) => {
  const r = indexedDB.open("internsearch", 1);
  r.onupgradeneeded = () => r.result.createObjectStore("files", { keyPath: "id" });
  r.onsuccess = () => res(r.result);
  r.onerror = () => rej(r.error);
});
const tx = async (mode, fn) => {
  const d = await db();
  return new Promise((res, rej) => {
    const t = d.transaction("files", mode);
    const q = fn(t.objectStore("files"));
    t.oncomplete = () => res(q && q.result);
    t.onerror = () => rej(t.error);
  });
};
export const files = {
  all: () => tx("readonly", (s) => s.getAll()).then((x) => x || []),
  put: (f) => tx("readwrite", (s) => s.put(f)),
  del: (id) => tx("readwrite", (s) => s.delete(id)),
};
export const toB64 = (file) => new Promise((res, rej) => {
  const r = new FileReader();
  r.onload = () => res(String(r.result).split(",")[1]);
  r.onerror = () => rej(r.error);
  r.readAsDataURL(file);
});
export const b64Url = (f) => `data:${f.type || "application/pdf"};base64,${f.b64}`;

// ---------------------------------------------------------------- what you did (applied / not interested / answered)
// Saved here at once, and on the GitHub website also shared (see `shared` below) so every browser shows the same.
const RANK = { answered: 0, applied: 1, skipped: 1 };
export const marks = {
  all: () => LS.get("is_marks", {}),
  set: (id, what, code, extra = {}, job = null) => {
    const m = marks.all();
    if (job && m[id]?.what !== what) shared.notify(what, job, extra);
    if (m[id] && RANK[m[id].what] > RANK[what]) {  // an answer never undoes "applied" / "not interested"
      m[id] = { ...m[id], answered: true };
    } else m[id] = { ...(m[id] || {}), what, code, at: Date.now(), sharedOk: false, ...(what === "answered" ? { answered: true } : {}),
      ...(job?.company ? { co: job.company, dom: job.domain || "", title: job.title || "", url: job.url || "" } : {}), by: who.get() };
    LS.set("is_marks", m);
    dispatchEvent(new Event("is-shared"));  // every page re-checks which companies are taken
    const co = job?.company ? { co: job.company, dom: job.domain || "", title: job.title || "", url: job.url || "" } : {};
    if (shared.on()) shared.push({ id, code, what, at: m[id].at, by: who.get(), ...co, ...extra }).then((ok) => {
      if (!ok) return;
      const n = marks.all();
      if (n[id] && n[id].at <= m[id].at) { n[id].sharedOk = true; LS.set("is_marks", n); }
    });
  },
  // marks from the shared log (everyone's), newest wins; codeToId maps the 6-letter codes of plain records
  merge: (recs, codeToId) => {
    const m = marks.all();
    let changed = false;
    for (const r of recs) {
      const id = r.id || codeToId[r.code];
      if (!id) continue;
      const cur = m[id];
      if (r.what === "answered") {
        if (!cur?.answered) { m[id] = cur ? { ...cur, answered: true } : { what: "answered", code: r.code, at: r.at, sharedOk: true, answered: true }; changed = true; }
        continue;
      }
      if (cur && RANK[cur.what] >= RANK[r.what] && (cur.at || 0) >= (r.at || 0)) { if (!cur.sharedOk && cur.what === r.what && cur.at === r.at) { cur.sharedOk = true; changed = true; } continue; }
      if (cur && cur.what === r.what) { if (!cur.sharedOk) { cur.sharedOk = true; changed = true; } continue; }
      m[id] = { ...(cur || {}), what: r.what, code: r.code, at: r.at || Date.now(), sharedOk: true, ...(r.co ? { co: r.co, dom: r.dom || "", title: r.title || "", url: r.url || "" } : {}), ...(r.by ? { by: r.by } : {}) };
      changed = true;
    }
    if (changed) LS.set("is_marks", m);
    return changed;
  },
  unsynced: () => Object.entries(marks.all()).filter(([, x]) => !x.sharedOk),
  // who marked a role applied (from the shared log), for "Applied by Apshana"
  by: (id) => { let b = ""; for (const r of shared.recs()) if (r.id === id && r.what === "applied" && r.by) b = r.by; return b; },
  opened: (id) => {
    const m = LS.get("is_opened", {});
    m[id] = Date.now();
    LS.set("is_opened", m);
  },
  unopen: (id) => {
    const m = LS.get("is_opened", {});
    delete m[id];
    LS.set("is_opened", m);
  },
  openedAll: () => LS.get("is_opened", {}),
};

// ---------------------------------------------------------------- who is using this browser (for Telegram messages)
export const who = {
  get: () => LS.get("is_who", ""),
  set: (n) => LS.set("is_who", (n || "").trim().slice(0, 30)),
  ask: () => {
    let n = who.get();
    if (!n) { n = (prompt("Your name, shown in the InternSearch Telegram group (asked once on this device):") || "").trim().slice(0, 30); if (n) who.set(n); }
    return n || "Someone";
  },
};

// ---------------------------------------------------------------- shared marks (GitHub issue, encrypted)
// Each mark is one comment on a locked issue of the repo, encrypted with a key that only comes inside data.enc
// (so only people with the website password can read or write them). Same idea as hunter/sync.py.
let S = null;
const b64e = (u8) => { let s = ""; for (const x of u8) s += String.fromCharCode(x); return btoa(s); };
const b64d = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
export const shared = {
  init: async (cfg) => {
    if (!cfg?.repo || !cfg?.issue || !cfg?.key) return;
    const raw = Uint8Array.from(cfg.key.match(/../g).map((h) => parseInt(h, 16)));
    S = { ...cfg, ck: await crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]), cache: LS.get(`is_shared_${cfg.issue}`, { since: "", recs: [], ids: [] }) };
  },
  on: () => !!S,
  // one message in the Telegram group per mark: "✅ Apshana applied: Data Intern at Acme"
  notify: (what, job, extra = {}) => {
    if (!S?.tg_token || !S?.tg_chat) return;
    const name = who.ask();
    const role = job.title ? `${job.title} at ${job.company}` : job.company;
    const text = what === "applied" ? `✅ ${name} applied: ${role}${extra.auto ? " (detected automatically)" : ""}`
      : what === "skipped" ? `🚫 ${name} skipped: ${role}`
      : `💬 ${name} answered the questions for ${role}. The application is rewritten within the hour.`;
    fetch(`https://api.telegram.org/bot${S.tg_token}/sendMessage`, {
      method: "POST", mode: "no-cors",
      body: new URLSearchParams({ chat_id: S.tg_chat, text: job.url ? `${text}
${job.url}` : text, disable_web_page_preview: "true" }),
    }).catch(() => {});
  },
  canWrite: () => !!S?.token,
  recs: () => S?.cache?.recs || [],
  gh: (path, opt = {}) => fetch(`https://api.github.com/repos/${S.repo}/issues/${S.issue}${path}`, {
    ...opt, cache: "no-store",
    headers: { Accept: "application/vnd.github+json", ...(S.token ? { Authorization: `Bearer ${S.token}` } : {}), ...(opt.body ? { "Content-Type": "application/json" } : {}) },
  }),
  open: async (body) => {
    const m = /^IS1 ([A-Za-z0-9+/=]+)\.([A-Za-z0-9+/=]+)\s*$/.exec(body || "");
    if (m) {
      try { return [JSON.parse(new TextDecoder().decode(await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64d(m[1]) }, S.ck, b64d(m[2]))))]; } catch { return []; }
    }
    return [];
  },
  // everything shared so far (cached here; only new comments are downloaded)
  pull: async () => {
    if (!S) return null;
    const c = S.cache, seen = new Set(c.ids);
    let since = c.since, newest = c.since;
    for (let page = 1; page <= 50; page++) {
      const r = await shared.gh(`/comments?per_page=100&page=${page}${since ? `&since=${encodeURIComponent(since)}` : ""}`);
      if (!r.ok) throw new Error(`GitHub ${r.status}`);
      const batch = await r.json();
      for (const x of batch) {
        if (x.updated_at > newest) newest = x.updated_at;
        if (seen.has(x.id)) continue;
        seen.add(x.id);
        let recs = await shared.open(x.body);
        if (!recs.length && ["OWNER", "COLLABORATOR", "MEMBER"].includes(x.author_association))
          recs = (x.body || "").split(/\r?\n/).map((l) => /^\s*(APPLIED|SKIP)\s+([A-Fa-f0-9]{6})\b/i.exec(l)).filter(Boolean)
            .map((m) => ({ what: m[1].toUpperCase() === "APPLIED" ? "applied" : "skipped", code: m[2].toUpperCase(), at: Date.parse(x.created_at) }));
        c.recs.push(...recs);
      }
      if (batch.length < 100) break;
    }
    c.since = newest; c.ids = [...seen];
    LS.set(`is_shared_${S.issue}`, c);
    return c.recs;
  },
  push: async (rec) => {
    if (!S?.token) { shared.setErr("nokey"); return false; }
    try {
      const iv = crypto.getRandomValues(new Uint8Array(12));
      const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, S.ck, new TextEncoder().encode(JSON.stringify(rec))));
      const r = await shared.gh("/comments", { method: "POST", body: JSON.stringify({ body: `IS1 ${b64e(iv)}.${b64e(ct)}` }) });
      // 401/403/404: GitHub refuses the sharing key (expired, or not allowed to write issues). Anything else: try later.
      shared.setErr(r.ok ? "" : [401, 403, 404].includes(r.status) ? "refused" : "offline");
      return r.ok;
    } catch { shared.setErr("offline"); return false; }
  },
  // why marks are not reaching the others: "" (fine), "nokey", "refused" or "offline". The banner in App.jsx shows it.
  err: () => (!S ? "nokey" : LS.get("is_share_err", "")),
  setErr: (e) => { if (LS.get("is_share_err", "") !== e) { LS.set("is_share_err", e); dispatchEvent(new Event("is-share-err")); } },
};

// ---------------------------------------------------------------- shared profile
// The Profile & documents details and your own Q&A go through the same encrypted issue as the marks, so everyone
// using the website fills forms with the same profile. Newest edit wins. Documents (files) stay in each browser.
export const profileSync = {
  at: () => LS.get("is_profile_at", 0),          // when this computer's profile last changed (0 = never joined)
  touch: () => { LS.set("is_profile_at", Date.now()); LS.set("is_profile_unsynced", true); },
  take: (profile, custom, at) => {
    LS.set("is_profile", profile || {}); LS.set("is_custom", custom ?? null);
    LS.set("is_profile_at", at || 1); LS.set("is_profile_unsynced", false);
  },
  // the newest profile anyone shared: {profile, custom, at} or null
  latest: (recs) => {
    let best = null;
    for (const r of recs || []) if (r.what === "profile" && (!best || (r.at || 0) > (best.at || 0))) best = r;
    return best;
  },
  push: async () => {
    if (!LS.get("is_profile_unsynced", false) || !shared.canWrite()) return false;
    const at = profileSync.at();
    const rec = { what: "profile", profile: LS.get("is_profile", {}), custom: LS.get("is_custom", null), at };
    if (JSON.stringify(rec).length > 40000) return false;  // a GitHub comment holds ~65 KB once encrypted
    const ok = await shared.push(rec);
    if (ok && profileSync.at() === at) LS.set("is_profile_unsynced", false);
    return ok;
  },
};

// ---------------------------------------------------------------- the extension
export const extVersion = () => document.documentElement.dataset.internsearchExt || "";
export const postExt = (msg) => window.postMessage({ source: "internsearch", ...msg }, location.origin);
export const askExt = (msg, want, ms = 1500) => new Promise((res) => {
  if (!extVersion()) return res(null);
  const on = (e) => {
    if (e.source === window && e.data && e.data.source === "internsearch-ext" && e.data.type === want) {
      removeEventListener("message", on);
      res(e.data);
    }
  };
  addEventListener("message", on);
  postExt(msg);
  setTimeout(() => { removeEventListener("message", on); res(null); }, ms);
});

// ---------------------------------------------------------------- profile fields
export const SECTIONS = [
  ["About you", [
    ["full_name", "Full name"], ["first_name", "First name"], ["last_name", "Last name"],
    ["email", "Email"], ["phone_local", "Mobile number (10 digits)"], ["phone_code", "Country code"],
    ["dob", "Date of birth", "date"], ["gender", "Gender", ["", "Male", "Female", "Other", "Prefer not to say"]],
  ]],
  ["Address", [
    ["address", "Street address", "wide"], ["city", "City"], ["state", "State"], ["pincode", "PIN code"], ["country", "Country"],
  ]],
  ["Education", [
    ["college", "College / university", "wide"], ["degree", "Degree"], ["major", "Branch / major"],
    ["start_year", "Start year"], ["grad_year", "Graduation year"], ["cgpa", "CGPA (out of 10)"],
    ["hsc_percent", "12th (HSC) %"], ["sslc_percent", "10th (SSLC) %"],
  ]],
  ["Links", [["linkedin", "LinkedIn"], ["github", "GitHub"], ["portfolio", "Portfolio / website"]]],
  ["Job preferences", [
    ["expected_stipend", "Expected stipend (₹ per month)"], ["expected_ctc", "Expected salary (for jobs)"],
    ["available_from", "When can you start?"], ["duration", "Internship duration you can do"],
    ["notice_period", "Notice period"], ["experience_years", "Years of work experience"],
    ["current_title", "Current role"], ["relocate", "Willing to relocate?", ["Yes", "No"]],
    ["work_auth", "Allowed to work in India?", ["Yes", "No"]], ["sponsorship", "Need visa sponsorship?", ["No", "Yes"]],
    ["languages", "Languages you speak"], ["hear_about", "\"How did you hear about us?\" answer"],
  ]],
  ["Ready-made answers", [
    ["headline", "One-line headline", "area"], ["skills", "Skills", "area"],
    ["why_hire", "Default cover letter (used when a job has no tailored one)", "area"],
  ]],
];
export const IMPORTANT = ["full_name", "email", "phone_local", "city", "pincode", "dob", "gender", "college", "grad_year",
  "cgpa", "expected_stipend", "available_from", "duration", "linkedin"];
export const DOC_TAGS = ["Certificate", "Marksheet / transcript", "ID proof", "Portfolio", "Other"];

// ---------------------------------------------------------------- Startups page marks (emailed / applied / saved / skip)
// Saved here at once and shared like the other marks, so every browser's Startups page shows the same Applied list.
export const startupMarks = {
  all: () => LS.get("is_startup_marks", {}),
  set: (key, state, name = "", url = "") => {
    const m = startupMarks.all();
    if (TAKEN.includes(state) && !TAKEN.includes(m[key]?.state)) shared.notify("applied", { title: "", company: name || key, url });
    m[key] = { state, at: Date.now(), by: who.get(), name, sharedOk: false };
    LS.set("is_startup_marks", m);
    dispatchEvent(new Event("is-shared"));
    if (shared.on()) shared.push({ what: "startup", key, state, name, at: m[key].at, by: who.get() }).then((ok) => {
      if (!ok) return;
      const n = startupMarks.all();
      if (n[key] && n[key].at === m[key].at) { n[key].sharedOk = true; LS.set("is_startup_marks", n); }
    });
  },
  unsynced: () => Object.entries(startupMarks.all()).filter(([, x]) => !x.sharedOk),
  // newest mark per startup: this browser's and everyone's shared ones
  latest: () => {
    const out = {};
    for (const r of shared.recs()) if (r.what === "startup" && r.key && (!out[r.key] || (r.at || 0) > out[r.key].at)) out[r.key] = { state: r.state || "", at: r.at || 0, by: r.by || "", name: r.name || "" };
    for (const [k, x] of Object.entries(startupMarks.all())) if (!out[k] || x.at > out[k].at) out[k] = { state: x.state, at: x.at, by: x.by || "", name: x.name || "" };
    return out;
  },
};

// ---------------------------------------------------------------- companies already applied to (any page, anyone)
// One answer for every page: a company you or a helper applied to or emailed, from the Jobs, Companies, Careers or
// Startups page, on any computer. Pages move these companies down (or to their Applied tab) and warn before a repeat.
const TAKEN = ["emailed", "applied", "replied"];
const SUFFIX = /\b(private|pvt|ltd|limited|llp|llc|inc|corp(oration)?|co|company|technologies|technology|tech|solutions|labs?|software|systems|india|global|ai)\b\.?/g;
export const coName = (n0) => {  // 'Seaport AI', 'SeaportAI Pvt Ltd' -> 'seaport' (same as applied.co_norm in Python)
  let n = (n0 || "").toLowerCase().replace(/&/g, " and ").replace(SUFFIX, " ").replace(/[^a-z0-9]+/g, "");
  while (n.length > 5) {
    const m = n.replace(/(?:ai|tech|labs?|technologies|solutions|software|systems|india|pvtltd|ltd|inc)$/, "");
    if (m === n || m.length < 3) break;
    n = m;
  }
  return n;
};
export const coDom = (d) => (d || "").toLowerCase().replace(/^https?:\/\//, "").replace(/^www\./, "").split("/")[0];
export const appliedCos = () => {
  const names = new Map(), doms = new Map();
  const add = (name, dom, info0) => {
    const info = { ...info0, at: info0.at ? new Date(info0.at).toISOString() : "" };
    const n = coName(name), d = coDom(dom);
    if (n && !names.has(n)) names.set(n, info);
    if (d && !doms.has(d)) doms.set(d, info);
  };
  for (const x of Object.values(marks.all())) if (x.what === "applied" && (x.co || x.dom)) add(x.co, x.dom, { at: x.at, by: x.by || "", how: x.by ? `${x.by} marked it applied` : "marked applied" });
  for (const [k, x] of Object.entries(startupMarks.latest())) if (TAKEN.includes(x.state)) add(x.name, k, { at: x.at, by: x.by || "", how: `${x.by ? `${x.by} ` : ""}${x.state === "emailed" ? "emailed them" : "applied"}` });
  return { names, doms, find: (name, dom) => names.get(coName(name)) || doms.get(coDom(dom)) || null };
};
