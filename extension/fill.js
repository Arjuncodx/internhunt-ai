// InternSearch Autofill: fills application forms with your profile + resume. It NEVER presses Submit.
// Green outline = filled by InternSearch, yellow = needs you. Answers you type into yellow fields are remembered.
(() => {
  if (window.__internsearchFill) return;
  window.__internsearchFill = true;
  const TOP = window === window.top;
  const ATS = /greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|smartrecruiters\.com|myworkdayjobs\.com|workday|internshala\.com|unstop\.com|zohorecruit|freshteam|keka\.com|darwinbox|recruitee\.com|breezy\.hr|icims\.com|jobvite\.com|teamtailor|wellfound|cutshort|instahyre|google\.com\/forms|docs\.google\.com\/forms|forms\.gle|typeform\.com|tally\.so|jotform/;

  // ------------------------------------------------------------ data
  let S = { profile: {}, custom: [], resume: null, docs: [], jobs: [], learned: {} };
  let JOB = null; // the job this tab was opened for (from InternSearch)
  const load = () => new Promise((r) => chrome.storage.local.get(null, (s) => { S = { ...S, ...s }; r(); }));

  // ------------------------------------------------------------ text helpers
  const norm = (t) => (t || "").replace(/([a-z])([A-Z])/g, "$1 $2").replace(/[_\[\]\-.:]+/g, " ")
    .replace(/\(required\)|\brequired\b|\*/gi, " ").replace(/\s+/g, " ").trim().toLowerCase();
  const words = (t) => new Set(norm(t).split(" ").filter((w) => w.length > 2));
  const sim = (a, b) => {
    const A = words(a), B = words(b);
    if (!A.size || !B.size) return 0;
    let n = 0; A.forEach((w) => B.has(w) && n++);
    return n / Math.max(A.size, B.size);
  };
  // rich-text boxes (Internshala's cover letter is a Quill editor: a contenteditable div, not a textarea)
  const EDITOR = "[contenteditable=true][role=textbox],.ql-editor[contenteditable=true],.ProseMirror[contenteditable=true],"
    + ".public-DraftEditor-content[contenteditable=true],.note-editable[contenteditable=true],[contenteditable=true][aria-multiline=true]";
  const isLong = (el) => el.tagName === "TEXTAREA" || el.isContentEditable;
  const valueOf = (el) => (el.isContentEditable ? el.innerText : el.value) || "";
  const visible = (el) => {
    if (el.type === "file") {  // often hidden behind a nice button: count it if the box around it is on screen
      const box = el.closest("form,fieldset,[role=dialog]") || el.parentElement;
      return !!box && box.getClientRects().length > 0 && box.getBoundingClientRect().height > 0;
    }
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== "hidden" && st.display !== "none";
  };

  function labelOf(el) {
    const parts = [];
    const add = (t) => { t = (t || "").replace(/\s+/g, " ").trim(); if (t && t.length < 400 && !parts.includes(t)) parts.push(t); };
    const own = (node) => { // label text without the text of inputs/options inside it
      if (!node) return "";
      const c = node.cloneNode(true);
      c.querySelectorAll("input,select,textarea,option,button,[role=listbox]").forEach((x) => x.remove());
      return c.innerText || c.textContent || "";
    };
    const by = el.getAttribute("aria-labelledby");
    if (by) add(by.split(/\s+/).map((id) => own(document.getElementById(id))).join(" "));
    if (el.labels && el.labels.length) for (const l of el.labels) add(own(l));
    add(el.getAttribute("aria-label"));
    const grp = el.closest("fieldset,[role=group],[role=radiogroup]");
    if (grp) {
      const lg = grp.querySelector("legend") || (grp.getAttribute("aria-labelledby") && document.getElementById(grp.getAttribute("aria-labelledby")));
      if (lg) add(own(lg));
    }
    if (!parts.length) { // question text in a container above the field
      let n = el;
      for (let i = 0; i < 5 && n && parts.length === 0; i++) {
        n = n.parentElement;
        if (!n || n === document.body) break;
        const lab = n.querySelector(":scope > label, :scope > legend, :scope > [class*=label], :scope > [class*=Label], :scope > [class*=question], :scope > [class*=title], :scope > h3, :scope > h4, :scope > h5, :scope > p, :scope > span");
        if (lab && !lab.contains(el) && own(lab).trim()) { add(own(lab)); break; }
        const prev = n.previousElementSibling;
        if (prev && !prev.querySelector("input,textarea,select") && own(prev).trim()) { add(own(prev)); break; }
      }
    }
    add(el.getAttribute("placeholder"));
    add(el.getAttribute("data-placeholder"));
    add(el.getAttribute("data-automation-id"));
    add(el.getAttribute("data-qa"));
    add(el.name);
    add(el.id);
    return parts.filter((p) => !/^(attach|browse|upload|choose file|select\.*|none)$/i.test(p.trim()));
  }

  // ------------------------------------------------------------ what each field is
  // order matters: specific before general
  const RULES = [
    ["skip", /captcha|password|otp\b|one time|verification code|if (yes|other|so),? (please )?(specify|explain|describe)|referr?er('?s)? (name|email)|refer(red)? by|employee id|father|mother|guardian|spouse|emergency/],
    ["sslc_percent", /\b10th\b|sslc|class (x|10)\b|secondary school|matric/],
    ["hsc_percent", /\b12th\b|\bhsc\b|class (xii|12)\b|higher secondary|intermediate|\bpuc\b/],
    ["first_name", /\b(first|given|fore) ?name\b|^f ?name$/],
    ["last_name", /\b(last|family|sur) ?name\b|^l ?name$/],
    ["skip", /middle name/],
    ["college", /college|university|institut|school|alma mater/],
    ["current_company", /current (company|employer|organi[sz]ation)|present (company|employer)/],
    ["full_name", /^(your |full |legal |candidate s |applicant s )?(full )?name$|^name (as per|in full)|^full name|^legal name/],
    ["email", /e ?mail/],
    ["phone_code", /country code|dial(ing)? code|phone (country )?code|^code$/],
    ["phone", /phone|mobile|contact (no|number)|whats ?app|\bcell\b|telephone/],
    ["linkedin", /linked ?in/],
    ["github", /git ?hub/],
    ["portfolio", /portfolio|website|personal (site|url|page)|blog|other (link|url|website)|\burl\b|links?$/],
    ["pincode", /pin ?code|zip|postal/],
    ["dob", /date of birth|\bdob\b|birth ?date|birthday/],
    ["gender", /gender|\bsex\b/],
    ["nationality", /nationality|citizenship/],
    ["work_auth", /authori[sz]ed|eligib(le|ility) to work|right to work|legally|work permit/],
    ["sponsorship", /sponsor/],
    ["relocate", /relocat|willing to (work|move)|open to (work|move)/],
    ["address", /address|street/],
    ["city", /\bcity\b|current location|^location$|where (are you|do you) (based|live|located)|\btown\b|current (city|place)|^location city/],
    ["state", /\bstate\b|province/],
    ["country", /\bcountry\b/],
    ["grad_year", /graduat|passing (out|year)|pass(ing)? out|year of (completion|passing)|\bbatch\b|expected (year|completion)|end year/],
    ["start_year", /start year|year of (joining|admission)|start date of (degree|course)/],
    ["major", /major|branch|discipline|speciali[sz]ation|field of study|\bstream\b/],
    ["degree", /degree|qualification|education level|course name|^course$|program(me)?$/],
    ["cgpa", /cgpa|\bgpa\b|\bcpi\b|grade point|aggregate|percentage|\bmarks\b|\bscore\b/],
    ["experience_years", /years? of (work |professional )?experience|total (work )?experience|experience \(?in years|how many years|^experience$/],
    ["current_ctc", /current (ctc|salary|compensation|stipend)/],
    ["expected_stipend", /stipend/],
    ["expected_ctc", /expected (ctc|salary|compensation|pay)|salary expectation|desired (salary|pay|compensation)|\bctc\b/],
    ["notice_period", /notice period/],
    ["available_from", /start date|join(ing)? date|earliest|when can you (start|join)|availab(le|ility)|date you can start/],
    ["duration", /duration|how long|how many months/],
    ["current_title", /current (title|role|designation|position)|job title/],
    ["languages", /languages?( known| spoken)?$/],
    ["hear_about", /hear about|how did you (find|learn|know|come)|where did you (find|see|hear)|^source$/],
    ["skills", /^(key |technical |your )?skills?( set)?$|skills you have|list (your )?skills/],
    ["headline", /headline|tagline/],
    ["cover", /cover letter|why (should|would|do) (we|you)|why (are you|you re) (interested|a good fit|applying)|why (this|our|do you want)|motivation|about (yourself|you)\b|tell us (about|why)|introduce yourself|additional (information|details|comments)|anything else|describe (yourself|why|your interest)|what makes you|why .*(hire|join|fit)|summary|statement of purpose/],
  ];
  const YESNO = { relocate: "Yes", work_auth: "Yes", sponsorship: "No" };

  function classify(el, labels) {
    const ac = (el.getAttribute("autocomplete") || "").toLowerCase();
    const acMap = { "given-name": "first_name", "family-name": "last_name", name: "full_name", email: "email", tel: "phone",
      "tel-national": "phone", "address-level2": "city", "address-level1": "state", "postal-code": "pincode",
      "country-name": "country", country: "country", "street-address": "address", "address-line1": "address", bday: "dob",
      organization: "current_company", url: "portfolio", sex: "gender" };
    if (acMap[ac]) return acMap[ac];
    if (el.type === "email") return "email";
    for (const raw of labels) {
      const t = norm(raw);
      if (!t) continue;
      for (const [key, re] of RULES) {
        if (re.test(t)) {
          if (key === "cover" && !isLong(el) && !(el.maxLength > 200)) continue;
          if (key === "skills" && isLong(el) && /why|describe/.test(t)) return "cover";
          return key;
        }
      }
    }
    if (isLong(el) && labels.some((l) => /letter|why|about|tell|hired/i.test(l))) return "cover";
    return null;
  }

  function phoneStyle(form) {
    const hasCode = [...(form || document).querySelectorAll("select,input")].some((x) => /country ?code|dial|phone.*code/.test(norm(labelOf(x).join(" "))));
    const indian = /\.in$|internshala|unstop|naukri|instahyre|cutshort|keka|darwinbox|zoho/.test(location.hostname);
    return hasCode || indian ? "local" : "intl";
  }

  function valueFor(key, el, labels, form) {
    const p = S.profile || {};
    switch (key) {
      case "skip": return null;
      case "full_name": return p.full_name || [p.first_name, p.last_name].filter(Boolean).join(" ");
      case "phone": {
        if (el.maxLength > 0 && el.maxLength <= 10) return p.phone_local;
        return phoneStyle(form) === "local" ? p.phone_local : `${p.phone_code || "+91"} ${p.phone_local}`;
      }
      case "phone_code": return p.phone_code || "+91";
      case "nationality": return /citizenship|nationality/.test(norm(labels[0])) ? "Indian" : p.country;
      case "cover": return (JOB && JOB.cover) || p.why_hire;
      case "current_ctc": return "0";
      case "cgpa": {
        const t = norm(labels.join(" "));
        if (/percent|%/.test(t) && !/cgpa|gpa/.test(t)) return p.cgpa ? String(Math.round(parseFloat(p.cgpa) * 9.5 * 10) / 10) : "";
        return p.cgpa;
      }
      case "expected_stipend": return p.expected_stipend;
      case "experience_years": return el.type === "number" ? "0" : p.experience_years || "0";
      default: return p[key] ?? YESNO[key];
    }
  }

  function customAnswer(labels) { // your own Q&A + answers learned from forms you filled before
    const q = labels[0] || "";
    const nq = norm(q);
    if (!nq || nq.length < 4) return null;
    if (S.learned && S.learned[nq]) return S.learned[nq];
    let best = null, bestS = 0;
    for (const c of S.custom || []) {
      const s = sim(c.q, q);
      if (s > bestS) { best = c.a; bestS = s; }
    }
    for (const [k, v] of Object.entries(S.learned || {})) {
      const s = sim(k, q);
      if (s > bestS) { best = v; bestS = s; }
    }
    return bestS >= 0.6 ? best : null;
  }

  // ------------------------------------------------------------ setting values (React/Vue/Angular safe)
  function setNative(el, v) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    el.dispatchEvent(new FocusEvent("focus", { bubbles: false }));
    el.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, v);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    el.dispatchEvent(new FocusEvent("blur", { bubbles: false }));
  }

  function fmtDate(v, el) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v || "");
    if (!m) return v;
    if (el.type === "date") return v;
    const ph = (el.placeholder || "").toLowerCase();
    if (/mm.?dd/.test(ph)) return `${m[2]}/${m[3]}/${m[1]}`;
    return `${m[3]}/${m[2]}/${m[1]}`;
  }

  function pickOption(options, value) { // options: [{el, text}]
    const v = norm(value);
    if (!v) return null;
    const yes = /^(yes|true|y)$/.test(v), no = /^(no|false|n)$/.test(v);
    const tries = [
      (t) => t === v,
      (t) => (yes && /^yes\b/.test(t)) || (no && /^no\b/.test(t)),
      (t) => v.length > 2 && t.startsWith(v),
      (t) => v.length > 3 && t.includes(v),
      (t) => t.length > 2 && v.includes(t),
      (t) => /^immediate/.test(v) && /immediate|right away|now/.test(t),
      (t) => v === "india" && /\bindia\b/.test(t),
      (t) => v === "indian" && /\bindia/.test(t),
      (t) => /^\+?91$/.test(v) && /\+?91\b|india/.test(t),
    ];
    for (const f of tries) {
      const o = options.find((o) => o.text && f(norm(o.text)));
      if (o) return o;
    }
    return null;
  }

  async function fillCombobox(el, value) { // react-select / Ashby / Workday style searchable dropdowns
    setNative(el, value);
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    for (let i = 0; i < 8; i++) {
      await new Promise((r) => setTimeout(r, 150));
      const opts = [...document.querySelectorAll('[role=option],[class*="select__option"],[id*="-option-"]')]
        .filter(visible).map((o) => ({ el: o, text: o.innerText }));
      const o = pickOption(opts, value) || (opts.length === 1 ? opts[0] : null);
      if (o) { o.el.dispatchEvent(new MouseEvent("mousedown", { bubbles: true })); o.el.click(); return true; }
    }
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    return false;
  }

  function b64File(f) {
    const bin = atob(f.b64);
    const buf = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
    return new File([buf], f.name, { type: f.type || "application/pdf" });
  }

  function attach(el, f) {
    try {
      const dt = new DataTransfer();
      dt.items.add(b64File(f));
      el.files = dt.files;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      if (!el.files.length) throw new Error("not kept");
      return true;
    } catch {
      const zone = el.closest("[class*=drop],[class*=upload],[data-automation-id*=file]") || el.parentElement;
      if (!zone) return false;
      const dt = new DataTransfer();
      dt.items.add(b64File(f));
      for (const t of ["dragenter", "dragover", "drop"]) zone.dispatchEvent(new DragEvent(t, { bubbles: true, cancelable: true, dataTransfer: dt }));
      return true;
    }
  }

  // ------------------------------------------------------------ marking
  const GREEN = "2px solid #16a34a", YELLOW = "2px solid #f59e0b";
  function mark(el, ok) {
    const target = el.type === "radio" || el.type === "checkbox" ? el.closest("fieldset,[role=radiogroup],[role=group]") || el.parentElement : el;
    if (!target) return;
    target.style.outline = ok ? GREEN : YELLOW;
    target.style.outlineOffset = "2px";
    target.dataset.isMark = ok ? "ok" : "todo";
  }

  function learnFrom(el, labels) { // remember what you type into a field we couldn't fill
    if (el.dataset.isLearn) return;
    el.dataset.isLearn = "1";
    el.addEventListener(el.isContentEditable ? "blur" : "change", () => {  // editable divs fire no "change"
      const v = el.tagName === "SELECT" ? el.options[el.selectedIndex]?.text : valueOf(el);
      const k = norm(labels[0]);
      if (!k || !v || !String(v).trim() || el.type === "file" || el.type === "password") return;
      S.learned = { ...(S.learned || {}), [k]: String(v).slice(0, 3000) };
      chrome.storage.local.set({ learned: S.learned });
      const t = el.type === "radio" ? el.closest("fieldset,[role=radiogroup]") || el.parentElement : el;
      if (t) t.style.outline = GREEN;
      const e = ENTRIES.find((x) => x.el === el || (el.type === "radio" && x.el.name === el.name));
      if (e && !e.ok) { e.ok = true; e.value = short(v, 70); totals.todo = Math.max(0, totals.todo - 1); totals.filled++; if (TOP) showPanel(); }
    });
  }

  // ------------------------------------------------------------ filling
  const isEmpty = (el) => {
    if (el.tagName === "SELECT") return el.selectedIndex <= 0 || !el.value || /^(select|choose|--|please)/i.test(el.options[el.selectedIndex]?.text || "");
    return !valueOf(el).trim();
  };
  const required = (el, labels) => el.required || el.getAttribute("aria-required") === "true" || labels.some((l) => /\*\s*$/.test(l));

  function fields(root = document) {
    return [...root.querySelectorAll("input,textarea,select," + EDITOR)].filter((el) => {
      if (el.isContentEditable && el.parentElement && el.parentElement.closest("[contenteditable=true]")) return false; // inside another editor
      const t = (el.type || "").toLowerCase();
      if (["hidden", "submit", "button", "image", "reset", "password", "search", "checkbox"].includes(t)) return false;
      if (el.disabled || el.readOnly) return false;
      if (/captcha|recaptcha|honeypot|g-recaptcha/i.test(el.name + el.id + el.className)) return false;
      return visible(el);
    });
  }

  // every field touched, so the panel can list them and jump to each one
  const ENTRIES = [];  // {el, label, value, ok}
  const short = (s, n = 60) => { s = String(s || "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
  function note(el, label, value, ok, res) {
    const i = ENTRIES.findIndex((x) => x.el === el);
    const e = { el, label: short(label || "Field", 50), value: short(value, 70), ok };
    if (i >= 0) ENTRIES[i] = e; else ENTRIES.push(e);
    if (res) (res.items ||= []).push({ label: e.label, value: e.value, ok });
  }

  let busy = false;
  async function fill({ onlyNew = false } = {}) {
    if (busy) return null;
    busy = true;
    const res = { filled: 0, todo: 0, resume: false, unknown: [], items: [] };
    try {
      await load();
      const done = new Set();
      const radios = {};
      for (const el of fields()) {
        if (onlyNew && el.dataset.isSeen) continue;
        el.dataset.isSeen = "1";
        if (el.type === "radio") { (radios[el.name || labelOf(el)[0]] ||= []).push(el); continue; }
        const labels = labelOf(el);
        if (el.type === "file") {
          const t = norm(labels.join(" "));
          if (/cover/.test(t)) continue;
          const doc = (S.docs || []).find((d) => d.tag && t.includes(norm(d.tag)));
          const f = doc || (/resume|cv|bio ?data|attach|upload|document|file/.test(t) || fields().filter((x) => x.type === "file").length === 1 ? S.resume : null);
          if (f && f.b64 && !(el.files && el.files.length) && attach(el, f)) { res.filled++; res.resume ||= f === S.resume; mark(el, true); note(el, labels[0] || "Resume", "📎 " + f.name, true, res); }
          continue;
        }
        if (!isEmpty(el)) continue;
        const key = classify(el, labels);
        if (key === "skip") continue;
        let v = key ? valueFor(key, el, labels, el.form) : null;
        if (v == null || v === "") v = customAnswer(labels);
        if (v == null || v === "") {
          if (required(el, labels) || key) { res.todo++; mark(el, false); res.unknown.push(labels[0] || key); note(el, labels[0] || key, "", false, res); }
          learnFrom(el, labels);
          continue;
        }
        v = String(v);
        let ok = false;
        if (el.tagName === "SELECT") {
          const o = pickOption([...el.options].map((o) => ({ el: o, text: o.text })), v);
          if (o) { setNative(el, o.el.value); ok = true; }
        } else if (el.getAttribute("role") === "combobox" || el.getAttribute("aria-autocomplete") === "list" || /select__input/.test(el.className)) {
          ok = await fillCombobox(el, v);
        } else if (el.isContentEditable) {
          el.focus();
          const sel = getSelection(), range = document.createRange();
          range.selectNodeContents(el); sel.removeAllRanges(); sel.addRange(range);  // replace Quill's empty <p><br></p>
          document.execCommand("insertText", false, v);
          if (!valueOf(el).trim()) { el.innerText = v; el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: v })); }
          el.dispatchEvent(new Event("change", { bubbles: true }));
          ok = !!valueOf(el).trim();
        } else {
          if (key === "dob" || key === "available_from") v = fmtDate(v, el);
          if (el.type === "number") v = (v.match(/\d+(\.\d+)?/) || [""])[0];
          if (el.maxLength > 0 && v.length > el.maxLength) v = v.slice(0, el.maxLength);
          if (v) { setNative(el, v); ok = true; }
        }
        if (ok) { res.filled++; mark(el, true); done.add(el); note(el, labels[0] || key, v, true, res); }
        else { res.todo++; mark(el, false); res.unknown.push(labels[0] || key); note(el, labels[0] || key, "", false, res); learnFrom(el, labels); }
      }
      for (const group of Object.values(radios)) { // yes/no and multiple-choice questions
        if (group.some((r) => r.checked)) continue;
        const optText = (l) => group.some((r) => [...(r.labels || [])].some((x) => x.innerText.trim() === l) || r.value === l || r.name === l);
        let q = labelOf(group[0]).filter((l) => !optText(l));
        if (!q.length) { // question written above the options: walk back from the first option
          let n = (group[0].labels && group[0].labels[0]) || group[0];
          for (let i = 0; i < 6 && n && !q.length; i++) {
            let p = n.previousElementSibling;
            while (p && p.querySelector && p.querySelector("input[type=radio]")) p = p.previousElementSibling;
            if (p && (p.innerText || "").trim()) q = [p.innerText.trim()];
            n = n.parentElement;
          }
        }
        const key = classify(group[0], q.length ? q : labelOf(group[0]));
        let v = key && key !== "skip" ? valueFor(key, group[0], q, group[0].form) : null;
        if (v == null || v === "") v = customAnswer(q);
        const opts = group.map((r) => ({ el: r, text: (r.labels && r.labels[0] ? r.labels[0].innerText : r.value) || r.value }));
        const o = v != null && v !== "" ? pickOption(opts, String(v)) : null;
        if (o) { o.el.click(); res.filled++; mark(group[0], true); note(group[0], q[0] || key, o.text, true, res); } else if (key || group.some((r) => r.required)) {
          res.todo++; mark(group[0], false); res.unknown.push(q[0] || key); note(group[0], q[0] || key, "", false, res);
          group.forEach((r) => learnFrom(r, q));
        }
      }
    } finally {
      busy = false;
    }
    console.info("[InternSearch]", "v" + chrome.runtime.getManifest().version, "filled", res.filled, "need you", res.todo,
      "fields seen:", fields().map((f) => `${f.tagName.toLowerCase()}${f.isContentEditable ? "[editable]" : ""} ${classify(f, labelOf(f))} | ${(labelOf(f)[0] || "").slice(0, 40)}`));
    if (!onlyNew || res.filled || res.todo) report(res, onlyNew);
    return res;
  }

  // ------------------------------------------------------------ panel (top frame only)
  const totals = { filled: 0, todo: 0, resume: false, frames: {} };
  function report(res, add) {
    if (TOP) addTotals("top", res, add);
    else chrome.runtime.sendMessage({ type: "frame-report", res, add, frame: location.href });
  }
  function addTotals(key, res, add) {
    if (res.hasForm) { if (!totals.filled && !totals.todo) showPill(); return; }
    const old = totals.frames[key];
    totals.frames[key] = add && old ? { filled: old.filled + res.filled, todo: old.todo + res.todo, resume: old.resume || res.resume,
      items: [...(old.items || []), ...(res.items || [])] } : res;
    const all = Object.values(totals.frames);
    totals.filled = all.reduce((a, r) => a + r.filled, 0);
    totals.todo = all.reduce((a, r) => a + r.todo, 0);
    totals.resume = all.some((r) => r.resume);
    if (totals.filled || totals.todo) showPanel();
  }

  let host;
  function ui() {
    if (host) return host.shadowRoot;
    host = document.createElement("div");
    host.style.cssText = "position:fixed;right:18px;bottom:18px;z-index:2147483647";
    const sh = host.attachShadow({ mode: "open" });
    sh.innerHTML = `<style>
      *{box-sizing:border-box;font-family:Inter,Segoe UI,system-ui,sans-serif}
      .pill{all:unset;cursor:pointer;display:flex;align-items:center;gap:8px;background:#4f46e5;color:#fff;font-size:14px;font-weight:600;padding:11px 16px;border-radius:999px;box-shadow:0 6px 24px #4f46e555}
      .pill:hover{background:#4338ca}
      .card{width:330px;background:#fff;color:#0f172a;border-radius:18px;box-shadow:0 12px 40px #0f172a33;padding:16px;font-size:13px;line-height:1.45}
      .h{display:flex;align-items:center;justify-content:space-between;font-weight:700;font-size:14px;margin-bottom:8px}
      .x{all:unset;cursor:pointer;color:#64748b;font-size:18px;line-height:1;padding:2px 6px}
      .row{display:flex;gap:8px;align-items:center;margin:4px 0}
      .dot{width:10px;height:10px;border-radius:3px;flex:none}
      .tip{background:#f1f5f9;border-radius:12px;padding:10px;margin-top:10px;color:#334155}
      .btns{display:flex;gap:6px;margin-top:12px;flex-wrap:wrap}
      button.b{all:unset;cursor:pointer;border-radius:999px;padding:7px 12px;font-weight:600;font-size:12.5px;border:1px solid #cbd5e1;color:#0f172a}
      button.p{background:#4f46e5;border-color:#4f46e5;color:#fff}
      .cv{max-height:110px;overflow:auto;white-space:pre-wrap;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:8px;margin-top:6px;color:#334155}
      .muted{color:#64748b}
      .card{width:360px;max-height:78vh;overflow:auto}
      .steps{display:flex;gap:4px;margin:2px 0 10px}
      .st{flex:1;text-align:center;font-size:11px;font-weight:600;padding:5px 2px;border-radius:8px;background:#f1f5f9;color:#94a3b8}
      .st.done{background:#dcfce7;color:#166534}.st.now{background:#4f46e5;color:#fff}
      .sec{font-weight:700;margin:10px 0 4px}
      .list{display:flex;flex-direction:column;gap:2px;max-height:190px;overflow:auto}
      .f{display:flex;align-items:center;gap:8px;padding:5px 6px;border-radius:8px;cursor:pointer}
      .f:hover{background:#eef2ff}.f.todo{background:#fffbeb}.f.todo:hover{background:#fef3c7}
      .fl{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:#334155}
      .fv{max-width:45%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-weight:600;color:#0f172a}
      .fv.need{color:#b45309}
      details{margin-top:10px}summary{cursor:pointer;font-weight:600}
    </style><div id="root"></div>`;
    document.documentElement.appendChild(host);
    return sh;
  }

  function showPill() {
    if (!TOP) return;
    const root = ui().getElementById("root");
    if (root.dataset.mode === "panel") return;
    root.dataset.mode = "pill";
    root.innerHTML = `<button class="pill" title="Fill this form with your InternSearch profile and resume">⚡ Autofill this form</button>`;
    root.querySelector(".pill").onclick = () => chrome.runtime.sendMessage({ type: "fill-all" });
  }

  // jump to a field and make it blink, so you can see exactly what was filled
  function flash(el) {
    const t = el.type === "radio" || el.type === "checkbox" ? el.closest("fieldset,[role=radiogroup],[role=group]") || el.parentElement : el;
    const target = el.type === "file" ? el.closest("[class*=upload],[class*=drop],label,div") || el.parentElement || el : t;
    target.scrollIntoView({ behavior: "smooth", block: "center" });
    const old = target.style.boxShadow;
    let n = 0;
    const iv = setInterval(() => { target.style.boxShadow = n++ % 2 ? old : "0 0 0 6px rgba(79,70,229,.45)"; if (n > 6) { clearInterval(iv); target.style.boxShadow = old; } }, 280);
    if (el.focus && el.type !== "file") try { el.focus({ preventScroll: true }); } catch { /* not focusable */ }
  }

  let minimized = false;
  function showPanel() {
    if (!TOP) return;
    const root = ui().getElementById("root");
    root.dataset.mode = "panel";
    const cover = (JOB && JOB.cover) || "";
    // this page's fields (clickable) + fields inside embedded forms (listed only)
    const frameItems = Object.entries(totals.frames).filter(([k]) => k !== "top").flatMap(([, r]) => r.items || []);
    const here = ENTRIES.filter((e) => e.el.isConnected);
    const todo = [...here.filter((e) => !e.ok), ...frameItems.filter((e) => !e.ok)];
    const done = [...here.filter((e) => e.ok), ...frameItems.filter((e) => e.ok)];
    const row = (e, i, ok) => `<div class="f ${ok ? "ok" : "todo"}" data-i="${here.indexOf(e)}" title="${here.includes(e) ? "Show me this field" : "Inside the embedded form"}">
        <span class="dot" style="background:${ok ? "#16a34a" : "#f59e0b"}"></span>
        <span class="fl">${esc(e.label)}</span>${ok ? `<span class="fv">${esc(e.value)}</span>` : `<span class="fv need">fill this</span>`}</div>`;
    const submit = findSubmit();
    if (minimized) {
      root.innerHTML = `<button class="pill" id="max">⚡ ${totals.filled} filled · ${totals.todo} need you</button>`;
      root.querySelector("#max").onclick = () => { minimized = false; showPanel(); };
      return;
    }
    root.innerHTML = `<div class="card">
      <div class="h"><span>⚡ InternSearch Autofill</span><span><button class="x" id="min" title="Make small">–</button><button class="x" title="Close">×</button></span></div>
      ${JOB ? `<div class="muted" style="margin-bottom:8px">${esc(JOB.title || "")} · ${esc(JOB.company || "")}</div>` : ""}
      <div class="steps"><span class="st done">1 Open form ✓</span><span class="st done">2 Filled ✓</span><span class="st ${todo.length ? "now" : "done"}">3 Check${todo.length ? "" : " ✓"}</span><span class="st ${todo.length ? "" : "now"}">4 You submit</span></div>
      ${todo.length ? `<div class="sec">Needs you (${todo.length}) <span class="muted">· click to go there</span></div><div class="list">${todo.map((e, i) => row(e, i, false)).join("")}</div>` : ""}
      <div class="sec">Filled for you (${done.length})${totals.resume ? " · resume attached ✓" : ""} <span class="muted">· click to check</span></div>
      <div class="list">${done.map((e, i) => row(e, i, true)).join("") || `<div class="muted">Nothing filled yet.</div>`}</div>
      <div class="tip">${todo.length ? "<b>Next:</b> fill the yellow fields above (they're remembered for next time). Then" : "<b>All filled.</b> Read the form once, then"} press the site's own <b>${submit ? esc(short(submit.innerText || submit.value || "Submit", 24)) : "Submit"}</b> button${submit ? " (outlined in purple)" : ""}.
        InternSearch never submits for you. When the site confirms, this job is marked <b>Applied</b> by itself.</div>
      ${cover ? `<details><summary>Cover letter written for this job</summary><div class="cv">${esc(cover)}</div></details>` : ""}
      <div class="btns"><button class="b p" id="again">Fill again</button>${submit ? `<button class="b" id="gosub">Show the Submit button</button>` : ""}${cover ? `<button class="b" id="copy">Copy cover letter</button>` : ""}</div>
    </div>`;
    root.querySelectorAll(".f").forEach((d) => { d.onclick = () => { const e = here[+d.dataset.i]; if (e) flash(e.el); }; });
    root.querySelector(".x:not(#min)").onclick = () => { root.dataset.mode = ""; root.innerHTML = ""; };
    root.querySelector("#min").onclick = () => { minimized = true; showPanel(); };
    root.querySelector("#again").onclick = () => chrome.runtime.sendMessage({ type: "fill-all" });
    const gs = root.querySelector("#gosub");
    if (gs) gs.onclick = () => flash(submit);
    if (submit) { submit.style.outline = "3px solid #7c3aed"; submit.style.outlineOffset = "3px"; }
    const c = root.querySelector("#copy");
    if (c) c.onclick = () => { navigator.clipboard.writeText(cover); c.textContent = "Copied ✓"; };
  }

  // the form's own final button (only shown and outlined, never clicked)
  function findSubmit() {
    const cands = [...document.querySelectorAll("button,input[type=submit],[role=button]")].filter(visible);
    return cands.find((b) => b.type === "submit" && b.closest("form,[role=dialog],.modal") && SUBMIT_BTN.test((b.innerText || b.value || "").trim()))
      || cands.find((b) => /^#?submit$/i.test(b.id || ""))
      || cands.find((b) => SUBMIT_BTN.test((b.innerText || b.value || "").trim()) && b.closest("form,[role=dialog],.modal")) || null;
  }

  // ------------------------------------------------------------ job page without a form yet: guide to the Apply button
  const OPEN_BTN = /^\s*(apply( now| for this (job|position|role|internship))?|easy apply|apply on company (site|website)|i'?m interested|apply here)\s*[›»→>↗]?\s*$/i;
  function findOpenButton() {
    return [...document.querySelectorAll("button,a,[role=button],input[type=button]")].filter(visible)
      .find((b) => OPEN_BTN.test((b.innerText || b.value || b.getAttribute("aria-label") || "").trim())
        && !/already applied/i.test(b.innerText || "")) || null;
  }
  function showOpenStep() {
    if (!TOP || !JOB) return;
    const root = ui().getElementById("root");
    if (["panel", "applied", "open", "closed"].includes(root.dataset.mode)) return;
    const b = findOpenButton();
    if (!b) return showPill();
    root.dataset.mode = "open";
    b.style.outline = "3px solid #7c3aed"; b.style.outlineOffset = "3px";
    const label = short(b.innerText || b.value || "Apply", 24);
    root.innerHTML = `<div class="card">
      <div class="h"><span>⚡ InternSearch Autofill</span><button class="x" title="Close">×</button></div>
      <div class="muted" style="margin-bottom:8px">${esc(JOB.title || "")} · ${esc(JOB.company || "")}</div>
      <div class="steps"><span class="st now">1 Open form</span><span class="st">2 Filled</span><span class="st">3 Check</span><span class="st">4 You submit</span></div>
      <div class="tip" style="margin-top:6px">This is the job page. The application form opens when you press the site's <b>${esc(label)}</b> button (outlined in purple). It fills itself as soon as it appears. If the site asks you to log in, log in first.</div>
      <div class="btns"><button class="b p" id="open">Press “${esc(label)}” for me</button><button class="b" id="show">Show me the button</button></div>
    </div>`;
    root.querySelector(".x").onclick = () => { root.dataset.mode = "closed"; root.innerHTML = ""; };
    root.querySelector("#show").onclick = () => flash(b);
    root.querySelector("#open").onclick = () => { b.click(); root.innerHTML = `<div class="card"><div class="h"><span>⚡ Opening the form…</span></div><div class="muted">It fills itself when it appears.</div></div>`; };
  }
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  // ------------------------------------------------------------ noticing that you submitted (no "I applied" click needed)
  // You press the site's own Submit / Apply; when the page then says "application submitted", "thank you for applying"...
  // the job is recorded as applied and the InternSearch website marks it the next time it is open.
  const SUCCESS = /application (has been |was |is )?(successfully )?(submitted|received|sent|complete)|successfully applied|applied successfully|you('ve| have) (successfully |already )?applied|thank(s| you) for (applying|your application|submitting)|we('ve| have) received your application|application submitted/gi;
  const SUBMIT_BTN = /^\s*(submit|apply|apply now|submit application|send application|apply for this (job|position|role)|finish|complete( application)?|confirm( and submit)?|send)\s*[›»→>]?\s*$/i;
  const ARMED = "__internsearch_submit";
  let reported = false, watching = false;
  const successCount = () => (((document.body && document.body.innerText) || "").match(SUCCESS) || []).length;
  const isApplication = () => !!JOB || ATS.test(location.href) || !!document.querySelector("[data-is-mark]") || looksLikeForm();
  function arm() {
    if (reported) return;
    const base = successCount();
    try { sessionStorage.setItem(ARMED, JSON.stringify({ at: Date.now() })); } catch { /* storage blocked */ }
    watch(base);
  }
  // other signs a site shows after a real submission: a "thank you" address (Greenhouse /confirmation, Lever /thanks),
  // Internshala's "similar internships" pop-up that only opens after you apply, an "Already applied" button
  const DONE_URL = /\/(confirmation|thanks|thank-you|thankyou|success|application-submitted|applied)(\/|\?|#|$)|[?&]applicationId=/i;
  const shown = (sel) => [...document.querySelectorAll(sel)].some((e) => e.offsetParent !== null || getComputedStyle(e).position === "fixed" && e.getBoundingClientRect().height > 0);
  const alreadyApplied = () => [...document.querySelectorAll("button,a,span,div")].some((b) => b.childElementCount === 0
    && /^\s*(already applied|applied ✓|applied)\s*$/i.test(b.innerText || "") && b.offsetParent !== null && /button|btn|apply/i.test(`${b.tagName} ${b.className} ${b.parentElement?.className || ""}`));
  function doneSign(startUrl) {
    if (location.href !== startUrl && DONE_URL.test(location.href)) return "the site opened its thank-you page";
    if (/internshala\.com/.test(location.hostname) && shown("#similar_job_modal, .similar_job_modal, #application_submitted_modal")) return "Internshala confirmed the application";
    if (alreadyApplied()) return "the site now shows Already applied";
    return "";
  }
  function watch(base) {  // up to 3 minutes after Submit, on this page (forms that answer in place)
    if (watching) return;
    watching = true;
    const until = Date.now() + 180e3, startUrl = location.href;
    const tick = () => {
      if (reported) return;
      const n = successCount();
      if (n > base) {
        const text = (((document.body && document.body.innerText) || "").match(SUCCESS) || [""]).pop();
        return submitted(text);
      }
      const sign = doneSign(startUrl);
      if (sign) return submitted(sign);
      if (Date.now() < until) setTimeout(tick, 1500); else watching = false;
    };
    setTimeout(tick, 800);
  }
  function submitted(text) {
    reported = true;
    try { sessionStorage.removeItem(ARMED); } catch { /* storage blocked */ }
    chrome.runtime.sendMessage({ type: "applied", item: {
      job: JOB ? { id: JOB.id, title: JOB.title, company: JOB.company, url: JOB.url } : null,
      frameUrl: location.href, text: String(text || "").slice(0, 120), at: Date.now() } });
  }
  function showApplied(item) {
    if (!TOP) return;
    const root = ui().getElementById("root");
    root.dataset.mode = "applied";
    const what = item.job ? `${esc(item.job.title || "")} · ${esc(item.job.company || "")}` : esc(item.title || "this job");
    root.innerHTML = `<div class="card"><div class="h"><span>✅ Application submitted</span><button class="x" title="Close">×</button></div>
      <div class="muted" style="margin-bottom:6px">${what}</div>
      <div>The site confirmed it, so InternSearch marks it <b>Applied</b> on the website by itself (keep the InternSearch website open in a tab, or open it later).</div></div>`;
    root.querySelector(".x").onclick = () => { root.dataset.mode = ""; root.innerHTML = ""; };
  }
  document.addEventListener("submit", () => { if (isApplication()) arm(); }, true);
  document.addEventListener("click", (e) => {
    const b = e.target && e.target.closest && e.target.closest("button,input[type=submit],input[type=button],a,[role=button]");
    if (!b) return;
    const label = (b.innerText || b.value || b.getAttribute("aria-label") || "").trim();
    if (label.length < 40 && SUBMIT_BTN.test(label) && isApplication()) arm();
  }, true);

  // ------------------------------------------------------------ start
  const looksLikeForm = () => {
    const fs = fields();
    if (fs.some((f) => f.type === "file")) return true;
    return fs.filter((f) => { const k = classify(f, labelOf(f)); return k && k !== "skip"; }).length >= 2;
  };
  const sameSite = (a, b) => {
    const base = (h) => h.split(".").slice(-2).join(".");
    try { return base(new URL(a).hostname) === base(new URL(b).hostname); } catch { return false; }
  };
  const urlKey = (u) => { try { const x = new URL(u); return (x.hostname + x.pathname).replace(/\/$/, ""); } catch { return ""; } };

  chrome.runtime.onMessage.addListener((m) => {
    if (m.type === "fill") { totals.frames = {}; fill(); }
    if (m.type === "frame-report" && TOP) addTotals(m.frame, m.res, m.add);
    if (m.type === "applied-note") showApplied(m.item);
  });

  (async () => {
    await load();
    if (!S.profile || !S.profile.email) return; // not set up yet: open the InternSearch website once
    const who = await new Promise((r) => chrome.runtime.sendMessage({ type: "whoami" }, (x) => r(x || {})));
    JOB = who.job || null;
    if (!JOB) { // opened some other way: maybe it's a job InternSearch knows
      const here = urlKey(location.href);
      JOB = (S.jobs || []).find((j) => j.url && urlKey(j.url) === here) || null;
    }
    try {  // the Submit on the previous page led here: does this page say it worked?
      const a = JSON.parse(sessionStorage.getItem(ARMED) || "null");
      if (a && Date.now() - a.at < 180e3) watch(0);
    } catch { /* storage blocked */ }
    // the job page you opened from InternSearch already says you applied (e.g. Internshala's "Already applied" button)
    if (JOB && TOP) setTimeout(() => { if (!reported && alreadyApplied()) submitted("the site shows you already applied"); }, 2500);
    const auto = JOB && (sameSite(location.href, JOB.url || "") || ATS.test(location.href));
    let started = false, pilled = false;
    const check = () => {
      if (!looksLikeForm()) {  // the job page: the form opens after the site's Apply button
        if (auto && TOP && !started) showOpenStep();
        return;
      }
      if (auto) {
        fill({ onlyNew: started });
        started = true;
      } else if (TOP) showPill();
      else if (!pilled) { pilled = true; chrome.runtime.sendMessage({ type: "frame-report", res: { hasForm: true }, frame: location.href }); }
    };
    check();
    let t;
    const obs = new MutationObserver(() => { clearTimeout(t); t = setTimeout(check, 700); }); // forms that appear after "Apply"
    obs.observe(document.documentElement, { childList: true, subtree: true });
    setTimeout(() => obs.disconnect(), 20 * 60e3);
  })();
})();
