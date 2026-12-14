"use strict";

/* ---------------------------------------------------------------- util */
const $ = (s, el = document) => el.querySelector(s);
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (v === true) el.setAttribute(k, "");
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const view = $("#view");
// replaceChildren that skips null/false and flattens arrays (replaceChildren(null) writes the text "null")
function fill(el, ...nodes) {
  el.replaceChildren(...nodes.flat(Infinity).filter((n) => n != null && n !== false));
}

function toast(msg, ms = 3500) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), ms);
}

class AuthError extends Error {}
async function api(method, url, body, opts = {}) {
  const res = await fetch(url, {
    method,
    headers: body !== undefined && !(body instanceof Blob) ? { "Content-Type": "application/json", ...(opts.headers || {}) } : opts.headers,
    body: body === undefined ? undefined : body instanceof Blob ? body : JSON.stringify(body),
  });
  if (res.status === 401 && !url.endsWith("/login")) { showLogin(); throw new AuthError(); }
  if (!res.ok) {
    let msg = res.statusText;
    try { const j = await res.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {}
    const e = new Error(msg); e.status = res.status; throw e;
  }
  const ct = res.headers.get("content-type") || "";
  return ct.includes("json") ? res.json() : res.text();
}

const pad = (n) => String(n).padStart(2, "0");
function fmtTime(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const hh = Math.floor(sec / 3600), mm = Math.floor((sec % 3600) / 60), ss = sec % 60;
  return hh ? `${hh}:${pad(mm)}:${pad(ss)}` : `${pad(mm)}:${pad(ss)}`;
}
const fmtDate = (ts) => new Date(ts * 1000).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });

const STATUS = {
  created: ["Waiting for upload", ""], recording: ["Recording", "rec"], splitting: ["Splitting audio", "warn"],
  finalizing: ["Processing", "warn"], summarizing: ["Summarizing", "warn"], done: ["Done", "ok"], failed: ["Needs attention", "bad"],
};
const statusBadge = (s) => h("span", { class: "badge " + (STATUS[s]?.[1] || "") }, STATUS[s]?.[0] || s);
const hue = (name) => { let x = 0; for (const c of name) x = (x * 31 + c.charCodeAt(0)) % 360; return x; };

const LS = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
};

function modal(title, body, actions) {
  const bg = h("div", { class: "modal-bg", role: "dialog", "aria-modal": "true", "aria-label": title });
  const box = h("div", { class: "modal" });
  const close = () => { bg.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const set = (b, a) => fill(box, h("h2", null, title), b, h("div", { class: "row modal-actions" }, h("span", { class: "spacer" }), a));
  set(body, actions);
  bg.append(box);
  bg.addEventListener("mousedown", (e) => { if (e.target === bg) close(); });
  document.addEventListener("keydown", onKey);
  document.body.append(bg);
  const first = box.querySelector("input[type=text], textarea");
  if (first) first.focus();
  return { close, set, box };
}

async function fetchOrgs() { try { return await api("GET", "/api/orgs"); } catch (e) { if (e instanceof AuthError) throw e; return []; } }

function orgSelect(orgs, value, { all, none, onchange, id } = {}) {
  const sel = h("select", { id, onchange: (e) => onchange && onchange(e.target.value) },
    all ? h("option", { value: "" }, "All organizations") : null,
    none ? h("option", { value: all ? "none" : "" }, "No organization") : null,
    orgs.map((o) => h("option", { value: o.id }, `${o.name} · ${o.terms} terms`)));
  sel.value = value ?? "";
  if (sel.value !== (value ?? "")) sel.value = all ? "" : (none ? "" : (orgs[0]?.id || ""));
  return sel;
}

let cleanup = null;
function mount(...nodes) {
  if (cleanup) { cleanup(); cleanup = null; }
  fill(view, nodes);
}

/* ---------------------------------------------------------------- login */
function showLogin() {
  $("#nav-new").hidden = true; $("#nav-logout").hidden = true; $("#nav-list").hidden = true; $("#nav-gl").hidden = true;
  const pw = h("input", { type: "password", id: "pw", autocomplete: "current-password", autofocus: true });
  const err = h("p", { class: "small-text", style: { color: "var(--bad)" } });
  const go = async (e) => {
    e.preventDefault(); err.textContent = "";
    try { await api("POST", "/api/login", { password: pw.value }); boot(); }
    catch (ex) { err.textContent = ex.message; }
  };
  mount(h("form", { class: "card login", onsubmit: go },
    h("h1", null, "Log in"), h("p", { class: "muted" }, "Meeting Assistant"),
    h("div", { class: "field" }, h("label", { for: "pw" }, "Password"), pw), err,
    h("button", { class: "btn primary", type: "submit" }, "Log in")));
}

/* ---------------------------------------------------------------- list */
let listOrg = LS.get("listOrg") || "";
let listOrgs = [];
const listUrl = () => "/api/meetings" + (listOrg ? `?org_id=${encodeURIComponent(listOrg)}` : "");
async function viewList() {
  mount(h("p", { class: "muted" }, "Loading..."));
  listOrgs = await fetchOrgs();
  if (listOrg && listOrg !== "none" && !listOrgs.some((o) => o.id === listOrg)) listOrg = "";
  let list = await api("GET", listUrl());
  const refresh = setInterval(async () => {
    if (!list.some((m) => m.status !== "done" && m.status !== "failed")) return;
    try { list = await api("GET", listUrl()); renderList(list); } catch {}
  }, 4000);
  cleanup = () => clearInterval(refresh);
  renderList(list);
}
function renderList(list) {
  const body = list.length
    ? list.map((m) => {
        const c = m.chunks;
        const prog = m.status === "finalizing" && c.total ? ` · ${c.done}/${c.total} chunks` : "";
        return h("a", { class: "list-item", href: `#/m/${m.id}` },
          h("div", { style: { flex: 1, minWidth: 0 } },
            h("div", { class: "t" }, m.title),
            h("div", { class: "muted small-text" }, fmtDate(m.created_at), m.duration_sec ? ` · ${fmtTime(m.duration_sec)}` : "", prog)),
          m.org_name ? h("span", { class: "badge org", title: "Organization" }, m.org_name) : null,
          statusBadge(m.status));
      })
    : h("div", { class: "empty" }, "No meetings yet. Start by ", h("a", { href: "#/new" }, "recording a new meeting"), ".");
  const filter = listOrgs.length
    ? orgSelect(listOrgs, listOrg, { all: true, none: true, onchange: (v) => { listOrg = v; LS.set("listOrg", v); viewList(); } })
    : null;
  const wrap = h("div", null, h("div", { class: "row", style: { marginBottom: "14px" } }, h("h1", null, "Meetings"), h("span", { class: "spacer" }),
    filter, h("a", { class: "btn primary", href: "#/new" }, "New meeting")), h("div", { class: "card flat" }, body));
  fill(view, wrap);
}

/* ---------------------------------------------------------------- new meeting */
let newMode = "tab";
async function viewNew() {
  const cfg = await api("GET", "/api/config");
  if (Rec.active) { location.hash = "#/rec"; return; }
  const orgs = await fetchOrgs();
  let orgId = LS.get("newOrg") || "";
  if (!orgs.some((o) => o.id === orgId)) orgId = "";
  const title = h("input", { type: "text", id: "title", placeholder: "e.g. Monday sprint planning", maxlength: 200 });
  const gloss = h("textarea", { id: "gloss", placeholder: "e.g. sprint, staging, deadline, Kubernetes, Acme Corp, Project Phoenix", maxlength: 4000 });
  const focus = h("textarea", { id: "focus", placeholder: "e.g. record every Q&A, plus bugs and workflows with their example cases", maxlength: 1500, rows: 4 });
  const mic = h("input", { type: "checkbox", id: "mic", checked: true });
  const file = h("input", { type: "file", id: "file", accept: "audio/*,video/*" });
  const go = h("button", { class: "btn primary" }, "");
  const err = h("div", { class: "notice bad", hidden: true });
  const prog = h("div", { class: "progress", hidden: true }, h("i"));
  const engineNote = cfg.engine === "none" && !cfg.whisper_fallback
    ? h("div", { class: "notice warn" }, "GEMINI_API_KEY is not set on the server. The recording is still saved, but the transcript is only created after a key is set and the meeting is retried.")
    : cfg.engine === "dry-run" ? h("div", { class: "notice warn" }, "DRY_RUN mode: the transcript and summary are sample data, not AI output.") : null;

  const fields = h("div");
  function paint() {
    go.textContent = newMode === "tab" ? "Pick the meeting tab and start recording" : "Upload and process";
    const tabHelp = h("div", { class: "notice" }, h("strong", null, "How to record a Meet/Zoom web tab"),
      h("ol", null,
        h("li", null, "Open the meeting in another tab (Meet or the web version of Zoom), then come back here."),
        h("li", null, "Click the button below, choose your meeting's ", h("b", null, "Chrome Tab"), ", and tick ", h("b", null, "Share tab audio"), "."),
        h("li", null, "Keep this tab open until the meeting ends, then click Stop."),
        h("li", null, "Wear headphones so the meeting audio is not picked up twice through your microphone.")),
      h("p", { class: "hint", style: { marginTop: "8px" } }, "Desktop Chrome/Edge only. The Zoom desktop app cannot be captured from the browser; use Zoom web or upload the recording. Speaker names are not available in this mode, labels are separated automatically from the voices."));
    fill(fields, 
      newMode === "tab" ? tabHelp : h("div", { class: "notice" }, `Upload an audio or video recording of the meeting (max ${cfg.max_upload_mb} MB). The server splits it into ${cfg.chunk_minutes}-minute chunks and processes them.`),
      h("div", { class: "field" }, h("label", { for: "title" }, "Title"), title),
      h("div", { class: "field" }, h("label", { for: "org" }, "Organization"),
        orgSelect(orgs, orgId, { none: true, id: "org", onchange: (v) => { orgId = v; LS.set("newOrg", v); } }),
        h("div", { class: "hint" }, orgs.length ? "The organization glossary is used automatically. " : "No organizations yet. ", h("a", { href: "#/glossary" }, "Manage organizations and glossaries →"))),
      h("div", { class: "field" }, h("label", { for: "gloss" }, "Terms specific to this meeting (optional)"), gloss,
        h("div", { class: "hint" }, "One-off terms: client names, project names or jargon. Permanent terms belong in the organization glossary.")),
      h("div", { class: "field" }, h("label", { for: "focus" }, "Summary focus (optional)"), focusField(focus)),
      newMode === "tab"
        ? h("div", { class: "field" }, h("label", null, h("input", { type: "checkbox", id: "mic", checked: mic.checked, onchange: (e) => (mic.checked = e.target.checked) }), " Also record my microphone"),
            h("div", { class: "hint" }, "Turn this off if you are only listening or your voice already comes through the tab."))
        : h("div", { class: "field" }, h("label", { for: "file" }, "Recording file"), file),
    );
  }
  paint();

  const seg = h("div", { class: "seg" },
    ...[["tab", "Record a browser tab"], ["upload", "Upload a recording"]].map(([k, label]) =>
      h("button", { type: "button", "aria-pressed": String(newMode === k), onclick: () => { newMode = k; seg.querySelectorAll("button").forEach((b, i) => b.setAttribute("aria-pressed", String(["tab", "upload"][i] === k))); paint(); } }, label)));

  go.onclick = async () => {
    err.hidden = true; go.disabled = true;
    try {
      if (newMode === "tab") {
        await Rec.start({ title: title.value, glossary: gloss.value, withMic: mic.checked, org_id: orgId || null, summary_focus: focus.value });
        location.hash = `#/m/${Rec.meetingId}`;
      } else {
        const f = file.files[0];
        if (!f) throw new Error("Choose a file first.");
        const m = await api("POST", "/api/meetings", { title: title.value || f.name.replace(/\.[^.]+$/, ""), source: "upload", glossary: gloss.value, org_id: orgId || null, summary_focus: focus.value });
        prog.hidden = false;
        await xhrUpload(`/api/meetings/${m.id}/upload?filename=${encodeURIComponent(f.name)}`, f, (p) => (prog.firstChild.style.width = p * 100 + "%"));
        location.hash = `#/m/${m.id}`;
      }
    } catch (e) {
      if (e instanceof AuthError) return;
      err.textContent = e.message; err.hidden = false; go.disabled = false;
    }
  };

  mount(h("h1", null, "New meeting"), h("p", { class: "muted" }, "Choose how to bring in the meeting audio."), engineNote, seg,
    h("div", { class: "card" }, fields, err, prog, h("div", { class: "row", style: { marginTop: "12px" } }, go)));
}

function xhrUpload(url, blob, onprogress) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("PUT", url);
    x.upload.onprogress = (e) => e.lengthComputable && onprogress(e.loaded / e.total);
    x.onload = () => {
      if (x.status === 401) { showLogin(); return reject(new AuthError()); }
      if (x.status >= 200 && x.status < 300) return resolve();
      let msg = x.statusText; try { msg = JSON.parse(x.responseText).detail || msg; } catch {}
      reject(new Error(msg));
    };
    x.onerror = () => reject(new Error("Connection lost while uploading."));
    x.send(blob);
  });
}

/* ---------------------------------------------------------------- tab recorder */
const Rec = {
  active: false, meetingId: null, ctx: null, tabStream: null, micStream: null, recorder: null, segIdx: 0,
  segStart: 0, t0: 0, chunkMs: 600000, queue: [], uploading: false, sent: [], tick: null, wake: null,
  levels: { tab: 0, mic: 0 }, lastTabSound: 0, stopping: false, listeners: new Set(),

  emit() { this.listeners.forEach((f) => f()); updateRecbar(); },

  async start({ title, glossary, withMic, org_id, summary_focus }) {
    if (!navigator.mediaDevices?.getDisplayMedia) throw new Error("This browser does not support tab recording. Use Chrome or Edge on a computer.");
    if (!window.MediaRecorder) throw new Error("This browser does not support MediaRecorder.");
    const cfg = await api("GET", "/api/config");
    this.chunkMs = cfg.chunk_minutes * 60000;

    let display;
    try {
      display = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: 1, width: 640, height: 360 },
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
        selfBrowserSurface: "exclude", systemAudio: "include", preferCurrentTab: false,
      });
    } catch (e) {
      throw new Error(e.name === "NotAllowedError" ? "Tab selection was cancelled." : `Could not open the tab picker: ${e.message}`);
    }
    const audioTrack = display.getAudioTracks()[0];
    if (!audioTrack) {
      display.getTracks().forEach((t) => t.stop());
      throw new Error("The tab was selected without audio. Try again and tick \"Share tab audio\" in the picker window.");
    }
    let mic = null, micWarn = "";
    if (withMic) {
      try { mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
      catch { micWarn = "The microphone could not be used, only the tab audio is recorded."; }
    }

    let m;
    try { m = await api("POST", "/api/meetings", { title, source: "tab", glossary, org_id, summary_focus }); }
    catch (e) { display.getTracks().forEach((t) => t.stop()); mic?.getTracks().forEach((t) => t.stop()); throw e; }

    Object.assign(this, { active: true, stopping: false, meetingId: m.id, tabStream: display, micStream: mic, segIdx: 0, queue: [], sent: [], lastTabSound: Date.now() });
    const ctx = (this.ctx = new AudioContext());
    const dest = ctx.createMediaStreamDestination();
    dest.channelCount = 1; dest.channelCountMode = "explicit";
    const mk = (stream, key) => {
      const src = ctx.createMediaStreamSource(new MediaStream(stream.getAudioTracks()));
      const an = ctx.createAnalyser(); an.fftSize = 512;
      src.connect(an); src.connect(dest);
      return { an, buf: new Uint8Array(an.fftSize), key };
    };
    this.meters = [mk(new MediaStream([audioTrack]), "tab"), mic ? mk(mic, "mic") : null].filter(Boolean);
    this.dest = dest;
    this.mime = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/webm", "audio/mp4"].find((t) => MediaRecorder.isTypeSupported(t)) || "";

    display.getVideoTracks().forEach((t) => t.addEventListener("ended", () => this.stop()));
    audioTrack.addEventListener("ended", () => this.stop());
    try { this.wake = await navigator.wakeLock?.request("screen"); } catch {}

    this.t0 = performance.now();
    this._segment();
    this.tick = setInterval(() => this._tick(), 250);
    window.addEventListener("beforeunload", Rec._guard);
    this.emit();
    if (micWarn) toast(micWarn, 6000);
  },

  _guard(e) { if (Rec.active) { e.preventDefault(); e.returnValue = ""; } },

  _segment() {
    const rec = new MediaRecorder(this.dest.stream, { ...(this.mime ? { mimeType: this.mime } : {}), audioBitsPerSecond: 48000 });
    const parts = [], idx = this.segIdx++, start = (performance.now() - this.t0) / 1000;
    this.segStart = performance.now();
    rec.ondataavailable = (e) => e.data.size && parts.push(e.data);
    rec.onstop = () => {
      const blob = new Blob(parts, { type: rec.mimeType });
      if (blob.size > 0) this._enqueue({ idx, start, blob, state: "queued", tries: 0 });
      else this._maybeFinish();
    };
    rec.start(5000);
    this.recorder = rec;
  },

  _tick() {
    // level meter + detection of a silent tab
    for (const m of this.meters) {
      m.an.getByteTimeDomainData(m.buf);
      let peak = 0; for (const v of m.buf) peak = Math.max(peak, Math.abs(v - 128));
      this.levels[m.key] = Math.min(1, (peak / 128) * 1.6);
    }
    if (this.levels.tab > 0.02) this.lastTabSound = Date.now();
    // chunk rotation: the new recording starts before the old one is stopped so there is no gap
    if (!this.stopping && performance.now() - this.segStart >= this.chunkMs) {
      const old = this.recorder; this._segment(); old.state !== "inactive" && old.stop();
    }
    this.listeners.forEach((f) => f());
    updateRecbar();
  },

  _enqueue(item) { this.queue.push(item); this.sent.push(item); this.emit(); this._pump(); },

  async _pump() {
    if (this.uploading) return;
    this.uploading = true;
    while (this.queue.length) {
      const it = this.queue[0];
      it.state = "sending";
      this.emit();
      try {
        await api("PUT", `/api/meetings/${this.meetingId}/chunks/${it.idx}`, it.blob, { headers: { "X-Start-Sec": it.start.toFixed(2), "Content-Type": "application/octet-stream" } });
        it.state = "ok"; this.queue.shift();
      } catch (e) {
        if (e instanceof AuthError) { it.state = "failed"; break; }
        if (e.status === 409 || e.status === 404) { it.state = "failed"; it.err = e.message; this.queue.shift(); continue; }
        it.tries++; it.state = "retrying"; it.err = e.message;
        if (it.tries > 12) { it.state = "failed"; this.queue.shift(); continue; }
        this.emit();
        await new Promise((r) => setTimeout(r, Math.min(60000, 3000 * it.tries)));
      }
      this.emit();
    }
    this.uploading = false;
    this._maybeFinish();
  },

  async _maybeFinish() {
    if (!this.stopping || this.queue.length || this.uploading || this.finishing) return;
    if (this.recorder && this.recorder.state !== "inactive") return;
    this.finishing = true;
    try { await api("POST", `/api/meetings/${this.meetingId}/finish`); } catch (e) { toast("Could not close the recording: " + e.message, 8000); }
    const id = this.meetingId;
    this._teardown();
    this.finishing = false;
    this.emit();
    if (location.hash === "#/rec") location.hash = `#/m/${id}`;
    else if (location.hash.startsWith("#/m/")) route();
    else toast("Recording finished and is being processed.");
  },

  stop() {
    if (!this.active || this.stopping) return;
    this.stopping = true;
    clearInterval(this.tick);
    this.tabStream?.getTracks().forEach((t) => t.stop());
    this.micStream?.getTracks().forEach((t) => t.stop());
    if (this.recorder && this.recorder.state !== "inactive") this.recorder.stop(); else this._maybeFinish();
    this.emit();
  },

  _teardown() {
    clearInterval(this.tick);
    window.removeEventListener("beforeunload", Rec._guard);
    this.ctx?.close().catch(() => {});
    try { this.wake?.release(); } catch {}
    this.active = false; this.stopping = false; this.recorder = null; this.ctx = null;
  },

  elapsed() { return this.active ? (performance.now() - this.t0) / 1000 : 0; },
};

function updateRecbar() {
  const bar = $("#recbar");
  if (!Rec.active) { bar.hidden = true; return; }
  bar.hidden = false;
  const pending = Rec.queue.length;
  fill(bar, 
    h("span", { class: "badge rec" }, Rec.stopping ? "Closing" : "Recording"),
    h("span", { class: "mono" }, fmtTime(Rec.elapsed())),
    pending ? h("span", { class: "small-text" }, `${pending} chunk(s) waiting to upload`) : null,
    h("span", { class: "spacer" }),
    h("a", { class: "btn small", href: `#/rec` }, "Open"),
    h("button", { class: "btn small danger", disabled: Rec.stopping, onclick: () => Rec.stop() }, "Stop"));
}

function viewRec() {
  if (!Rec.active) { location.hash = "#/new"; return; }
  const timer = h("div", { class: "timer" });
  const bars = { tab: h("i"), mic: h("i") };
  const warn = h("div", { class: "notice warn", hidden: true });
  const segs = h("div", { class: "chips" });
  const stopBtn = h("button", { class: "btn danger", onclick: () => Rec.stop() }, "Stop and process");
  const draw = () => {
    timer.textContent = fmtTime(Rec.elapsed());
    bars.tab.style.width = Rec.levels.tab * 100 + "%";
    bars.mic.style.width = Rec.levels.mic * 100 + "%";
    const quiet = Date.now() - Rec.lastTabSound > 60000;
    warn.hidden = !quiet || Rec.stopping;
    warn.textContent = "No sound from the meeting tab for more than 1 minute. If people are speaking, start again and make sure \"Share tab audio\" is ticked.";
    stopBtn.disabled = Rec.stopping;
    fill(segs, ...Rec.sent.map((s) => h("span", { class: "chip " + (s.state === "ok" ? "done" : s.state === "failed" ? "error" : "processing"), title: s.err || "" },
      `#${s.idx + 1} ${fmtTime(s.start)} · ${{ queued: "queued", sending: "uploading", ok: "uploaded", retrying: "retrying", failed: "failed" }[s.state]}`)));
  };
  mount(h("h1", null, "Recording"), h("p", { class: "muted" }, "Keep this tab open. You can open other pages in this app, the recording keeps running."),
    h("div", { class: "card" }, timer, warn,
      h("div", { class: "meters" },
        h("div", { class: "meter" }, h("div", { class: "small-text muted" }, "Meeting audio (tab)"), h("div", { class: "bar" }, bars.tab)),
        Rec.micStream ? h("div", { class: "meter" }, h("div", { class: "small-text muted" }, "Microphone"), h("div", { class: "bar" }, bars.mic)) : null),
      h("div", { class: "row" }, stopBtn, h("a", { class: "btn", href: `#/m/${Rec.meetingId}` }, "View the live transcript")),
      h("p", { class: "hint", style: { marginTop: "12px" } }, `Audio chunks are sent to the server every ${Math.round(Rec.chunkMs / 60000)} minutes and processed right away.`), segs));
  Rec.listeners.add(draw);
  cleanup = () => Rec.listeners.delete(draw);
  draw();
}

/* ---------------------------------------------------------------- detail */
function viewDetail(id) {
  let es, closed = false, meeting = null, utts = [], seq = 0, editing = false;
  const head = h("div"), prog = h("div"), sum = h("div"), tr = h("div", { class: "card flat" });
  const trScroll = h("div", { class: "scroll" });
  tr.append(trScroll);

  async function load() {
    const n = ++seq;
    try {
      const [m, u] = await Promise.all([api("GET", `/api/meetings/${id}`), api("GET", `/api/meetings/${id}/utterances`)]);
      if (closed || n !== seq) return;
      meeting = m; utts = u; render();
    } catch (e) {
      if (e instanceof AuthError) return;
      if (e.status === 404) { toast("Meeting not found."); location.hash = "#/"; return; }
      toast("Could not load: " + e.message);
    }
  }

  function connect() {
    es = new EventSource(`/api/meetings/${id}/events`);
    es.addEventListener("update", load);
    es.addEventListener("gone", () => (location.hash = "#/"));
    es.onerror = () => { /* EventSource reconnects by itself */ };
  }

  const copy = async (text, label) => { try { await navigator.clipboard.writeText(text); toast(label + " copied."); } catch { toast("Could not copy."); } };
  const summaryText = (m) => {
    const s = m.summary; if (!s) return "";
    const custom = (s.custom_sections || []).filter((x) => (x.items || []).length).flatMap((sec) => [`${sec.title}:`,
      ...sec.items.flatMap((it) => [`- ${it.title}${it.at ? " (" + it.at + ")" : ""}`, ...(it.detail ? [`  ${it.detail}`] : []), ...(it.example ? [`  Example: ${it.example}`] : [])]), ""]);
    return [`# ${m.title}`, "", s.executive_summary, "", ...custom, "Decisions:", ...s.key_decisions.map((d) => `- ${d}`), "", "Action items:",
      ...s.action_items.map((a) => `- ${a.task} (owner: ${a.assignee || "-"}, due: ${a.due_date || "-"})`)].join("\n");
  };

  function render() {
    const m = meeting, c = m.chunks;
    const live = Rec.active && Rec.meetingId === id;
    const working = ["splitting", "finalizing", "summarizing"].includes(m.status) || (m.status === "recording" && c.total > 0);
    const pct = c.total ? Math.round(((c.done + c.error) / c.total) * 100) : 0;

    fill(head, 
      h("div", { class: "row" },
        h("a", { href: "#/", class: "muted small-text" }, "← All meetings"), h("span", { class: "spacer" }),
        statusBadge(m.status)),
      h("div", { class: "row", style: { marginTop: "6px" } }, h("h1", null, m.title), m.org_name ? h("span", { class: "badge org", title: "Organization" }, m.org_name) : null),
      h("p", { class: "muted small-text" }, fmtDate(m.created_at), m.duration_sec ? ` · ${fmtTime(m.duration_sec)}` : ""),
      m.note ? h("div", { class: "notice warn" }, m.note) : null,
      m.org_id && m.glossary_stats && m.glossary_stats.terms ? h("div", { class: "notice" }, h("b", null, "Glossary " + m.org_name + ": "),
        `${m.glossary_stats.replaced} words replaced automatically from the glossary, ${m.glossary_stats.llm_changed} utterances corrected by the LLM. `,
        h("a", { href: "#/glossary" }, "View glossary")) : null,
      live ? h("div", { class: "notice" }, "Recording in progress. ", h("a", { href: "#/rec" }, "Open the recorder panel"), ". The transcript appears as each chunk finishes processing.") : null);

    fill(prog, ...(c.total || working ? [h("div", { class: "card" },
      h("h2", null, working ? "Processing" : "Audio chunks"),
      h("div", { class: "progress" }, h("i", { style: { width: pct + "%" } })),
      h("div", { class: "chips" }, ...(m.chunk_list || []).map((k) =>
        h("span", { class: "chip " + k.status, title: k.error || k.engine || "" }, `#${k.idx + 1} ${fmtTime(k.start_sec)} · ${{ queued: "queued", processing: "processing", done: k.engine === "silent" ? "silent" : "done", error: "failed" }[k.status]}${k.engine && k.engine !== "gemini" && k.engine !== "silent" && k.status === "done" ? " (" + k.engine + ")" : ""}`))),
      c.error ? h("div", { class: "row", style: { marginTop: "10px" } }, h("span", { class: "small-text", style: { color: "var(--bad)" } }, `${c.error} chunk(s) failed.`),
        h("button", { class: "btn small", onclick: retry }, "Retry")) : null)] : []));

    const actions = h("div", { class: "row", style: { marginTop: "4px" } },
      m.summary ? h("button", { class: "btn small", onclick: () => copy(summaryText(m), "Summary") }, "Copy summary") : null,
      utts.length ? h("a", { class: "btn small", href: `/api/meetings/${id}/export.md`, download: "" }, "Download .md") : null,
      utts.length ? h("a", { class: "btn small", href: `/api/meetings/${id}/export.txt`, download: "" }, "Download .txt") : null,
      utts.length ? h("a", { class: "btn small primary", href: `/api/meetings/${id}/export.pdf`, download: "" }, "Download PDF") : null,
      m.status === "failed" || (m.status === "done" && !m.summary && utts.length) ? h("button", { class: "btn small", onclick: retry }, "Regenerate summary") : null,
      ["done", "failed"].includes(m.status) && m.summary ? h("button", { class: "btn small", onclick: startEdit }, "Edit summary") : null,
      ["done", "failed"].includes(m.status) && utts.length ? h("button", { class: "btn small", onclick: () => focusDialog(m) }, "Summary focus") : null,
      h("span", { class: "spacer" }),
      h("button", { class: "btn small ghost", onclick: rename }, "Rename"),
      h("button", { class: "btn small danger", onclick: del }, "Delete"));

    const s = m.summary;
    const sumView = s ? h("div", { class: "card summary" },
      h("h2", null, "Summary"), m.summary_focus ? h("p", { class: "muted small-text", title: m.summary_focus }, h("b", null, "Focus: "), m.summary_focus.length > 140 ? m.summary_focus.slice(0, 140) + "…" : m.summary_focus) : null,
      s.edited_at ? h("p", { class: "muted small-text" }, "Edited manually · " + fmtDate(s.edited_at)) : null,
      s.topic ? h("p", null, h("b", null, "Topic: "), s.topic) : null, h("p", null, s.executive_summary),
      (s.key_points || []).length ? [h("h2", null, "Key points"), h("ul", null, s.key_points.map((d) => h("li", null, d)))] : null,
      ...(s.custom_sections || []).filter((x) => (x.items || []).length).map((sec) => [h("h2", null, sec.title),
        h("div", { class: "sitems" }, sec.items.map((it) => h("div", { class: "sitem" },
          h("div", null, h("b", null, it.title), it.at ? h("span", { class: "muted small-text" }, "  [" + it.at + "]") : null),
          it.detail ? h("p", null, it.detail) : null,
          it.example ? h("p", { class: "example" }, h("i", null, "Example: "), it.example) : null)))]),
      s.key_decisions.length ? [h("h2", null, "Decisions"), h("ul", null, s.key_decisions.map((d) => h("li", null, d)))] : null,
      s.action_items.length ? [h("h2", null, "Action items"), h("table", { class: "items" },
        h("thead", null, h("tr", null, h("th", null, "Task"), h("th", null, "Assignee"), h("th", null, "Due date"))),
        h("tbody", null, s.action_items.map((a) => h("tr", null, h("td", null, a.task), h("td", null, a.assignee || "–"), h("td", null, a.due_date || "–")))))] : null,
      actions) : h("div", { class: "card" }, h("h2", null, "Summary"),
      h("p", { class: "muted" }, m.status === "done" ? "No summary." : m.status === "failed" ? "The summary could not be created yet." : "The summary is created after the meeting ends and all chunks are processed."), actions);
    if (!editing) fill(sum, sumView);

    const atBottom = trScroll.scrollHeight - trScroll.scrollTop - trScroll.clientHeight < 80;
    const prevTop = trScroll.scrollTop;
    fill(trScroll, ...(utts.length ? utts.map((u) => h("div", { class: "utt" },
      h("div", { class: "time" }, fmtTime(u.t)),
      h("div", null,
        h("div", { class: "who", style: { color: `hsl(${hue(u.speaker)} 55% 45%)` } }, u.speaker,
          u.source === "caption" ? h("span", { class: "src", title: "Original caption text, not yet corrected by AI" }, "caption") : null,
          u.source === "whisper" ? h("span", { class: "src", title: "Local Whisper result (fallback)" }, "whisper") : null,
          u.caption_text ? h("span", { class: "src", title: "Original text before correction (AI or glossary): " + u.caption_text }, "corrected") : null),
        h("div", { class: "txt" }, u.text)))) : [h("div", { class: "empty" }, working || m.status === "recording" ? "Waiting for the first transcript..." : "No transcript yet.")]));
    trScroll.scrollTop = atBottom && (m.status === "recording" || working) ? trScroll.scrollHeight : prevTop;
  }

  function startEdit() {
    editing = true;
    fill(sum, summaryEditor(meeting.summary,
      async (payload) => { await api("PUT", `/api/meetings/${id}/summary`, payload); editing = false; toast("Summary saved."); await load(); },
      () => { editing = false; render(); }));
    sum.scrollIntoView({ block: "start" });
  }
  async function retry() { try { await api("POST", `/api/meetings/${id}/retry`); toast("Processing again."); } catch (e) { toast(e.message); } }
  async function rename() {
    const t = prompt("New title", meeting.title);
    if (t && t.trim()) { try { await api("PATCH", `/api/meetings/${id}`, { title: t.trim() }); } catch (e) { toast(e.message); } }
  }
  async function del() {
    if (Rec.active && Rec.meetingId === id) return toast("Stop the recording first.");
    if (!confirm(`Delete "${meeting.title}" with its audio and transcript? This cannot be undone.`)) return;
    try { await api("DELETE", `/api/meetings/${id}`); location.hash = "#/"; } catch (e) { toast(e.message); }
  }

  // select words in the transcript -> add them to this meeting's organization glossary
  let selBtn = null;
  const dropSel = () => { selBtn?.remove(); selBtn = null; };
  trScroll.addEventListener("mouseup", () => {
    setTimeout(() => {
      dropSel();
      const sel = window.getSelection();
      const txt = sel ? sel.toString().replace(/\s+/g, " ").trim() : "";
      if (!meeting?.org_id || !txt || txt.length > 80 || txt.split(" ").length > 4 || !trScroll.contains(sel.anchorNode)) return;
      const r = sel.getRangeAt(0).getBoundingClientRect();
      const add = (as) => { dropSel(); sel.removeAllRanges(); termDialog(meeting.org_id, null, as === "alias" ? { aliases: txt } : { term: txt }); };
      selBtn = h("div", { class: "selpop", style: { top: `${window.scrollY + r.bottom + 6}px`, left: `${Math.max(8, window.scrollX + r.left)}px` } },
        h("button", { class: "btn small", onmousedown: (e) => e.preventDefault(), onclick: () => add("term") }, `+ "${txt.length > 24 ? txt.slice(0, 22) + "…" : txt}" to glossary`),
        h("button", { class: "btn small", onmousedown: (e) => e.preventDefault(), onclick: () => add("alias") }, "This is a mishearing"));
      document.body.append(selBtn);
    }, 0);
  });
  document.addEventListener("mousedown", (e) => { if (selBtn && !selBtn.contains(e.target)) dropSel(); });

  mount(head, prog, sum, h("h2", { style: { margin: "18px 2px 8px" } }, "Transcript"), tr);
  load(); connect();
  const clock = setInterval(() => { if (Rec.active && Rec.meetingId === id) load(); }, 20000);
  cleanup = () => { closed = true; es?.close(); clearInterval(clock); dropSel(); };
}


/* ---------------------------------------------------------------- glossary */
const KIND_LABEL = { name: "Name", term: "Term", abbreviation: "Abbreviation", product: "Product" };

const FOCUS_PRESETS = [
  ["General", ""],
  ["Briefing / tutorial", "This is a briefing or tutorial. Record every question and answer (Q&A), including frequently asked questions. Record every bug, problem or workflow that is discussed in detail: what the problem is, the steps or conditions that trigger it, and the concrete example cases that were mentioned. Sections wanted: \"Q&A\", \"Bugs and problems\", \"Workflows and steps\"."],
  ["Decisions and risks", "Focus on decisions. For each decision record the reason, the options that were rejected, and who decided if it is mentioned. Also record risks and open items. Sections wanted: \"Decisions with reasons\", \"Risks and open questions\"."],
];

/** Summary-focus textarea + preset buttons that fill in its text (editable afterwards). */
function focusField(ta) {
  return h("div", null, ta,
    h("div", { class: "chips", style: { marginTop: "6px" } },
      ...FOCUS_PRESETS.map(([label, text]) => h("button", { type: "button", class: "chip btn-chip", onclick: () => { ta.value = text; ta.focus(); } }, label))),
    h("div", { class: "hint" }, "Leave empty for a general summary. Pick a preset and adjust it as needed. The summary only contains what was actually said, and this focus can be changed later from the meeting page."));
}

/** Manual summary editor. onSave(summary) returns a promise; onCancel() closes the editor. */
function summaryEditor(src, onSave, onCancel) {
  const d = {
    topic: src.topic || "", executive_summary: src.executive_summary || "",
    key_points: [...(src.key_points || [])], key_decisions: [...(src.key_decisions || [])],
    action_items: (src.action_items || []).map((a) => ({ task: a.task || "", assignee: a.assignee || "", due_date: a.due_date || "" })),
    custom_sections: (src.custom_sections || []).map((x) => ({ title: x.title || "", items: (x.items || []).map((i) => ({ title: i.title || "", detail: i.detail || "", example: i.example || "", at: i.at || "" })) })),
  };
  const root = h("div", { class: "card summary editor" });
  const err = h("div", { class: "notice bad", hidden: true });
  const lines = (v) => v.split("\n").map((x) => x.trim()).filter(Boolean);
  const bind = (obj, key, tag = "input", attrs = {}) => {
    const el = h(tag, { ...(tag === "input" ? { type: "text" } : {}), ...attrs });
    el.value = obj[key] ?? "";
    el.addEventListener("input", () => (obj[key] = el.value));
    return el;
  };
  const field = (label, el, hint) => h("div", { class: "field" }, h("label", null, label), el, hint ? h("div", { class: "hint" }, hint) : null);
  const del = (fn, title = "Delete") => h("button", { type: "button", class: "btn small danger", title, onclick: fn }, "Delete");

  function paint() {
    const kp = h("textarea", { rows: 4 }); kp.value = d.key_points.join("\n"); kp.addEventListener("input", () => (d.key_points = lines(kp.value)));
    const kd = h("textarea", { rows: 3 }); kd.value = d.key_decisions.join("\n"); kd.addEventListener("input", () => (d.key_decisions = lines(kd.value)));
    fill(root,
      h("h2", null, "Edit summary"),
      field("Topic", bind(d, "topic", "input", { maxlength: 300 })),
      field("Summary", bind(d, "executive_summary", "textarea", { rows: 4 })),
      field("Key points", kp, "One point per line."),
      field("Decisions", kd, "One decision per line."),
      h("h2", null, "Action items"),
      ...d.action_items.map((a, i) => h("div", { class: "edit-row" },
        bind(a, "task", "input", { placeholder: "Task" }), bind(a, "assignee", "input", { placeholder: "Assignee" }), bind(a, "due_date", "input", { placeholder: "Due date" }),
        del(() => { d.action_items.splice(i, 1); paint(); }))),
      h("button", { type: "button", class: "btn small", onclick: () => { d.action_items.push({ task: "", assignee: "", due_date: "" }); paint(); } }, "+ Add action item"),
      ...d.custom_sections.map((sec, si) => h("div", { class: "edit-section" },
        h("div", { class: "row" }, bind(sec, "title", "input", { placeholder: "Section title, e.g. Q&A", maxlength: 200, style: { fontWeight: "600" } }),
          del(() => { d.custom_sections.splice(si, 1); paint(); }, "Delete section")),
        ...sec.items.map((it, ii) => h("div", { class: "edit-item" },
          h("div", { class: "row" }, bind(it, "title", "input", { placeholder: "Item title (e.g. a question or a bug name)" }), bind(it, "at", "input", { placeholder: "Time", style: { maxWidth: "90px" }, maxlength: 20 }),
            del(() => { sec.items.splice(ii, 1); paint(); })),
          bind(it, "detail", "textarea", { rows: 3, placeholder: "Detail: answer, steps, conditions" }),
          bind(it, "example", "textarea", { rows: 2, placeholder: "Example case (optional)" }))),
        h("button", { type: "button", class: "btn small", onclick: () => { sec.items.push({ title: "", detail: "", example: "", at: "" }); paint(); } }, "+ Add item"))),
      h("div", { class: "row", style: { marginTop: "8px" } },
        h("button", { type: "button", class: "btn small", onclick: () => { d.custom_sections.push({ title: "", items: [{ title: "", detail: "", example: "", at: "" }] }); paint(); } }, "+ Add section")),
      err,
      h("div", { class: "row", style: { marginTop: "12px" } }, h("span", { class: "spacer" }), cancelBtn, saveBtn));
  }
  const saveBtn = h("button", { class: "btn primary" }, "Save");
  const cancelBtn = h("button", { class: "btn", onclick: onCancel }, "Cancel");
  saveBtn.onclick = async () => {
    err.hidden = true; saveBtn.disabled = true;
    try {
      await onSave({
        topic: d.topic, executive_summary: d.executive_summary, key_points: d.key_points, key_decisions: d.key_decisions,
        action_items: d.action_items.map((a) => ({ task: a.task, assignee: a.assignee || null, due_date: a.due_date || null })),
        custom_sections: d.custom_sections.map((x) => ({ title: x.title, items: x.items.map((i) => ({ title: i.title, detail: i.detail, example: i.example || null, at: i.at || null })) })),
      });
    } catch (e) { if (e instanceof AuthError) return; err.textContent = e.message; err.hidden = false; saveBtn.disabled = false; }
  };
  paint();
  return root;
}

function focusDialog(m) {
  const ta = h("textarea", { id: "focus-edit", maxlength: 1500, rows: 6 });
  ta.value = m.summary_focus || "";
  const err = h("div", { class: "notice bad", hidden: true });
  const go = h("button", { class: "btn primary" }, "Save and regenerate");
  const dlg = modal("Summary focus", h("div", null,
    h("div", { class: "field" }, h("label", { for: "focus-edit" }, "What should be recorded?"), focusField(ta)),
    h("div", { class: "notice" }, "The summary is regenerated from the existing transcript and uses one Gemini request. The old summary stays if generation fails."),
    m.summary && m.summary.edited_at ? h("div", { class: "notice warn" }, h("b", null, "Heads up: "), "you edited this summary manually and the new result will overwrite it. Copy it first if you need it.") : null, err),
    [h("button", { class: "btn", onclick: () => dlg.close() }, "Cancel"), go]);
  go.onclick = async () => {
    err.hidden = true; go.disabled = true;
    try { await api("POST", `/api/meetings/${m.id}/resummarize`, { summary_focus: ta.value }); dlg.close(); toast("Summary regenerated."); }
    catch (e) { if (e instanceof AuthError) return; err.textContent = e.message; err.hidden = false; go.disabled = false; }
  };
}

function termDialog(oid, existing, prefill = {}, onSaved) {
  const t = existing || {};
  const term = h("input", { type: "text", id: "g-term", maxlength: 80, value: t.term ?? prefill.term ?? "" });
  const aliases = h("input", { type: "text", id: "g-alias", value: (t.aliases || []).join(", ") || prefill.aliases || "", placeholder: "separate with commas" });
  const kind = h("select", { id: "g-kind" }, Object.entries(KIND_LABEL).map(([k, l]) => h("option", { value: k }, l)));
  kind.value = t.kind || "term";
  const note = h("input", { type: "text", id: "g-note", maxlength: 200, value: t.note || "", placeholder: "meaning or context (optional)" });
  const auto = h("input", { type: "checkbox", id: "g-auto", checked: !!t.auto });
  const err = h("div", { class: "notice bad", hidden: true });
  const body = h("div", null,
    h("div", { class: "field" }, h("label", { for: "g-term" }, "Term (correct spelling)"), term),
    h("div", { class: "field" }, h("label", { for: "g-alias" }, "Often misheard as"), aliases,
      h("div", { class: "hint" }, "Wrong sounds or spellings that show up often, e.g. “kay pee eye” for KPI.")),
    h("div", { class: "grid2" },
      h("div", { class: "field" }, h("label", { for: "g-kind" }, "Kind"), kind),
      h("div", { class: "field" }, h("label", { for: "g-note" }, "Note"), note)),
    h("div", { class: "field" }, h("label", { class: "inline" }, auto, " Replace automatically"),
      h("div", { class: "hint" }, "Aliases are replaced with the correct spelling without an LLM and shown struck through in the PDF. Turn this off for aliases that are also ordinary words.")),
    err);
  const save = h("button", { class: "btn primary" }, "Save");
  const m = modal(existing ? "Edit term" : "Add term", body, [h("button", { class: "btn", onclick: () => m.close() }, "Cancel"), save]);
  save.onclick = async () => {
    err.hidden = true; save.disabled = true;
    try {
      const payload = { term: term.value, aliases: aliases.value, kind: kind.value, note: note.value, auto: auto.checked };
      const r = existing ? await api("PUT", `/api/orgs/${oid}/terms/${existing.id}`, payload) : await api("POST", `/api/orgs/${oid}/terms`, payload);
      onSaved && onSaved();
      if (r.warnings && r.warnings.length) {
        m.set(h("div", null, h("div", { class: "notice ok" }, "Saved."), h("div", { class: "notice warn" }, h("b", null, "Please check:"), h("ul", null, r.warnings.map((w) => h("li", null, w))))),
          h("button", { class: "btn primary", onclick: () => m.close() }, "Close"));
      } else { m.close(); toast("Term saved."); }
    } catch (e) {
      if (e instanceof AuthError) return;
      err.textContent = e.message; err.hidden = false; save.disabled = false;
    }
  };
  [term, aliases, note].forEach((i) => i.addEventListener("keydown", (e) => { if (e.key === "Enter") save.click(); }));
}

function importDialog(oid, onDone) {
  const ta = h("textarea", { id: "g-imp", rows: 8, placeholder: "KPI | kay pee eye | abbreviation | Key Performance Indicator\nstaging | stage ing | term\nJane Doe | Jane Dough | name" });
  const file = h("input", { type: "file", accept: ".txt,.csv,text/plain,text/csv" });
  const info = h("div", { class: "notice", hidden: true });
  const go = h("button", { class: "btn primary", disabled: true }, "Import");
  let timer = null, last = null;
  const preview = async () => {
    if (!ta.value.trim()) { info.hidden = true; go.disabled = true; return; }
    try {
      const r = await api("POST", `/api/orgs/${oid}/terms/import`, { text: ta.value, dry_run: true });
      last = r;
      fill(info, h("b", null, "Preview: "), `${r.new} new · ${r.merged} already exist (aliases merged) · ${r.invalid.length} invalid lines`,
        r.invalid.length ? h("ul", null, r.invalid.slice(0, 5).map((x) => h("li", null, `line ${x.line}: ${x.reason}`))) : null);
      info.className = "notice" + (r.invalid.length ? " warn" : ""); info.hidden = false;
      go.disabled = r.new + r.merged === 0; go.textContent = `Import ${r.new + r.merged} terms`;
    } catch (e) { if (!(e instanceof AuthError)) { fill(info, e.message); info.className = "notice bad"; info.hidden = false; } }
  };
  ta.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(preview, 350); });
  file.addEventListener("change", async () => { const f = file.files[0]; if (f) { ta.value = await f.text(); preview(); } });
  const m = modal("Import terms", h("div", null,
    h("div", { class: "field" }, h("label", { for: "g-imp" }, "Paste a list"), ta,
      h("div", { class: "hint" }, "One term per line: term | alias1, alias2 | kind | note | auto (yes/no). Only the term is required. Lines starting with # are ignored.")),
    h("div", { class: "field" }, h("label", null, "or a .txt / .csv file"), file), info),
  [h("button", { class: "btn", onclick: () => m.close() }, "Cancel"), go]);
  go.onclick = async () => {
    go.disabled = true;
    try { const r = await api("POST", `/api/orgs/${oid}/terms/import`, { text: ta.value }); m.close(); toast(`${r.new} new terms, ${r.merged} merged.`); onDone(); }
    catch (e) { if (!(e instanceof AuthError)) toast(e.message); go.disabled = false; }
  };
}

async function viewGlossary() {
  mount(h("p", { class: "muted" }, "Loading..."));
  let orgs = await fetchOrgs();
  let oid = LS.get("glOrg") || "";
  let kind = "", q = "", data = null, timer = null;
  const body = h("div");

  async function reload(keepFocus) {
    orgs = await fetchOrgs();
    if (!orgs.some((o) => o.id === oid)) oid = orgs[0]?.id || "";
    LS.set("glOrg", oid);
    data = oid ? await api("GET", `/api/orgs/${oid}/terms?q=${encodeURIComponent(q)}&kind=${kind}`) : null;
    render(keepFocus);
  }

  async function newOrg() {
    const name = h("input", { type: "text", id: "o-name", maxlength: 80, placeholder: "e.g. Acme Corp" });
    const err = h("div", { class: "notice bad", hidden: true });
    const ok = h("button", { class: "btn primary" }, "Create");
    const m = modal("New organization", h("div", null, h("div", { class: "field" }, h("label", { for: "o-name" }, "Organization name"), name,
      h("div", { class: "hint" }, "An organization is only a label. Meetings and glossaries of different organizations are kept separate and are not related.")), err), [h("button", { class: "btn", onclick: () => m.close() }, "Cancel"), ok]);
    const go = async () => {
      err.hidden = true;
      try { const o = await api("POST", "/api/orgs", { name: name.value }); oid = o.id; m.close(); reload(); } catch (e) { if (!(e instanceof AuthError)) { err.textContent = e.message; err.hidden = false; } }
    };
    ok.onclick = go; name.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
  }
  async function renameOrg() {
    const cur = orgs.find((o) => o.id === oid); const n = prompt("New name", cur?.name || "");
    if (n && n.trim()) { try { await api("PATCH", `/api/orgs/${oid}`, { name: n.trim() }); reload(); } catch (e) { toast(e.message); } }
  }
  async function delOrg() {
    const cur = orgs.find((o) => o.id === oid);
    if (!confirm(`Delete the organization "${cur.name}" with its ${cur.terms} terms? Its ${cur.meetings} meetings stay, without an organization. This cannot be undone.`)) return;
    try { await api("DELETE", `/api/orgs/${oid}`); oid = ""; reload(); } catch (e) { toast(e.message); }
  }
  async function toggleAuto(t, on) {
    try { const r = await api("PUT", `/api/orgs/${oid}/terms/${t.id}`, { term: t.term, aliases: t.aliases, kind: t.kind, note: t.note, auto: on });
      if (on && r.warnings.length) toast(r.warnings[0], 8000);
      reload(true); } catch (e) { toast(e.message); reload(true); }
  }
  async function delTerm(t) {
    if (!confirm(`Delete the term "${t.term}"?`)) return;
    try { await api("DELETE", `/api/orgs/${oid}/terms/${t.id}`); reload(true); } catch (e) { toast(e.message); }
  }

  function render(keepFocus) {
    if (!orgs.length) {
      fill(body, h("div", { class: "card" }, h("h2", null, "No organizations yet"),
        h("p", { class: "muted" }, "Glossaries are stored per organization, so create an organization first. Then add terms one by one or import them from a list."),
        h("button", { class: "btn primary", onclick: newOrg }, "Create organization")));
      return;
    }
    const b = data.budget, pct = Math.min(100, Math.round((b.used / b.limit) * 100));
    const search = h("input", { type: "text", id: "g-q", placeholder: "Search terms, aliases or notes…", value: q, oninput: (e) => { q = e.target.value; clearTimeout(timer); timer = setTimeout(() => reload(true), 250); } });
    const chip = (k, label, n) => h("button", { class: "chipbtn" + (kind === k ? " on" : ""), onclick: () => { kind = k; reload(); } }, `${label} ${n}`);
    const rows = data.terms.map((t) => h("tr", null,
      h("td", null, h("b", null, t.term), t.note ? h("div", { class: "muted small-text" }, t.note) : null),
      h("td", null, t.aliases.length ? t.aliases.join(", ") : h("span", { class: "muted" }, "–")),
      h("td", null, KIND_LABEL[t.kind] || t.kind),
      h("td", null, h("input", { type: "checkbox", checked: t.auto, disabled: !t.aliases.length, title: t.aliases.length ? "Replace aliases automatically, no LLM" : "Add an alias first", onchange: (e) => toggleAuto(t, e.target.checked) })),
      h("td", { class: "muted" }, t.uses ? `${t.uses} meetings` : "–"),
      h("td", { class: "acts" }, h("button", { class: "btn small ghost", onclick: () => termDialog(oid, t, {}, () => reload(true)) }, "Edit"), h("button", { class: "btn small ghost danger", onclick: () => delTerm(t) }, "Delete"))));
    fill(body,
      h("div", { class: "row", style: { marginBottom: "10px" } },
        h("h1", null, "Glossary"), orgSelect(orgs, oid, { onchange: (v) => { oid = v; kind = ""; q = ""; reload(); } }),
        h("button", { class: "btn small ghost", onclick: newOrg }, "+ Organization"), h("button", { class: "btn small ghost", onclick: renameOrg }, "Rename"), h("button", { class: "btn small ghost danger", onclick: delOrg }, "Delete organization")),
      h("div", { class: "row", style: { marginBottom: "10px", justifyContent: "flex-end" } },
        h("button", { class: "btn", onclick: () => importDialog(oid, () => reload()) }, "Import"),
        h("a", { class: "btn", href: `/api/orgs/${oid}/terms/export.csv`, download: "" }, "Export CSV"),
        h("button", { class: "btn primary", onclick: () => termDialog(oid, null, {}, () => reload(true)) }, "+ Add term")),
      h("div", { class: "card" },
        h("div", { class: "progress" }, h("i", { style: { width: pct + "%", background: pct > 90 ? "var(--warn)" : "" } })),
        h("div", { class: "hint" }, `${data.counts.total} terms · Gemini prompt uses ${b.used.toLocaleString()} of ${b.limit.toLocaleString()} characters (${pct}%)${pct >= 100 ? ". Terms over the limit are not sent; those with aliases go first." : ""}`)),
      h("div", { class: "row", style: { marginBottom: "10px" } }, search,
        chip("", "All", data.counts.total), ...Object.entries(KIND_LABEL).map(([k, l]) => chip(k, l, data.counts[k]))),
      data.terms.length
        ? h("div", { class: "card flat tablewrap" }, h("table", { class: "items gl" },
            h("thead", null, h("tr", null, ["Term", "Often misheard as", "Kind", "Auto", "Used in", ""].map((x) => h("th", null, x)))), h("tbody", null, rows)))
        : h("div", { class: "card empty" }, q || kind ? "No matching terms." : ["The glossary is still empty. ", h("button", { class: "btn small", onclick: () => importDialog(oid, () => reload()) }, "Import a list"), " or add terms one by one."]),
      h("p", { class: "hint" }, "“Auto”: aliases are replaced with the correct spelling without an LLM and then shown struck through in the PDF. Only applies to meetings of this organization."));
    if (keepFocus && q) { const el = $("#g-q"); el?.focus(); el?.setSelectionRange(q.length, q.length); }
  }

  mount(body);
  await reload();
}

/* ---------------------------------------------------------------- router */
async function route() {
  const hash = location.hash || "#/";
  $("#nav-list").classList.toggle("on", hash === "#/" || hash.startsWith("#/m/"));
  $("#nav-gl").classList.toggle("on", hash === "#/glossary");
  try {
    if (hash === "#/new") await viewNew();
    else if (hash === "#/rec") viewRec();
    else if (hash === "#/glossary") await viewGlossary();
    else if (hash.startsWith("#/m/")) viewDetail(hash.slice(4));
    else await viewList();
  } catch (e) {
    if (!(e instanceof AuthError)) mount(h("div", { class: "notice bad" }, "Something went wrong: " + e.message));
  }
}

async function boot() {
  try { await api("GET", "/api/me"); } catch (e) { if (e instanceof AuthError) return; }
  $("#nav-new").hidden = false; $("#nav-logout").hidden = false; $("#nav-list").hidden = false; $("#nav-gl").hidden = false;
  route();
}
$("#nav-logout").onclick = async () => {
  if (Rec.active && !confirm("A recording is in progress. Logging out will stop it. Continue?")) return;
  Rec.stop();
  await api("POST", "/api/logout").catch(() => {});
  showLogin();
};
window.addEventListener("hashchange", route);
boot();
