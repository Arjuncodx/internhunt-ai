chrome.storage.local.get(null, (s) => {
  const st = document.getElementById("status");
  if (s.profile && s.profile.email) {
    const ago = s.syncedAt ? Math.round((Date.now() - s.syncedAt) / 60000) : null;
    st.innerHTML = `<span class="ok">Ready</span> · ${s.profile.full_name || s.profile.email}<br>` +
      `<span class="muted">${s.resume ? "Resume ✓" : "No resume"} · profile updated ${ago == null ? "?" : ago < 60 ? ago + " min ago" : Math.round(ago / 60) + " h ago"}</span>`;
  } else {
    st.innerHTML = `<span class="bad">Not set up.</span> Open the InternSearch website once (and unlock it): your profile and resume load automatically.`;
  }
  const L = Object.entries(s.learned || {});
  if (L.length) {
    const box = document.getElementById("learn");
    box.innerHTML = "";
    for (const [q, a] of L) {
      const d = document.createElement("div");
      const x = document.createElement("span"); x.textContent = q;
      const y = document.createElement("span"); y.textContent = a; y.title = a;
      d.append(x, y);
      box.append(d);
    }
  }
  document.getElementById("site").onclick = () => chrome.tabs.create({ url: s.site || "http://127.0.0.1:8001/" });
});

document.getElementById("fill").onclick = async () => {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (tab) chrome.tabs.sendMessage(tab.id, { type: "fill", manual: true }).catch(() => {});
  window.close();
};
