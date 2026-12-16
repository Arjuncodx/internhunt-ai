import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import App, { DATA, STATIC } from "./App.jsx";
import { shared } from "./store.js";

// ---------------------------------------------------------------- GitHub Pages build: unlock data.enc in the browser
const b64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
const hex = (buf) => [...new Uint8Array(buf)].map((x) => x.toString(16).padStart(2, "0")).join("");
const unhex = (h) => Uint8Array.from(h.match(/../g).map((x) => parseInt(x, 16)));

async function deriveKey(password, env) {
  const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveBits"]);
  return crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: b64(env.salt), iterations: env.iter }, base, 256);
}

async function open(env, rawKey) {
  const key = await crypto.subtle.importKey("raw", rawKey, "AES-GCM", false, ["decrypt"]);
  const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64(env.iv) }, key, b64(env.ct));
  const text = await new Response(new Blob([plain]).stream().pipeThrough(new DecompressionStream("gzip"))).text();
  return JSON.parse(text);
}

function Unlock({ onOpen }) {
  const [env, setEnv] = useState(null);
  const [pw, setPw] = useState("");
  const [remember, setRemember] = useState(true);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetch(`data.enc?t=${Date.now()}`).then((r) => {
      if (!r.ok) throw new Error("No data published yet. The first hourly run creates it.");
      return r.json();
    }).then(async (e) => {
      setEnv(e);
      const saved = localStorage.getItem("is_key");  // remembered on this device: the key, not the password
      if (saved && saved.startsWith(e.salt + ":")) {
        try { onOpen(await open(e, unhex(saved.split(":")[1]))); } catch { localStorage.removeItem("is_key"); }
      }
    }).catch((e) => setErr(e.message));
  }, [onOpen]);

  const submit = async (ev) => {
    ev.preventDefault();
    if (!env) return;
    setBusy(true); setErr("");
    try {
      const raw = await deriveKey(pw, env);
      const data = await open(env, raw);
      if (remember) localStorage.setItem("is_key", `${env.salt}:${hex(raw)}`);
      onOpen(data);
    } catch { setErr("Wrong password."); }
    setBusy(false);
  };

  return (
    <div className="grid min-h-screen place-items-center bg-[#e9eaf0] p-4">
      <form onSubmit={submit} className="w-full max-w-sm rounded-[28px] bg-white p-9 shadow-sm">
        <h1 className="mb-1 text-[22px] font-semibold">InternSearch</h1>
        <p className="mb-6 text-sm text-slate-500">Enter your password to open your job search.</p>
        <input type="password" className="input" placeholder="Password" autoFocus value={pw} onChange={(e) => setPw(e.target.value)} />
        <label className="mt-3 flex items-center gap-2 text-sm text-slate-600">
          <input type="checkbox" className="check" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> Remember on this device
        </label>
        <button className="btn-primary mt-4 w-full" disabled={busy || !env || !pw}>
          {busy ? "Opening…" : !env && !err ? "Loading your jobs…" : "Open"}
        </button>
        {err && <div className="mt-3 text-sm text-rose-600">{err}</div>}
      </form>
    </div>
  );
}

function Root() {
  const [ready, setReady] = useState(!STATIC);
  if (!ready) return <Unlock onOpen={(d) => { DATA.pages = d; shared.init(d?._meta?.sync).catch(() => {}).finally(() => setReady(true)); }} />;
  return <App />;
}

createRoot(document.getElementById("root")).render(<StrictMode><Root /></StrictMode>);
