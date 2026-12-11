// Runs only on the InternSearch website (localhost or GitHub Pages). The website sends your profile, resume,
// documents and cover letters here; they are kept in this browser's extension storage, nowhere else.
(() => {
  const VERSION = chrome.runtime.getManifest().version;
  document.documentElement.dataset.internsearchExt = VERSION;
  const isApp = () => !!document.querySelector('meta[name="internsearch-app"]');
  const reply = (msg) => window.postMessage({ source: "internsearch-ext", ...msg }, location.origin);

  window.addEventListener("message", (e) => {
    const d = e.data;
    if (e.source !== window || !d || d.source !== "internsearch" || !isApp()) return;
    if (d.type === "sync") {
      chrome.storage.local.set({
        profile: d.profile || {}, custom: d.custom || [], resume: d.resume || null, docs: d.docs || [],
        jobs: d.jobs || [], site: location.href.split("#")[0], syncedAt: Date.now(),
      }, () => reply({ type: "synced", version: VERSION }));
    } else if (d.type === "open") {
      chrome.runtime.sendMessage({ type: "expect", job: d.job }, () => reply({ type: "expecting" }));
    } else if (d.type === "get") {
      chrome.storage.local.get(["learned", "syncedAt"], (s) => reply({ type: "state", version: VERSION, ...s }));
    } else if (d.type === "applied-get") {  // applications the extension saw you submit
      chrome.storage.local.get(["appliedLog"], ({ appliedLog = [] }) =>
        reply({ type: "applied-log", items: appliedLog.filter((x) => !(x.acked || {})[location.origin]) }));
    } else if (d.type === "applied-ack") {  // this website has marked them
      chrome.storage.local.get(["appliedLog"], ({ appliedLog = [] }) => {
        for (const x of appliedLog) if ((d.keys || []).includes(x.key)) x.acked = { ...(x.acked || {}), [location.origin]: Date.now() };
        chrome.storage.local.set({ appliedLog });
      });
    } else if (d.type === "forget") {
      chrome.storage.local.get(["learned"], ({ learned = {} }) => {
        delete learned[d.key];
        chrome.storage.local.set({ learned }, () => reply({ type: "state", version: VERSION, learned }));
      });
    }
  });
})();
