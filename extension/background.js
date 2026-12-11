// Remembers which tab you opened from InternSearch (so that tab fills itself) and relays messages between
// the frames of a tab (application forms are often inside an iframe).
const TTL = 2 * 3600e3;

async function tabs() {
  const { tabJobs = {} } = await chrome.storage.session.get("tabJobs");
  for (const [k, v] of Object.entries(tabJobs)) if (Date.now() - v.at > TTL) delete tabJobs[k];
  return tabJobs;
}

chrome.runtime.onMessage.addListener((m, sender, reply) => {
  const tabId = sender.tab && sender.tab.id;
  if (m.type === "expect") {
    chrome.storage.session.set({ expect: { job: m.job, tab: tabId, at: Date.now() } }).then(() => reply({ ok: true }));
    return true;
  } else if (m.type === "whoami") {
    tabs().then((t) => reply({ job: t[tabId] ? t[tabId].job : null }));
    return true;
  } else if (m.type === "fill-all" && tabId != null) {
    chrome.tabs.sendMessage(tabId, { type: "fill", manual: true });
  } else if (m.type === "frame-report" && tabId != null) {
    chrome.tabs.sendMessage(tabId, { ...m, type: "frame-report" }, { frameId: 0 }).catch(() => {});
  } else if (m.type === "applied") {
    logApplied(m.item, sender.tab).then((item) => {
      if (item && tabId != null) chrome.tabs.sendMessage(tabId, { type: "applied-note", item }, { frameId: 0 }).catch(() => {});
    });
  }
});

// Applications you submitted (the page said "application submitted"): kept until each InternSearch website you
// open (GitHub site, PC app) has marked them applied.
async function logApplied(it, tab) {
  const { appliedLog = [] } = await chrome.storage.local.get("appliedLog");
  const url = (tab && tab.url) || it.frameUrl || "";
  const key = (it.job && it.job.id) || url.split(/[?#]/)[0];
  if (appliedLog.some((x) => x.key === key && Date.now() - x.at < 12 * 3600e3)) return null;  // same job, same day
  const item = { key, job: it.job, url, title: (tab && tab.title) || "", text: it.text, at: it.at || Date.now(), acked: {} };
  const keep = appliedLog.filter((x) => Date.now() - x.at < 14 * 86400e3).slice(-99);
  await chrome.storage.local.set({ appliedLog: [...keep, item] });
  return item;
}

chrome.tabs.onCreated.addListener(async (tab) => {
  const { expect } = await chrome.storage.session.get("expect");
  if (!expect || Date.now() - expect.at > 20000) return;
  if (tab.openerTabId != null && expect.tab != null && tab.openerTabId !== expect.tab) return;
  const t = await tabs();
  t[tab.id] = { job: expect.job, at: Date.now() };
  await chrome.storage.session.set({ tabJobs: t, expect: null });
});

chrome.tabs.onRemoved.addListener(async (id) => {
  const t = await tabs();
  if (t[id]) { delete t[id]; chrome.storage.session.set({ tabJobs: t }); }
});
