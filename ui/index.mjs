// SI Workbench — v0.1 tab shell (WS1 1a). Plain DOM, zero dependencies.
// Kiro Crew page bundle: the host injects React/lucide-react on
// window.__kirocrew_modules before import and renders the default-exported
// component. The component mounts this vanilla app into its own container.
// Talks to the backend only through the gateway proxy
// (/apps/si-crewapp-workbench/api/*) — no CORS, no direct ports (PLAN §9).
// For local dev (dev.html), set window.SI_WORKBENCH_API before load.
const API = window.SI_WORKBENCH_API || "/apps/si-crewapp-workbench/api";
let savedProjMode = "grid";
try { savedProjMode = localStorage.getItem("siwb-proj-mode") === "table" ? "table" : "grid"; } catch {}
let savedForemanOpen = true; // the panel starts open until the user says otherwise
try { savedForemanOpen = localStorage.getItem("siwb-foreman-open") !== "0"; } catch {}
let savedForemanW = 380;
try {
  const w = Number(localStorage.getItem("siwb-foreman-width"));
  if (w >= 300 && w <= 640) savedForemanW = w;
} catch {}
let foremanW = savedForemanW;   // live panel width; re-applied to root on every render
// per-view scroll memory (ratio 0..1): survives tab switches, re-mounts, reloads
let scrollMemo = {};
try {
  const m = JSON.parse(localStorage.getItem("siwb-scroll"));
  if (m && typeof m === "object") scrollMemo = m;
} catch {}
let scrollMemoTimer = null;
const state = {
  tab: "projects", project: null, subtab: "overview",
  libtab: "items",              // library sub-tab: "items" | "loadouts"
  projForm: null,            // null | "new" | "import" — form sub-view
  projMode: savedProjMode,   // "grid" | "table" — persisted in localStorage
  projFilter: "all", projSort: "updated", projQuery: "",
  foremanOpen: savedForemanOpen, // docked side panel — persisted in localStorage
};
let projCache = null;        // last /projects fetch — client-side filter/sort
let projListEl = null;       // the projects-tab list container

let root = null;
let mainEl = null;           // scrolling body column — banners prepend here
let workspaceEl = null;      // the workspace row (body + foreman) — panel is docked here
let foremanPanel = null;     // the persistent foreman panel — built once, survives re-renders
let foremanRefresh = null;   // re-syncs the conversation when the panel re-opens

// --- tiny helpers ----------------------------------------------------------
const h = (tag, attrs = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null) continue;
    if (k.startsWith("on")) el[k] = v;
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) {
    if (kid == null) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
};

async function api(path, opts = {}) {
  const res = await fetch(API + path, {
    method: opts.method || "GET",
    headers: { "Content-Type": "application/json" },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.error || `HTTP ${res.status} ${path}`);
  return body;
}

function banner(msg, kind = "error") {
  const el = h("div", {
    class: `banner ${kind}`,
    role: kind === "error" ? "alert" : "status",
  },
    h("span", {}, msg),
    h("button", {
      class: "x", "aria-label": "dismiss", title: "dismiss",
      onclick: () => el.remove(),
    }, "×"));
  (mainEl || root).prepend(el);
  setTimeout(() => el.remove(), 6000);
}

function loading(what) {
  return h("p", { class: "muted" },
    h("span", { class: "spin", "aria-hidden": "true" }),
    what ? "loading " + what + "…" : "loading…");
}

function errBox(msg) {
  return h("div", { class: "errbox", role: "alert" }, "⚠ " + msg);
}

function emptyBox(msg) {
  return h("div", { class: "empty" }, msg);
}

function shortTs(ts) {
  if (!ts) return "—";
  return String(ts).slice(5, 16).replace("T", " ");
}

/**
 * Themed replacement for window.prompt: an inline input + confirm row.
 * `onOk(value)` runs on confirm; cancel restores nothing (caller re-renders).
 */
function inlineAsk(def, okLabel, onOk) {
  const inp = h("input", { type: "text", value: def || "",
                           "aria-label": okLabel });
  const box = h("span", { class: "inlineform" }, inp);
  const ok = async () => {
    const v = inp.value.trim();
    inp.disabled = true;
    try { await onOk(v); } finally { inp.disabled = false; }
  };
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") ok(); });
  box.append(
    h("button", { onclick: ok }, okLabel),
    h("button", { class: "ghost", "aria-label": "cancel",
                 onclick: () => box.replaceChildren() }, "×"));
  return box;
}

/** Two-step confirmation replacing window.confirm. */
function confirmRow(msg, yesLabel, onYes) {
  const box = h("span", { class: "inlineform" },
    h("span", { class: "muted" }, msg));
  box.append(
    h("button", { onclick: () => { box.replaceChildren(); onYes(); } }, yesLabel),
    h("button", { class: "ghost", "aria-label": "cancel",
                  onclick: () => box.replaceChildren() }, "cancel"));
  return box;
}

/**
 * Remove-project flow: the safe option keeps the local folder on disk;
 * the destructive one requires typing the project id first, so the fate
 * of the files is always stated before anything irreversible happens.
 * onRemove(deleteFiles) runs on confirm; the caller re-renders + banners.
 */
function removeFlow(pid, path, onRemove) {
  const wrap = h("div", {});
  const openBtn = h("button", {
    class: "ghost", "aria-expanded": "false",
    onclick: () => wrap.replaceChildren(panel),
  }, "Remove project…");
  const run = async (deleteFiles, btn) => {
    btn.disabled = true;
    try { await onRemove(deleteFiles); }
    catch (e) { banner(e.message); btn.disabled = false; }
  };
  const inp = h("input", {
    type: "text", placeholder: "type “" + pid + "”",
    "aria-label": "type the project id to confirm deleting the folder",
  });
  const delBtn = h("button", {
    class: "danger", disabled: "",
    title: "irreversibly deletes the local folder",
    onclick: (e) => run(true, e.target),
  }, "delete files & remove");
  const matches = () => inp.value.trim() === pid;
  inp.addEventListener("input", () => {
    if (matches()) delBtn.removeAttribute("disabled");
    else delBtn.setAttribute("disabled", "");
  });
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && matches()) run(true, delBtn);
  });
  const panel = h("div", {},
    h("p", { class: "muted", style: "margin:4px 0 8px" },
      path ? "local folder: " + path : "no local folder — nothing on disk"),
    h("div", { class: "btnrow" },
      h("button", {
        class: "ghost",
        onclick: (e) => run(false, e.target),
      }, "Remove — files stay on disk"),
      h("button", {
        class: "ghost",
        onclick: () => wrap.replaceChildren(openBtn),
      }, "cancel")),
    h("p", { class: "dangerhint" },
      "Or wipe the folder too (irreversible — type the id to confirm):"),
    h("div", { class: "inlineform" }, inp, delBtn));
  wrap.append(openBtn);
  return wrap;
}

function style() {
  if (document.getElementById("si-style")) return;
  const s = document.createElement("style");
  s.id = "si-style";
  // SI neon theme (matches the app family) — scoped siwb-* so it never
  // collides with the host's own CSS.
  s.textContent = `
    @keyframes siwb-fade-up {
      from { opacity: 0; transform: translateY(12px); }
      to   { opacity: 1; transform: translateY(0); }
    }
    .siwb {
      height: 100%;
      box-sizing: border-box;
      display: flex; flex-direction: column; gap: 0;
      background-color: #05060f;
      background-image:
        radial-gradient(1200px 620px at 18% -8%, rgba(34,211,238,.16), transparent 62%),
        radial-gradient(1000px 520px at 92% 2%, rgba(168,85,247,.16), transparent 62%),
        radial-gradient(900px 460px at 50% 118%, rgba(52,211,153,.10), transparent 60%),
        linear-gradient(rgba(34,211,238,.05) 1px, transparent 1px),
        linear-gradient(90deg, rgba(34,211,238,.05) 1px, transparent 1px);
      background-size: auto, auto, auto, 44px 44px, 44px 44px;
      color: #e2e8f0;
      font: 14px/1.5 system-ui, sans-serif;
      padding: 18px;
      overflow: hidden;
      animation: siwb-fade-up .55s cubic-bezier(.22,1,.36,1) both;
    }
    .siwb .topbar { display: flex; gap: 8px; align-items: center; margin-bottom: 18px; flex: 0 0 auto; }
    .siwb .logo {
      font-weight: 800; font-size: 18px; margin-right: 10px; color: #a5f3fc;
      text-shadow: 0 0 10px rgba(34,211,238,.7), 0 0 22px rgba(34,211,238,.35);
    }
    .siwb .tab {
      background: none; border: 1px solid transparent; color: #94a3b8;
      padding: 6px 14px; cursor: pointer; border-radius: 8px; font-size: 13px;
      transition: color .2s ease, background .2s ease, border-color .2s ease, box-shadow .2s ease;
    }
    .siwb .tab:hover { color: #e2e8f0; background: rgba(34,211,238,.08); border-color: rgba(34,211,238,.25); }
    .siwb .tab.on {
      color: #a5f3fc; background: rgba(34,211,238,.12);
      border-color: rgba(34,211,238,.5); box-shadow: 0 0 14px rgba(34,211,238,.25);
    }
    .siwb .workspace { flex: 1 1 auto; display: flex; gap: 18px; min-height: 0; }
    .siwb .maincol { flex: 1 1 auto; min-width: 0; overflow-y: auto; overscroll-behavior: contain; }
    .siwb .foreman-toggle { margin-left: auto; white-space: nowrap; }
    .siwb .subbar { display: flex; gap: 6px; align-items: center; margin-bottom: 14px; flex-wrap: wrap; }
    .siwb .pid {
      margin-left: auto; color: #67e8f9; font-size: 12px;
      font-family: 'JetBrains Mono','Cascadia Code',Consolas,monospace;
      text-shadow: 0 0 8px rgba(34,211,238,.5);
    }
    .siwb .card {
      background: rgba(5,7,18,.72);
      border: 1px solid rgba(34,211,238,.22);
      border-radius: 16px; padding: 16px; margin: 10px 0;
      backdrop-filter: blur(6px);
      transition: border-color .25s ease, box-shadow .25s ease;
    }
    .siwb .card:hover {
      border-color: rgba(34,211,238,.5);
      box-shadow: 0 0 24px rgba(34,211,238,.18), inset 0 0 16px rgba(34,211,238,.05);
    }
    .siwb .cards { display: flex; gap: 12px; flex-wrap: wrap; }
    .siwb .cards .card { flex: 1 1 320px; }
    .siwb .hrow {
      display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
      padding: 7px 0; border-bottom: 1px solid rgba(148,163,184,.14);
      font-size: 13px;
    }
    .siwb .hrow:last-child { border-bottom: none; }
    .siwb .card h3 {
      margin: 0 0 10px; font-size: 11px; font-weight: 700;
      letter-spacing: .14em; text-transform: uppercase; color: #67e8f9;
    }
    .siwb .card h4 {
      margin: 14px 0 6px; font-size: 11px; font-weight: 700;
      letter-spacing: .12em; text-transform: uppercase; color: #94a3b8;
    }
    .siwb label.f { display: block; margin: 8px 0; color: #94a3b8; font-size: 12px; }
    .siwb input[type=text], .siwb input[type=number] {
      width: 100%; box-sizing: border-box;
      background: rgba(5,7,18,.72); color: #e2e8f0;
      border: 1px solid rgba(34,211,238,.28);
      border-radius: 8px; padding: 8px 10px; margin-top: 4px;
      font: 13px 'JetBrains Mono','Cascadia Code',Consolas,monospace;
      transition: border-color .2s ease, box-shadow .2s ease;
    }
    .siwb input[type=text]:focus, .siwb input[type=number]:focus {
      border-color: rgba(34,211,238,.75);
      box-shadow: 0 0 0 3px rgba(34,211,238,.16), 0 0 18px rgba(34,211,238,.25);
      outline: none;
    }
    .siwb select {
      width: 100%; box-sizing: border-box;
      background: rgba(5,7,18,.72); color: #e2e8f0;
      border: 1px solid rgba(34,211,238,.28);
      border-radius: 8px; padding: 8px 10px; margin-top: 4px;
      font: 13px 'JetBrains Mono','Cascadia Code',Consolas,monospace;
      transition: border-color .2s ease, box-shadow .2s ease;
    }
    .siwb select:focus {
      border-color: rgba(34,211,238,.75);
      box-shadow: 0 0 0 3px rgba(34,211,238,.16), 0 0 18px rgba(34,211,238,.25);
      outline: none;
    }
    .siwb select option { background: #0a0e1a; color: #e2e8f0; }
    .siwb .modelrow { display: block; margin: 8px 0; color: #94a3b8; font-size: 12px; }
    .siwb .modelrow .ctl { display: flex; gap: 8px; align-items: center; margin-top: 4px; }
    .siwb .modelrow .ctl select { flex: 1 1 auto; width: auto; min-width: 0; margin-top: 0; }
    .siwb .modelrow .ctl button { flex: 0 0 auto; }
    .siwb input[type=checkbox] { accent-color: #22d3ee; width: 15px; height: 15px; }
    .siwb .check { display: flex; align-items: center; gap: 7px; color: #cbd5e1; margin: 10px 0; }
    .siwb .hint { display: block; color: #64748b; font-size: 11px; margin: 3px 0 0; }
    .siwb details { margin-top: 14px; }
    .siwb summary {
      cursor: pointer; color: #67e8f9; font-size: 11px; font-weight: 700;
      letter-spacing: .12em; text-transform: uppercase;
    }
    .siwb summary:hover { text-shadow: 0 0 8px rgba(34,211,238,.5); }
    .siwb button {
      background: linear-gradient(135deg, #4ade80, #22d3ee 70%, #818cf8);
      border: 1px solid rgba(34,211,238,.6);
      color: #04120f; font-weight: 700; font-size: 13px;
      border-radius: 8px; padding: 7px 14px; cursor: pointer;
      box-shadow: 0 0 16px rgba(34,211,238,.35);
      transition: box-shadow .2s ease, transform .15s ease, filter .2s ease;
    }
    .siwb button:hover { box-shadow: 0 0 18px rgba(52,211,153,.55); transform: translateY(-1px); filter: brightness(1.1); }
    .siwb button:active { transform: translateY(0); }
    .siwb table { width: 100%; border-collapse: collapse; }
    .siwb th, .siwb td { text-align: left; padding: 7px 9px; border-bottom: 1px solid rgba(34,211,238,.12); font-size: 13px; }
    .siwb th { color: #67e8f9; font-weight: 700; font-size: 10px; letter-spacing: .12em; text-transform: uppercase; }
    .siwb tr.click { cursor: pointer; }
    .siwb tr.click:hover td { background: rgba(34,211,238,.06); }
    .siwb .chip {
      display: inline-flex; align-items: center; gap: 5px;
      padding: 2px 10px; border-radius: 999px; margin: 2px;
      font-size: 11px; font-weight: 600;
    }
    .siwb .chip.green { color: #4ade80; background: rgba(74,222,128,.08); border: 1px solid rgba(74,222,128,.3); text-shadow: 0 0 8px rgba(74,222,128,.4); }
    .siwb .chip.amber { color: #fbbf24; background: rgba(251,191,36,.08); border: 1px solid rgba(251,191,36,.3); text-shadow: 0 0 8px rgba(251,191,36,.4); }
    .siwb .chip.red   { color: #f87171; background: rgba(248,113,113,.08); border: 1px solid rgba(248,113,113,.3); text-shadow: 0 0 8px rgba(248,113,113,.4); }
    .siwb .st-done { color: #4ade80; text-shadow: 0 0 8px rgba(74,222,128,.35); }
    .siwb .st-failed { color: #f87171; }
    .siwb .st-needs-run { color: #fbbf24; }
    .siwb .st-running { color: #67e8f9; text-shadow: 0 0 8px rgba(103,232,249,.35); }
    .siwb .st-waiting, .siwb .st-waiting-approval { color: #fbbf24; }
    .siwb .st-pending, .siwb .st-disabled { color: #64748b; }
    /* --- setup pipeline: vertical stepper with a status rail ------------ */
    .siwb .pipeline { display: flex; flex-direction: column; margin: 4px 0 10px; }
    .siwb .pstep {
      position: relative; display: flex; gap: 12px; align-items: flex-start;
      padding: 9px 2px 9px 18px; border-left: 2px solid rgba(148,163,184,.25);
    }
    .siwb .pstep:last-child { padding-bottom: 4px; }
    .siwb .pdot {
      position: absolute; left: -8px; top: 12px; width: 14px; height: 14px;
      border-radius: 50%; border: 2px solid #64748b; background: #0a0e1a;
      box-sizing: border-box;
    }
    .siwb .pstep.st-done { border-left-color: rgba(74,222,128,.45); }
    .siwb .pstep.st-done .pdot { border-color: #4ade80; background: rgba(74,222,128,.25); box-shadow: 0 0 10px rgba(74,222,128,.45); }
    .siwb .pstep.st-failed { border-left-color: rgba(248,113,113,.45); }
    .siwb .pstep.st-failed .pdot { border-color: #f87171; background: rgba(248,113,113,.25); box-shadow: 0 0 10px rgba(248,113,113,.45); }
    .siwb .pstep.st-needs-run { border-left-color: rgba(251,191,36,.4); }
    .siwb .pstep.st-needs-run .pdot { border-color: #fbbf24; background: rgba(251,191,36,.2); }
    .siwb .pstep.st-disabled, .siwb .pstep.st-pending { border-left-color: rgba(148,163,184,.2); }
    .siwb .prow { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
    .siwb .pnum {
      color: #475569; font-size: 11px; min-width: 14px;
      font-family: 'JetBrains Mono','Cascadia Code',Consolas,monospace;
    }
    .siwb .pname { color: #e2e8f0; font-weight: 600; font-size: 13px; }
    .siwb .pidmono {
      color: #64748b; font-size: 11px;
      font-family: 'JetBrains Mono','Cascadia Code',Consolas,monospace;
    }
    .siwb .pnote { color: #94a3b8; font-size: 12px; margin-top: 4px; }
    .siwb .pacts { margin: 0 0 0 auto; align-self: center; }
    /* --- danger zone card ------------------------------------------------ */
    .siwb .card.dangercard { border-color: rgba(248,113,113,.3); }
    .siwb .card.dangercard:hover {
      border-color: rgba(248,113,113,.6);
      box-shadow: 0 0 24px rgba(248,113,113,.14), inset 0 0 16px rgba(248,113,113,.04);
    }
    .siwb .card h3.danger-h { color: #f87171; text-shadow: 0 0 8px rgba(248,113,113,.35); }
    .siwb .muted { color: #64748b; }
    .siwb .spin {
      display: inline-block; width: 12px; height: 12px; margin-right: 8px;
      border: 2px solid rgba(34,211,238,.25); border-top-color: #22d3ee;
      border-radius: 50%; vertical-align: -2px;
      animation: siwb-spin .8s linear infinite;
    }
    @keyframes siwb-spin { to { transform: rotate(360deg); } }
    .siwb .empty {
      border: 1px dashed rgba(34,211,238,.25); border-radius: 10px;
      padding: 10px 14px; color: #64748b; font-size: 12px; margin: 6px 0;
    }
    .siwb .errbox {
      background: rgba(248,113,113,.08); border: 1px solid rgba(248,113,113,.4);
      color: #fca5a5; border-radius: 10px; padding: 10px 14px; font-size: 13px;
      margin: 6px 0;
    }
    .siwb .tblwrap { overflow-x: auto; }
    .siwb .btnrow { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin: 8px 0; }
    .siwb button.ghost {
      background: none; border: 1px solid rgba(34,211,238,.3); color: #94a3b8;
      box-shadow: none; font-weight: 600;
    }
    .siwb button.ghost:hover { color: #e2e8f0; border-color: rgba(34,211,238,.55); box-shadow: none; }
    .siwb button.copybtn { padding: 5px 8px; line-height: 0; }
    .siwb button.copybtn svg { vertical-align: -2px; }
    .siwb button.danger {
      background: none; border: 1px solid rgba(248,113,113,.55); color: #fca5a5;
      box-shadow: none; font-weight: 600;
    }
    .siwb button.danger:hover { color: #fecaca; border-color: rgba(248,113,113,.85); box-shadow: 0 0 14px rgba(248,113,113,.22); }
    .siwb button:disabled { opacity: .5; cursor: not-allowed; transform: none; filter: none; }
    .siwb .dangerhint { color: #fca5a5; font-size: 12px; margin: 8px 0 4px; }
    .siwb .inlineform { display: inline-flex; gap: 6px; align-items: center; flex-wrap: wrap; }
    .siwb .inlineform input[type=text] {
      width: 130px; margin: 0; padding: 5px 8px;
    }
    .siwb .chip.dim { color: #94a3b8; background: rgba(148,163,184,.08); border: 1px solid rgba(148,163,184,.3); }
    .siwb .banner .x {
      background: none; border: none; box-shadow: none; color: inherit;
      font-size: 14px; padding: 0 0 0 10px; margin: 0; cursor: pointer;
      font-weight: 400; transform: none; filter: none;
    }
    .siwb .banner { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
    .siwb button:focus-visible, .siwb .tab:focus-visible, .siwb summary:focus-visible {
      outline: 2px solid rgba(34,211,238,.8); outline-offset: 2px;
      box-shadow: 0 0 0 3px rgba(34,211,238,.2);
    }
    .siwb tr:focus-visible { outline: 2px solid rgba(34,211,238,.6); outline-offset: -2px; }
    .siwb th[scope=col] { color: #67e8f9; }
    @media (max-width: 760px) {
      .siwb { padding: 12px; }
      .siwb .workspace { gap: 10px; }
      .siwb .topbar { flex-wrap: wrap; }
      .siwb .cards .card { flex: 1 1 100%; }
      .siwb .subbar .pid { margin-left: 0; width: 100%; }
      .siwb .projactions { margin-left: 0; width: 100%; }
      .siwb input.projsearch { flex: 1 1 120px; width: auto; }
    }
    .siwb .banner { padding: 10px 14px; border-radius: 10px; margin-bottom: 10px; font-size: 13px; animation: siwb-fade-up .3s ease both; }
    .siwb .banner.error { background: rgba(248,113,113,.1); border: 1px solid rgba(248,113,113,.45); color: #fca5a5; box-shadow: 0 0 14px rgba(248,113,113,.18); }
    .siwb .banner.ok { background: rgba(74,222,128,.1); border: 1px solid rgba(74,222,128,.45); color: #86efac; box-shadow: 0 0 14px rgba(74,222,128,.18); }
    .siwb .banner.warn { background: rgba(251,191,36,.1); border: 1px solid rgba(251,191,36,.45); color: #fcd34d; box-shadow: 0 0 14px rgba(251,191,36,.18); }
    .siwb pre {
      background: rgba(5,7,18,.72); border: 1px solid rgba(34,211,238,.22);
      padding: 10px; border-radius: 8px; overflow: auto; max-height: 400px;
      font: 12px 'JetBrains Mono','Cascadia Code',Consolas,monospace;
    }
    .siwb textarea {
      width: 100%; box-sizing: border-box;
      background: rgba(5,7,18,.72); color: #e2e8f0;
      border: 1px solid rgba(34,211,238,.28); border-radius: 8px; padding: 8px;
      font: 12px 'JetBrains Mono','Cascadia Code',Consolas,monospace;
    }
    .siwb .chat-msgs {
      display: flex; flex-direction: column; gap: 8px;
      max-height: 46vh; min-height: 120px; overflow-y: auto;
      background: rgba(5,7,18,.5); border: 1px solid rgba(34,211,238,.15);
      border-radius: 12px; padding: 12px; margin: 8px 0;
    }
    .siwb .msg {
      max-width: 85%; padding: 8px 12px; border-radius: 12px;
      font-size: 13px; line-height: 1.45;
      white-space: pre-wrap; word-break: break-word;
    }
    .siwb .msg.user {
      align-self: flex-end; background: rgba(34,211,238,.13);
      border: 1px solid rgba(34,211,238,.4); color: #e0f2fe;
    }
    .siwb .msg.assistant {
      align-self: flex-start; background: rgba(15,23,42,.85);
      border: 1px solid rgba(148,163,184,.25);
    }
    .siwb .msgrow { display: flex; flex-direction: column; gap: 4px; max-width: 92%; }
    .siwb .toolrow { display: flex; gap: 8px; align-items: baseline; }
    .siwb .toolchip {
      flex: 0 0 auto; font-size: 11px; padding: 2px 8px; border-radius: 999px;
      border: 1px solid rgba(168,85,247,.5); color: #d8b4fe;
      background: rgba(168,85,247,.12);
      font-family: 'JetBrains Mono','Cascadia Code',Consolas,monospace;
      white-space: nowrap;
    }
    .siwb .toolarg {
      font-size: 11px; color: #64748b; overflow: hidden;
      text-overflow: ellipsis; white-space: nowrap; max-width: 42ch;
    }
    .siwb .chat-input { display: flex; gap: 8px; align-items: stretch; }
    .siwb .chat-input textarea { flex: 1 1 auto; resize: vertical; }
    .siwb .chat-side {
      display: flex; flex-direction: column; gap: 6px; justify-content: flex-end;
    }
    /* --- foreman side panel: persistent, docked full-height, drag-resizable */
    .siwb .foreman {
      flex: 0 0 auto; width: var(--foreman-w, 380px);
      min-width: 300px; max-width: 640px;
      align-self: stretch;
      display: flex; flex-direction: column;
      background: rgba(5,7,18,.85);
      border: 1px solid rgba(34,211,238,.28);
      border-radius: 16px;
      backdrop-filter: blur(6px);
      box-shadow: 0 0 24px rgba(34,211,238,.14), inset 0 0 16px rgba(34,211,238,.04);
      overflow: hidden;
    }
    .siwb .foreman .grip {
      position: absolute; left: 0; top: 0; bottom: 0; width: 7px;
      cursor: col-resize; z-index: 5; touch-action: none;
    }
    .siwb .foreman .grip::after {
      content: ""; position: absolute; left: 2px; top: 14px; bottom: 14px; width: 2px;
      border-radius: 2px; background: rgba(34,211,238,.22);
      transition: background .2s ease;
    }
    .siwb .foreman .grip:hover::after,
    .siwb .foreman .grip.drag::after { background: rgba(34,211,238,.75); }
    .siwb .foreman .grip:focus-visible { outline: 2px solid rgba(34,211,238,.8); outline-offset: -2px; }
    .siwb .foreman .fhead { display: flex; align-items: center; gap: 8px; padding: 12px 14px 4px; }
    .siwb .foreman .fhead h3 {
      margin: 0; flex: 1 1 auto; font-size: 11px; font-weight: 700;
      letter-spacing: .14em; text-transform: uppercase; color: #67e8f9;
    }
    .siwb .foreman .fclose {
      background: none; border: none; box-shadow: none; color: #94a3b8;
      font-size: 16px; line-height: 1; padding: 2px 6px; margin: 0; cursor: pointer;
    }
    .siwb .foreman .fclose:hover { color: #e2e8f0; }
    .siwb .foreman .fdesc, .siwb .foreman .fstat { padding: 0 14px; margin: 0 0 6px; font-size: 12px; }
    .siwb .foreman .chat-msgs {
      flex: 1 1 auto; max-height: none; min-height: 80px; margin: 4px 12px 8px;
    }
    .siwb .foreman .ferr:not(:empty),
    .siwb .foreman .fclear:not(:empty) { padding: 0 12px 8px; }
    .siwb .foreman .chat-input { padding: 0 12px 12px; }
    .siwb .foreman .chat-input textarea { resize: none; }
    /* narrow screens: keep side-by-side but shrink so main content survives */
    @media (max-width: 760px) {
      .siwb .foreman {
        width: min(var(--foreman-w, 380px), 55vw); min-width: 220px;
      }
    }
    .siwb .ghnote {
      border: 1px dashed rgba(34,211,238,.25); border-radius: 10px;
      padding: 10px 12px; margin: 10px 0 2px; font-size: 12px;
      color: #94a3b8; display: flex; flex-direction: column; gap: 5px;
      line-height: 1.5;
    }
    .siwb .ghnote code {
      background: rgba(5,7,18,.72); border: 1px solid rgba(34,211,238,.2);
      border-radius: 6px; padding: 1px 6px; color: #e0f2fe;
      font-family: 'JetBrains Mono','Cascadia Code',Consolas,monospace;
      font-size: 11px; word-break: break-all;
    }
    /* --- projects tab: toolbar, card grid, sections ------------------- */
    .siwb .projbar {
      display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
      margin: 2px 0 12px;
    }
    .siwb .projtitle {
      margin: 0; font-size: 17px; font-weight: 800; color: #a5f3fc;
      letter-spacing: .02em; text-shadow: 0 0 10px rgba(34,211,238,.55);
    }
    .siwb .projcount { color: #64748b; font-size: 12px; }
    .siwb .projactions {
      display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
      margin-left: auto;
    }
    .siwb input.projsearch { width: 170px; margin: 0; padding: 6px 10px; font-size: 12px; }
    .siwb .projfilters { display: inline-flex; gap: 4px; }
    .siwb .fchip {
      background: none; border: 1px solid rgba(34,211,238,.25);
      color: #94a3b8; box-shadow: none; font-weight: 600; font-size: 11px;
      padding: 4px 10px; border-radius: 999px;
    }
    .siwb .fchip:hover { color: #e2e8f0; border-color: rgba(34,211,238,.55); box-shadow: none; transform: none; filter: none; }
    .siwb .fchip.on {
      color: #a5f3fc; background: rgba(34,211,238,.12);
      border-color: rgba(34,211,238,.5); box-shadow: 0 0 10px rgba(34,211,238,.2);
    }
    .siwb select.projsort { width: auto; margin: 0; padding: 5px 8px; font-size: 12px; }
    .siwb .projgrid {
      display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
      gap: 12px; margin: 8px 0 14px;
    }
    .siwb .projcard {
      background: rgba(5,7,18,.72); border: 1px solid rgba(34,211,238,.22);
      border-radius: 14px; padding: 14px; cursor: pointer;
      backdrop-filter: blur(6px);
      transition: border-color .25s ease, box-shadow .25s ease, transform .15s ease;
    }
    .siwb .projcard:hover {
      border-color: rgba(34,211,238,.55);
      box-shadow: 0 0 22px rgba(34,211,238,.18), inset 0 0 14px rgba(34,211,238,.05);
      transform: translateY(-2px);
    }
    .siwb .projcard:focus-visible { outline: 2px solid rgba(34,211,238,.8); outline-offset: 2px; }
    .siwb .projcard.pinned { border-color: rgba(251,191,36,.4); }
    .siwb .projcard.pinned:hover { border-color: rgba(251,191,36,.7); box-shadow: 0 0 22px rgba(251,191,36,.15), inset 0 0 14px rgba(251,191,36,.05); }
    .siwb .projcardtop { display: flex; align-items: center; gap: 8px; }
    .siwb .projname { font-weight: 700; font-size: 15px; color: #e0f2fe; }
    .siwb .projrepo {
      font-size: 12px; margin-top: 3px; overflow: hidden;
      text-overflow: ellipsis; white-space: nowrap;
      font-family: 'JetBrains Mono','Cascadia Code',Consolas,monospace;
    }
    .siwb .projupd { font-size: 11px; margin-top: 8px; }
    .siwb button.pinbtn {
      background: none; border: none; box-shadow: none; color: #475569;
      font-size: 15px; padding: 0 2px; line-height: 1.2; cursor: pointer;
      flex: 0 0 auto;
    }
    .siwb button.pinbtn:hover { color: #fbbf24; transform: none; filter: none; box-shadow: none; }
    .siwb button.pinbtn.on { color: #fbbf24; text-shadow: 0 0 8px rgba(251,191,36,.55); }
    .siwb .pstrip { margin-top: 10px; }
    .siwb .pbarrow { display: flex; align-items: center; gap: 8px; }
    .siwb .pcount {
      font-size: 11px; font-weight: 700; color: #67e8f9; white-space: nowrap;
      font-family: 'JetBrains Mono','Cascadia Code',Consolas,monospace;
    }
    .siwb .pbar {
      flex: 1 1 auto; display: block; height: 6px; border-radius: 999px;
      background: rgba(148,163,184,.15); overflow: hidden;
    }
    .siwb .pfill {
      display: block; height: 100%; border-radius: 999px;
      background: linear-gradient(90deg, #22d3ee, #4ade80);
      transition: width .3s ease;
    }
    .siwb .pdots { display: flex; gap: 5px; margin-top: 7px; }
    .siwb .pdot { width: 8px; height: 8px; border-radius: 50%; background: rgba(148,163,184,.25); }
    .siwb .pdot.done { background: #4ade80; box-shadow: 0 0 6px rgba(74,222,128,.6); }
    .siwb .pdot.failed { background: #f87171; box-shadow: 0 0 6px rgba(248,113,113,.6); }
    .siwb .pdot.skipped { background: transparent; border: 1px dashed rgba(148,163,184,.55); box-shadow: none; }
    .siwb .psect {
      display: flex; align-items: center; gap: 8px; margin: 14px 0 0;
      font-size: 11px; font-weight: 700; letter-spacing: .14em;
      text-transform: uppercase; color: #67e8f9;
    }
    .siwb .psect.warn { color: #fbbf24; }
    .siwb .tblsetup { display: inline-flex; align-items: center; gap: 7px; }
    .siwb .tblsetup .pbar { flex: 0 0 46px; width: 46px; }
    .siwb td.pincol { width: 1%; padding-right: 0; }
    .siwb .hero { padding: 26px; }
    .siwb .hero h3 { font-size: 13px; }
    .siwb .hero p { max-width: 62ch; font-size: 13px; }
    .siwb .formcard { max-width: 780px; }
    @media (prefers-reduced-motion: reduce) {
      .siwb, .siwb .banner, .siwb .spin { animation: none !important; }
      .siwb .card, .siwb .projcard, .siwb .tab, .siwb button, .siwb input[type=text], .siwb .pfill, .siwb .foreman .grip::after { transition: none !important; }
    }
  `;
  document.head.append(s);
}

// --- views ------------------------------------------------------------------
function render() {
  // App shell: a pinned topbar over a workspace row. The workspace holds the
  // scrolling body (maincol) and the persistent foreman panel, which stretches
  // to the full workspace height — flush with the window bottom, never scrolls.
  workspaceEl = h("div", { class: "workspace" });
  mainEl = h("div", { class: "maincol" },
    state.project ? projectView() : tabView());
  mainEl.addEventListener("scroll", onBodyScroll, { passive: true });
  workspaceEl.append(mainEl);
  root.replaceChildren(topbar(), workspaceEl);
  applyForemanW(); // re-assert the width on whatever root node we now have
  // the foreman panel is persistent: re-attach it (never rebuilt here) so the
  // conversation, scroll position and draft input survive view switches
  if (state.foremanOpen) workspaceEl.append(foremanPanelEl());
  restoreScroll();
  // async views (the project list etc.) land a frame later: give the memo a
  // second chance once content settles, unless the user moved in the meantime
  setTimeout(restoreScrollSoft, 600);
}

/** Width: foremanW -> root inline var -> localStorage. */
function applyForemanW() {
  if (root) root.style.setProperty("--foreman-w", foremanW + "px");
}
function saveForemanW() {
  try { localStorage.setItem("siwb-foreman-width", String(foremanW)); } catch {}
}

/** Scroll memory: where in each view the body was, as a ratio of max scroll. */
function viewKey() {
  return state.project ? "p:" + state.project : "t:" + state.tab;
}
function onBodyScroll() {
  const main = mainEl;
  if (!main) return;
  const max = main.scrollHeight - main.clientHeight;
  scrollMemo[viewKey()] = max > 0 ? Math.min(1, main.scrollTop / max) : 0;
  clearTimeout(scrollMemoTimer);
  scrollMemoTimer = setTimeout(saveScrollMemo, 250);
}
function saveScrollMemo() {
  try { localStorage.setItem("siwb-scroll", JSON.stringify(scrollMemo)); } catch {}
}
function restoreScroll() {
  const main = mainEl;
  if (!main) return;
  const r = scrollMemo[viewKey()];
  if (r == null) return;
  const max = main.scrollHeight - main.clientHeight;
  if (max > 0) main.scrollTop = r * max;
}
/** Same, but only if nothing (user or clamp) moved the body in the meantime. */
function restoreScrollSoft() {
  const main = mainEl;
  if (!main) return;
  const r = scrollMemo[viewKey()];
  if (r == null) return;
  const max = main.scrollHeight - main.clientHeight;
  if (max <= 0) return;
  const cur = main.scrollTop / max;
  if (cur < 0.02 || Math.abs(cur - r) < 0.02) main.scrollTop = r * max;
}
window.addEventListener("pagehide", saveScrollMemo);

function foremanPanelEl() {
  if (!foremanPanel) foremanPanel = buildForemanPanel();
  return foremanPanel;
}

function toggleForeman() {
  state.foremanOpen = !state.foremanOpen;
  try { localStorage.setItem("siwb-foreman-open", state.foremanOpen ? "1" : "0"); } catch {}
  if (state.foremanOpen) {
    (workspaceEl || root).append(foremanPanelEl());
    if (foremanRefresh) foremanRefresh(); // re-sync the conversation on re-open
  } else if (foremanPanel) {
    foremanPanel.remove();
  }
  const btn = root.querySelector(".foreman-toggle");
  if (btn) {
    btn.classList.toggle("on", state.foremanOpen);
    btn.setAttribute("aria-pressed", String(state.foremanOpen));
  }
}

function topbar() {
  const tabs = ["projects", "library", "settings"];
  return h("header", { class: "topbar" },
    h("span", { class: "logo" }, "SI Workbench"),
    h("nav", { "aria-label": "sections" }, tabs.map((t) =>
      h("button", {
        class: "tab" + (!state.project && state.tab === t ? " on" : ""),
        type: "button",
        "aria-pressed": String(!state.project && state.tab === t),
        onclick: () => { state.tab = t; state.project = null; state.projForm = null; render(); },
      }, t))),
    h("button", {
      class: "tab foreman-toggle" + (state.foremanOpen ? " on" : ""),
      type: "button",
      "aria-pressed": String(state.foremanOpen),
      title: "toggle the foreman side panel",
      onclick: toggleForeman,
    }, "Chat with Foreman"));
}

function tabView() {
  if (state.tab === "projects") return projectsTab();
  if (state.tab === "library") return libraryTab();
  return settingsTab();
}

function field(name, label, required = false) {
  return h("label", { class: "f" }, label + " ",
    h("input", { type: "text", name, required: required || null }));
}

function projectsTab() {
  if (state.projForm) return projectFormView();

  const count = h("span", { class: "projcount" }, "");
  const list = h("div", {}, loading("projects"));
  projListEl = list;
  projCache = null;
  api("/projects")
    .then((ps) => {
      projCache = ps;
      count.textContent = ps.length
        ? ps.length + (ps.length === 1 ? " project" : " projects") : "";
      list.replaceChildren(projectList(ps));
      restoreScroll(); // the list only just landed: re-apply the memo
    })
    .catch((e) => list.replaceChildren(
      errBox("no backend reachable (" + e.message + ") — start the backend " +
        "(`python backend/main.py --dev`), or in the host check the gateway.")));

  const search = h("input", {
    type: "text", class: "projsearch", placeholder: "search…",
    value: state.projQuery, "aria-label": "search projects",
    oninput: (e) => { state.projQuery = e.target.value; refreshProjList(); },
  });
  const filters = h("span", {
    class: "projfilters", role: "group", "aria-label": "filter projects",
  }, [["all", "all"], ["setup", "needs setup"], ["done", "complete"],
      ["radar-off", "radar off"]].map(([val, label]) =>
    h("button", {
      class: "fchip" + (state.projFilter === val ? " on" : ""),
      type: "button", "aria-pressed": String(state.projFilter === val),
      onclick: () => { state.projFilter = val; refreshProjList(); },
    }, label)));
  const sort = h("select", {
    class: "projsort", "aria-label": "sort projects",
    onchange: (e) => { state.projSort = e.target.value; refreshProjList(); },
  },
    h("option", { value: "updated" }, "recently updated"),
    h("option", { value: "name" }, "name a→z"),
    h("option", { value: "progress" }, "setup progress"));
  sort.value = state.projSort;
  const mode = h("button", {
    class: "ghost", type: "button",
    title: state.projMode === "grid" ? "show the dense table"
         : "show the card grid",
    onclick: () => {
      state.projMode = state.projMode === "grid" ? "table" : "grid";
      try { localStorage.setItem("siwb-proj-mode", state.projMode); } catch {}
      render();
    },
  }, state.projMode === "grid" ? "☰ table" : "▦ grid");

  return h("div", {},
    h("div", { class: "projbar" },
      h("h2", { class: "projtitle" }, "Projects"), count,
      h("div", { class: "projactions" }, search, filters, sort, mode,
        h("button", { type: "button",
          onclick: () => { state.projForm = "new"; render(); } },
          "+ New project"),
        h("button", { class: "ghost", type: "button",
          onclick: () => { state.projForm = "import"; render(); } },
          "Import existing"))),
    list);
}

/** Re-render just the list — search/filter/sort are client-side. */
function refreshProjList() {
  if (projCache && projListEl) projListEl.replaceChildren(projectList(projCache));
}

function doneSteps(p) {
  return p.steps.filter((s) => s.status === "done").length;
}

// "Setup complete" = every ENABLED step is done. A disabled step is an
// explicit skip (e.g. an unprovisioned project disabling its provisioning
// step) and must not hold the project hostage forever. A project with no
// enabled steps is never "complete" — nothing is actually set up.
function setupComplete(p) {
  const enabled = p.steps.filter((s) => s.enabled !== false);
  return enabled.length > 0 && enabled.every((s) => s.status === "done");
}

function projectList(ps) {
  if (!ps.length) return projectsEmpty();
  const q = state.projQuery.trim().toLowerCase();
  const items = ps.filter((p) => {
    if (q) {
      const hay = [p.name, p.id, p.path,
        [p.repo.owner, p.repo.repo].filter(Boolean).join("/")].join(" ").toLowerCase();
      if (!hay.includes(q)) return false;
    }
    const complete = setupComplete(p);
    if (state.projFilter === "setup" && complete) return false;
    if (state.projFilter === "done" && !complete) return false;
    if (state.projFilter === "radar-off" && p.radar.registered) return false;
    return true;
  }).sort(sortProjects);
  return state.projMode === "table" ? projectTable(items) : projectGrid(items);
}

/** Pinned first, then the chosen sort key. */
function sortProjects(a, b) {
  const pin = (p) => (p.pinned ? 0 : 1);
  let cmp;
  if (state.projSort === "name") cmp = (x, y) => x.name.localeCompare(y.name);
  else if (state.projSort === "progress")
    cmp = (x, y) => doneSteps(x) - doneSteps(y) || x.name.localeCompare(y.name);
  else cmp = (x, y) =>
    String(y.updated || y.created || "")
      .localeCompare(String(x.updated || x.created || "")) ||
    x.name.localeCompare(y.name);
  return pin(a) - pin(b) || cmp(a, b);
}

/**
 * Card grid, auto-sectioned when no filter is active: pinned, then
 * projects whose setup is incomplete, then the rest.
 */
function projectGrid(items) {
  const grid = (arr) => h("div", { class: "projgrid" }, arr.map(projectCard));
  if (state.projFilter !== "all") return grid(items);
  const out = h("div", {});
  const pinned = items.filter((p) => p.pinned);
  const attention = items.filter((p) => !p.pinned && !setupComplete(p));
  const rest = items.filter((p) => !p.pinned && setupComplete(p));
  if (pinned.length)
    out.append(h("div", { class: "psect" }, "📌 pinned"), grid(pinned));
  if (attention.length)
    out.append(h("div", { class: "psect warn" }, "⚠ needs attention"), grid(attention));
  if (rest.length) {
    if (pinned.length || attention.length)
      out.append(h("div", { class: "psect" }, "✓ setup complete"));
    out.append(grid(rest));
  }
  return out;
}

function projectCard(p) {
  const enabled = p.steps.filter((s) => s.enabled !== false);
  const done = enabled.filter((s) => s.status === "done").length;
  const total = enabled.length;
  const skipped = p.steps.length - total;
  const repo = [p.repo.owner, p.repo.repo].filter(Boolean).join("/") || "no repo";
  return h("div", {
    class: "projcard" + (p.pinned ? " pinned" : ""),
    tabindex: "0", role: "button", "aria-label": "open project " + p.name,
    onclick: () => openProject(p.id),
    onkeydown: (e) => {
      if (e.target !== e.currentTarget) return;
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openProject(p.id); }
    },
  },
    h("div", { class: "projcardtop" }, pinButton(p),
      h("span", { class: "projname" }, p.name)),
    h("div", { class: "projrepo muted" }, repo),
    h("div", { class: "btnrow", style: "margin:6px 0 0" },
      h("span", { class: "chip dim" }, p.type),
      h("span", { class: "chip " + (p.radar.registered ? "green" : "dim") },
        p.radar.registered ? "radar on" : "radar off")),
    h("div", { class: "pstrip" },
      h("div", { class: "pbarrow" },
        h("span", { class: "pcount" },
          done + "/" + total + (skipped ? " · " + skipped + " skipped" : "")),
        progressBar(done, total)),
      h("div", { class: "pdots" }, p.steps.map((s) =>
        h("span", {
          class: "pdot " + (s.enabled === false ? "skipped"
                   : s.status === "done" ? "done"
                   : s.status === "failed" ? "failed" : "todo"),
          title: s.name + " — " + (s.enabled === false ? "skipped" : s.status),
        })))),
    h("div", { class: "projupd muted" }, "updated " + shortTs(p.updated || p.created)));
}

function pinButton(p) {
  const btn = h("button", {
    class: "pinbtn" + (p.pinned ? " on" : ""), type: "button",
    "aria-pressed": String(!!p.pinned),
    title: p.pinned ? "unpin — drop to normal position" : "pin to top",
    "aria-label": (p.pinned ? "unpin " : "pin ") + p.name,
    onclick: async (e) => {
      e.stopPropagation();
      btn.disabled = true;
      try {
        await api("/projects/" + p.id + "/update",
          { method: "POST", body: { pinned: !p.pinned } });
        render();
      } catch (err) { banner(err.message); btn.disabled = false; }
    },
  }, p.pinned ? "★" : "☆");
  return btn;
}

function progressBar(done, total) {
  const pct = total ? Math.round((done / total) * 100) : 0;
  return h("span", {
    class: "pbar", role: "progressbar",
    "aria-valuenow": String(done), "aria-valuemin": "0",
    "aria-valuemax": String(total),
    "aria-label": done + " of " + total + " setup steps done",
  }, h("span", { class: "pfill", style: "width:" + pct + "%" }));
}

/** Dense table mode: star column + mini progress bar per row. */
function projectTable(ps) {
  const row = (p) => {
    const enabled = p.steps.filter((s) => s.enabled !== false);
    const done = enabled.filter((s) => s.status === "done").length;
    const total = enabled.length;
    return h("tr", {
      class: "click",
      tabindex: "0",
      onclick: () => openProject(p.id),
      onkeydown: (e) => {
        if (e.target !== e.currentTarget) return;
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openProject(p.id); }
      },
    },
      h("td", { class: "pincol" }, pinButton(p)),
      h("td", {}, p.name),
      h("td", { class: "muted" }, p.type),
      h("td", {}, [p.repo.owner, p.repo.repo].filter(Boolean).join("/") || "—"),
      h("td", {}, h("span", { class: "chip " + (p.radar.registered ? "green" : "dim") },
        p.radar.registered ? "radar on" : "radar off")),
      h("td", {}, h("span", { class: "tblsetup" },
        h("span", { class: "chip " + (setupComplete(p) ? "green"
                   : done ? "amber" : "dim") },
          done + "/" + total),
        progressBar(done, total))),
      h("td", { class: "muted" }, shortTs(p.updated || p.created)));
  };
  return h("div", { class: "card tblwrap" },
    h("table", {},
      h("tr", {},
        h("th", { scope: "col" }, ""), h("th", { scope: "col" }, "name"),
        h("th", { scope: "col" }, "type"), h("th", { scope: "col" }, "repo"),
        h("th", { scope: "col" }, "radar"), h("th", { scope: "col" }, "setup"),
        h("th", { scope: "col" }, "updated")),
      ps.map(row)));
}

function projectsEmpty() {
  return h("div", { class: "card hero" },
    h("h3", {}, "No projects yet"),
    h("p", { class: "muted" },
      "Register a project to put it under workbench management, or import " +
      "an existing local folder — git, radar and harness state are " +
      "detected automatically."),
    h("div", { class: "btnrow" },
      h("button", { type: "button",
        onclick: () => { state.projForm = "new"; render(); } },
        "+ New project"),
      h("button", { class: "ghost", type: "button",
        onclick: () => { state.projForm = "import"; render(); } },
        "Import existing")));
}

/** 1c: the create/import forms live in their own sub-view behind the
 *  toolbar buttons, with a back row — the list never gets squeezed. */
function projectFormView() {
  const isNew = state.projForm === "new";
  return h("div", {},
    h("div", { class: "subbar" },
      h("button", {
        class: "tab", type: "button",
        onclick: () => { state.projForm = null; render(); },
      }, "← projects"),
      h("span", { class: "pid" }, isNew ? "new project" : "import existing")),
    isNew ? newProjectForm() : importForm());
}

function newProjectForm() {
  // optional per-project provisioning (canonical-model §3): the picker is
  // the only place an approach gets chosen at create time; null = none.
  const approachSel = h("select", { name: "approach", "aria-label": "provisioning approach" },
    h("option", { value: "" }, "none — unprovisioned (default)"),
    h("option", { value: "config-emit" },
      "config-emit — emit the harness config into the project"),
    h("option", { value: "aidlc" },
      "aidlc — deploy the AIDLC scaffold from a source"),
    h("option", { value: "gas-town" },
      "gas-town — gt/br rig setup (only while NOT radar-connected)"));
  const srcKind = h("select", { name: "src_kind", "aria-label": "aidlc source kind" },
    h("option", { value: "path" }, "local path"),
    h("option", { value: "git" }, "git repo"));
  const srcPath = h("input", { type: "text", name: "src_path",
    placeholder: "folder holding the scaffold, e.g. D:\\dev\\si-aidlc-test" });
  const srcUrl = h("input", { type: "text", name: "src_url",
    placeholder: "https://github.com/<owner>/<scaffold>.git" });
  const aidlcSrc = h("div", { class: "f", style: "display: none" },
    "AIDLC source ", srcKind, " ", srcPath, " ", srcUrl,
    h("span", { class: "hint" },
      "deployed into the project folder; files that already exist but "
      + "weren't deployed by the workbench are never clobbered"));
  const syncSrc = () => {
    const aidlc = approachSel.value === "aidlc";
    aidlcSrc.style.display = aidlc ? "" : "none";
    if (aidlc) {
      srcPath.style.display = srcKind.value === "path" ? "" : "none";
      srcUrl.style.display = srcKind.value === "git" ? "" : "none";
    }
  };
  approachSel.addEventListener("change", syncSrc);
  srcKind.addEventListener("change", syncSrc);

  const form = h("form", {
    class: "card formcard",
    onsubmit: async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const body = {
        name: fd.get("name"), path: fd.get("path"),
        owner: fd.get("owner"), repo: fd.get("repo"),
        crew: fd.get("crew"), radar: fd.get("radar") === "on",
      };
      const approach = fd.get("approach");
      if (approach === "config-emit" || approach === "gas-town") {
        body.provisioning = { approach };
      } else if (approach === "aidlc") {
        body.provisioning = {
          approach: "aidlc",
          source: srcKind.value === "git"
            ? { kind: "git", url: (fd.get("src_url") || "").trim() }
            : { kind: "path", path: (fd.get("src_path") || "").trim() },
        };
      }
      try {
        const p = await api("/projects", { method: "POST", body });
        openProject(p.id);
      } catch (err) { banner(err.message); }
    },
  },
    h("h3", {}, "New project"),
    field("name", "Name", true),
    field("path", "Local folder (git clone)"),
    field("owner", "GitHub owner"),
    field("repo", "GitHub repo"),
    field("crew", "Crew"),
    h("label", { class: "f" },
      h("input", { type: "checkbox", name: "radar", checked: "" }),
      " Issue Radar (on by default)"),
    h("label", { class: "f" }, "Provisioning ", approachSel),
    aidlcSrc,
    h("button", {}, "Create"));

  // prefill the owner field with the settings default owner (editable —
  // the backend falls back to it on create anyway; this is just UX)
  const ownerInput = form.querySelector('input[name="owner"]');
  api("/settings").then((s) => {
    const dflt = (((s.github || {}).default_owner) || "").trim();
    if (dflt && ownerInput && !ownerInput.value) {
      ownerInput.value = dflt;
      ownerInput.placeholder = "default owner: " + dflt;
    }
  }).catch(() => {});
  return form;
}

function importForm() {
  return h("form", {
    class: "card formcard",
    onsubmit: async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const r = await api("/projects/import", {
          method: "POST", body: { path: fd.get("path") },
        });
        // openProject re-renders, so banner AFTER it or it gets wiped
        openProject(r.project);
        banner(r.git ? ("imported → " + r.project + " — " + r.git)
                     : ("imported → " + r.project), "ok");
      } catch (err) { banner(err.message); }
    },
  },
    h("h3", {}, "Import existing"),
    field("path", "Folder to import", true),
    h("p", { class: "muted" },
      "Detects git/remote/radar/harness state, creates the project, " +
      "plans only the missing steps."),
    h("button", {}, "Detect + import"));
}

function openProject(id) {
  state.project = id;
  state.subtab = "overview";
  state.projForm = null;
  render();
}

function projectView() {
  const subs = ["overview", "setup", "config", "generate", "workflow"];
  return h("div", {},
    h("div", { class: "subbar" },
      h("button", {
        class: "tab",
        onclick: () => { state.project = null; render(); },
      }, "← projects"),
      subs.map((s) =>
        h("button", {
          class: "tab" + (state.subtab === s ? " on" : ""),
          type: "button",
          "aria-pressed": String(state.subtab === s),
          onclick: () => { state.subtab = s; render(); },
        }, s)),
      h("span", { class: "pid" }, state.project)),
    state.subtab === "overview" ? overview()
      : state.subtab === "setup" ? setup()
        : state.subtab === "config" ? projectConfig()
          : state.subtab === "generate" ? generateView()
            : workflowView());
}

/**
 * The setup pipeline as a vertical stepper: status rail + dot per step,
 * name / id / status chip, note underneath, and — when `pid` is given —
 * run and disable actions on the right. Read-only when pid is null
 * (the Overview tab); Setup passes the project id.
 */
function pipelineView(steps, pid) {
  if (!steps || !steps.length) {
    return emptyBox("no setup steps yet — import the project to plan them");
  }
  const chipCls = (s) => s === "done" ? "green" : s === "failed" ? "red"
    : s === "needs-run" ? "amber" : "dim";
  const runStep = (s) => async () => {
    try {
      const out = await api(`/projects/${pid}/setup/run`,
        { method: "POST", body: { step: s.id } });
      render();
      // Banner the REAL outcome, not just the HTTP status: a step that
      // didn't reach "done" (e.g. an unconfigured provisioning approach)
      // must never masquerade as a green success.
      const results = out || [];
      const failed = results.filter((r) => r.status === "failed");
      if (failed.length) {
        banner(failed.map((r) => r.id + ": " + (r.note || "failed")).join(" · "));
        return;
      }
      const stalled = results.filter((r) => r.status !== "done" && r.note);
      if (stalled.length) {
        // ran but didn't complete (placeholder / needs a follow-up) —
        // amber, deliberately not green
        banner(stalled.map((r) => r.id + ": " + r.note).join(" · "), "warn");
        return;
      }
      const notes = results.filter((r) => r.status === "done" && r.note);
      if (notes.length) {
        banner(notes.map((r) => r.id + ": " + r.note).join(" · "), "ok");
      }
    } catch (e) { banner(e.message); }
  };
  const toggleStep = (s, enabled) => async () => {
    try {
      await api(`/projects/${pid}/setup/enable`,
        { method: "POST", body: { step: s.id } });
      render();
    } catch (e) { banner(e.message); }
  };
  return h("div", { class: "pipeline" }, steps.map((s, i) => {
    const enabled = s.enabled !== false;
    return h("div", { class: "pstep st-" + (enabled ? s.status : "disabled") },
      h("span", { class: "pdot", "aria-hidden": "true" }),
      h("div", { class: "pbody" },
        h("div", { class: "prow" },
          h("span", { class: "pnum" }, String(i + 1)),
          h("span", { class: "pname" }, s.name || s.id),
          h("span", { class: "pidmono" }, s.id),
          enabled
            ? h("span", { class: "chip " + chipCls(s.status) }, s.status)
            : h("span", { class: "chip dim",
                title: "step toggled off — skipped, doesn't block setup" },
              "skipped")),
        s.note ? h("div", { class: "pnote" }, s.note) : null),
      pid ? h("div", { class: "pacts btnrow" },
        h("button", { onclick: runStep(s) }, "run"),
        h("button", { class: "ghost", onclick: toggleStep(s, enabled) },
          enabled ? "disable" : "enable")) : null);
  }));
}

function overview() {
  const box = h("div", { class: "card" }, loading("state"));
  api(`/projects/${state.project}/state`)
    .then((st) => box.replaceChildren(
      h("h3", {}, "Dependency chips"),
      h("div", { class: "btnrow" }, Object.entries(st.chips).map(([k, v]) =>
        h("span", { class: "chip " + v }, k))),
      h("h3", {}, "Setup pipeline"),
      pipelineView(st.steps, null),
      h("p", { class: "muted" },
        "Run individual steps from the Setup tab; the pipeline is "
        + "idempotent. git-baseline is re-verified live against GitHub on "
        + "every view — a stale 'done' can't stick.")))
    .catch((e) => box.replaceChildren(errBox(e.message)));
  return box;
}

function updForm(proj, ident) {
  const f = (name, label, val) =>
    h("label", { class: "f" }, label + " ",
      h("input", { type: "text", name, value: val || "" }));
  // owner unset + GitHub identities from OAuth in hand -> offer them as a
  // pick-list (blank included, in case the owner is deliberately empty).
  // No identities (no token, API down) -> plain text field as before.
  const ids = ident
    ? [...new Set([ident.login, ...(ident.orgs || [])].filter(Boolean))] : [];
  const ownerField = () => {
    if (proj.repo.owner || !ids.length) {
      return f("owner", "GitHub owner", proj.repo.owner);
    }
    return h("label", { class: "f" }, "GitHub owner ",
      h("select", { name: "owner" },
        h("option", { value: "" }, "(blank — leave unset)"),
        ids.map((v) => h("option", { value: v }, v))),
      h("span", { class: "hint" },
        "identities from your GitHub OAuth (Settings → GitHub)"));
  };
  return h("form", {
    onsubmit: async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        await api(`/projects/${state.project}/update`, {
          method: "POST",
          body: {
            path: fd.get("path"), owner: fd.get("owner"), repo: fd.get("repo"),
            baseline: fd.get("baseline"), crew: fd.get("crew"),
          },
        });
        // render() first, then banner() — render replaces root's children,
        // so a banner prepended before it would be wiped instantly
        render();
        banner("project updated", "ok");
      } catch (err) { banner(err.message); }
    },
  },
    f("path", "Local folder", proj.path),
    ownerField(),
    f("repo", "Github Repo Name", proj.repo.repo),
    f("baseline", "Baseline", proj.repo.baseline),
    f("crew", "Crew", proj.radar.crew),
    h("button", {}, "Save"));
}

function setup() {
  const box = h("div", {}, loading("setup"));
  Promise.all([
    api(`/projects/${state.project}/setup`),
    api(`/projects/${state.project}`),
    // identities for the owner pick-list; null when OAuth has none (or down)
    api("/github/identity").catch(() => null),
  ])
    .then(([steps, proj, ident]) => box.replaceChildren(
      h("div", { class: "card" },
        h("h3", {}, "Setup pipeline"),
        h("p", { class: "muted" },
          "Run steps individually or in order; steps can be toggled off to " +
          "skip them (idempotent — safe to re-run). git-baseline's status is " +
          "verified live against GitHub, not remembered."),
        pipelineView(steps, state.project)),
      h("div", { class: "card formcard" },
        h("h3", {}, "Update project"),
        h("p", { class: "muted" },
          "Fix the record in place — no recreate needed. With owner+repo "
          + "set, the git-baseline step commits what's on disk, creates the "
          + "GitHub repo (private, empty) and pushes — it needs a GitHub "
          + "token (Settings → GitHub)."),
        updForm(proj, ident)),
      h("div", { class: "card dangercard" },
        h("h3", { class: "danger-h" }, "Danger"),
        h("p", { class: "muted" },
          "Drops the record from the workbench. The local folder is never "
          + "touched unless you explicitly choose to delete it — that takes "
          + "typing the project id."),
        removeFlow(proj.id, proj.path, async (deleteFiles) => {
          const r = await api(`/projects/${proj.id}/remove`, {
            method: "POST", body: { delete_files: deleteFiles } });
          // render() first, then banner() — render replaces root's children,
          // so a banner prepended before it would be wiped instantly
          state.project = null;
          state.tab = "projects";
          render();
          banner("removed " + (r.name || r.removed) + " — " + r.files, "ok");
        }))))
    .catch((e) => box.replaceChildren(errBox(e.message)));
  return box;
}

// --- generation ---------------------------------------------------------------
// Harness ids come from the registry (GET /harnesses: built-ins + custom
// harnesses) — the UI never hardcodes them. The cache is refreshed whenever
// the Settings harness manager changes something.
let harnessCache = null;

async function harnessList(force) {
  if (force || !harnessCache) harnessCache = await api("/harnesses");
  return harnessCache;
}

/** Harness picker: one toggle chip per registry entry. `chosen` is the
 *  live Set of selected ids; the chips redraw on every toggle. */
function harnessChips(specs, chosen) {
  const row = h("div", { class: "btnrow", role: "group",
                         "aria-label": "target harnesses" });
  const redraw = () => row.replaceChildren(...specs.map((spec) => {
    const on = chosen.has(spec.id);
    return h("button", {
      class: "tab" + (on ? " on" : ""),
      type: "button",
      "aria-pressed": String(on),
      title: spec.id + (spec.kind === "custom" ? " — custom harness" : ""),
      onclick: () => {
        on ? chosen.delete(spec.id) : chosen.add(spec.id);
        redraw();
      },
    }, spec.name || spec.id);
  }));
  redraw();
  return row;
}

function generateView() {
  const box = h("div", { class: "card" }, loading("project + registry"));
  const chosen = new Set();
  const preview = h("div", {});
  const confirmSlot = h("span", { class: "btnrow" });
  const runBtn = h("button", { style: "margin-top: 8px", disabled: "disabled" },
    "preview first");
  let lastPlan = null;

  const doPreview = async () => {
    if (!chosen.size) { banner("pick at least one harness"); return; }
    preview.replaceChildren(loading("preview"));
    runBtn.disabled = true;
    runBtn.textContent = "preview first";
    lastPlan = null;
    try {
      const p = await api(`/projects/${state.project}`);
      const plan = await api("/generate/preview", {
        method: "POST",
        body: { project: p.id, harnesses: [...chosen] },
      });
      lastPlan = plan;
      preview.replaceChildren(
        h("h3", {}, "Generate preview"),
        h("p", { class: "muted" },
          "loadout " + plan.loadout + " · " + plan.items + " items · " +
          plan.files.length + " files across: " + plan.harnesses.join(", ")),
        plan.files.length
          ? h("div", { class: "tblwrap" },
            h("table", {},
              h("tr", {}, h("th", { scope: "col" }, "path"),
                h("th", { scope: "col" }, "emitter")),
              plan.files.map((f) => h("tr", {},
                h("td", {}, f.path), h("td", { class: "muted" }, f.emitter)))))
          : emptyBox("no files — the loadout resolved to zero items"),
        h("div", { class: "btnrow", style: "margin-top: 8px" }, runBtn, confirmSlot));
      runBtn.disabled = false;
      runBtn.textContent = "write + commit";
    } catch (e) {
      preview.replaceChildren(errBox(e.message));
    }
  };

  runBtn.onclick = () => {
    if (!lastPlan) return;
    confirmSlot.replaceChildren(confirmRow(
      "Write " + lastPlan.files.length + " files into the project and git-commit?",
      "yes, write", async () => {
        confirmSlot.replaceChildren();
        try {
          const r = await api("/generate/run", {
            method: "POST",
            body: { project: state.project, harnesses: lastPlan.harnesses },
          });
          banner("generated: " + r.written.length + " files" +
            (r.committed ? " (committed)" : ""), "ok");
          render();
        } catch (e) { banner(e.message); }
      }));
  };

  Promise.all([api(`/projects/${state.project}`), harnessList()])
    .then(([p, specs]) => {
      // the project is the first-class citizen: its own harness selection
      // is the default target set. Toggling here is a per-run override —
      // persist changes permanently in the Config sub-tab.
      chosen.clear();
      for (const hid of (p.harnesses || ["universal"])) chosen.add(hid);
      box.replaceChildren(
        h("h3", {}, "Generate harness files"),
        h("p", { class: "muted" },
          "Compose the project's library loadout into harness-specific "
          + "files. The chips default to the project's own harness "
          + "selection; preview shows exactly what lands where, and "
          + "writing commits to git."),
        harnessChips(specs, chosen),
        h("div", { class: "btnrow" },
          h("button", { onclick: doPreview }, "preview")),
        preview);
    })
    .catch((e) => box.replaceChildren(errBox(e.message)));
  return box;
}

// --- project config (WS-D): loadout, harness selection, provisioning --------
// The project is the first-class citizen: it picks its loadout, its target
// harnesses, and (optionally) how it gets provisioned. Everything here is
// live-verified — the provisioning status is re-checked on every view, so
// a stale "done" can't stick.
function projectConfig() {
  const box = h("div", {}, loading("project config"));
  Promise.all([
    api(`/projects/${state.project}`),
    api("/loadouts"),
    harnessList(),
  ])
    .then(([proj, loadouts, specs]) => box.replaceChildren(
      h("div", { class: "cards" },
        configCard(proj, loadouts, specs),
        provisionCard(proj))))
    .catch((e) => box.replaceChildren(errBox(e.message)));
  return box;
}

function configCard(proj, loadouts, specs) {
  const curRef = (proj.loadout || {}).ref || "core";
  const loSel = h("select", { "aria-label": "loadout" });
  const ids = loadouts.map((lo) => lo.id);
  if (!ids.includes(curRef)) ids.unshift(curRef); // defensive: keep current visible
  loSel.replaceChildren(...ids.map((id) => {
    const lo = loadouts.find((l) => l.id === id);
    return h("option", { value: id }, (lo && lo.name) || id);
  }));
  loSel.value = curRef;
  const saveLo = h("button", {}, "Save loadout");
  saveLo.onclick = async () => {
    try {
      await api(`/loadouts/${encodeURIComponent(loSel.value)}/assign`, {
        method: "POST", body: { project: proj.id },
      });
      banner("loadout assigned: " + loSel.value, "ok");
      render();
    } catch (e) { banner(e.message); }
  };

  // harness selection — persisted on the project record (the generate tab
  // defaults to it; an explicit pick there is only a per-run override)
  const chosen = new Set(proj.harnesses || ["universal"]);
  const saveH = h("button", {}, "Save harnesses");
  saveH.onclick = async () => {
    try {
      await api(`/projects/${proj.id}/update`, {
        method: "POST", body: { harnesses: [...chosen] },
      });
      banner(chosen.size
        ? "harnesses saved: " + [...chosen].join(", ")
        : "harnesses saved (empty falls back to universal)", "ok");
      render();
    } catch (e) { banner(e.message); }
  };

  return h("div", { class: "card" },
    h("h3", {}, "Project configuration"),
    h("p", { class: "muted" },
      "Global library items resolve through the project's loadout; the "
      + "harness chips choose where generation lands (item.harnesses "
      + "targeting still applies per item)."),
    h("label", { class: "f" }, "Loadout ", loSel, " ", saveLo),
    h("h4", {}, "Target harnesses"),
    harnessChips(specs, chosen),
    h("div", { class: "btnrow" }, saveH,
      h("span", { class: "muted" },
        chosen.size ? "" : "empty selection falls back to universal")));
}

function provisionCard(proj) {
  const prov = proj.provisioning || {};
  const approachSel = h("select", { "aria-label": "provisioning approach" },
    h("option", { value: "" }, "none — unprovisioned"),
    h("option", { value: "config-emit" },
      "config-emit — emit the harness config into the project"),
    h("option", { value: "aidlc" },
      "aidlc — deploy the AIDLC scaffold from a source"),
    h("option", { value: "gas-town" },
      "gas-town — gt/br rig setup (only while NOT radar-connected)"));
  approachSel.value = prov.approach || "";
  const src = prov.source || {};
  const srcKind = h("select", { "aria-label": "aidlc source kind" },
    h("option", { value: "path" }, "local path"),
    h("option", { value: "git" }, "git repo"));
  srcKind.value = src.kind || "path";
  const srcPath = h("input", { type: "text", value: src.path || "",
    placeholder: "folder holding the scaffold" });
  const srcUrl = h("input", { type: "text", value: src.url || "",
    placeholder: "https://github.com/<owner>/<scaffold>.git" });
  const aidlcFields = h("div", { class: "f", style: "display: none" },
    "source ", srcKind, " ", srcPath, " ", srcUrl);
  const syncFields = () => {
    const aidlc = approachSel.value === "aidlc";
    aidlcFields.style.display = aidlc ? "" : "none";
    if (aidlc) {
      srcPath.style.display = srcKind.value === "path" ? "" : "none";
      srcUrl.style.display = srcKind.value === "git" ? "" : "none";
    }
  };
  approachSel.addEventListener("change", syncFields);
  srcKind.addEventListener("change", syncFields);
  syncFields();

  const statusBox = h("div", {});
  const refreshStatus = () => {
    statusBox.replaceChildren(loading("provision status"));
    api(`/projects/${proj.id}/provision`)
      .then((d) => statusBox.replaceChildren(provisionStatus(d)))
      .catch((e) => statusBox.replaceChildren(errBox(e.message)));
  };
  refreshStatus();

  const saveBtn = h("button", {}, "Save provisioning");
  saveBtn.onclick = async () => {
    const approach = approachSel.value;
    let block = null;
    if (approach === "config-emit" || approach === "gas-town") {
      block = { approach };
    } else if (approach === "aidlc") {
      block = {
        approach: "aidlc",
        source: srcKind.value === "git"
          ? { kind: "git", url: srcUrl.value.trim() }
          : { kind: "path", path: srcPath.value.trim() },
      };
    }
    try {
      await api(`/projects/${proj.id}/update`, {
        method: "POST", body: { provisioning: block },
      });
      banner(block ? "provisioning set: " + block.approach
        : "provisioning removed (unprovisioned)", "ok");
      refreshStatus();
    } catch (e) { banner(e.message); }
  };

  const runBtn = h("button", { class: "ghost" }, "Run provisioning step");
  runBtn.onclick = async () => {
    runBtn.disabled = true;
    try {
      const out = await api(`/projects/${proj.id}/setup/run`,
        { method: "POST", body: { step: "provisioning" } });
      const r = (out || [])[0] || {};
      banner("provisioning: " + (r.status || "?")
        + (r.note ? " — " + r.note : ""),
        r.status === "done" ? "ok" : r.status === "failed" ? "error" : "warn");
    } catch (e) { banner(e.message); }
    finally { runBtn.disabled = false; refreshStatus(); }
  };

  return h("div", { class: "card" },
    h("h3", {}, "Provisioning"),
    h("p", { class: "muted" },
      "Optional per-project configuration — none means unprovisioned. "
      + "config-emit writes the loadout/harness config into the project "
      + "folder; aidlc deploys a scaffold from a per-project source; "
      + "gas-town is only offered while the project is NOT connected in "
      + "Issue Radar (the live check decides — a radar-connected project "
      + "refuses the run)."),
    h("label", { class: "f" }, "Approach ", approachSel),
    aidlcFields,
    h("div", { class: "btnrow" }, saveBtn, runBtn),
    h("h4", {}, "Live status"),
    statusBox);
}

function provisionStatus(d) {
  const cls = { done: "green", failed: "red", "needs-run": "amber" }[d.status]
    || "dim";
  const meta = d.meta || {};
  const bits = [];
  if (meta.emitted_at) bits.push("emitted " + shortTs(meta.emitted_at));
  if (meta.deployed_at) bits.push("deployed " + shortTs(meta.deployed_at));
  if (d.meta_files != null) {
    bits.push(d.meta_files + " workbench-owned file"
      + (d.meta_files === 1 ? "" : "s"));
  }
  if (meta.source && (meta.source.url || meta.source.path)) {
    bits.push("source: " + (meta.source.url || meta.source.path));
  }
  return h("div", {},
    h("span", { class: "chip " + cls }, d.status),
    d.approach ? h("span", { class: "pidmono" }, " " + d.approach) : null,
    h("p", { class: "muted" }, d.note || ""),
    bits.length ? h("p", { class: "muted" }, bits.join(" · ")) : null);
}

// --- workflow (WS4) -----------------------------------------------------------
function workflowView() {
  const box = h("div", { class: "card" }, loading("workflow"));
  const ta = h("textarea", { rows: "14", "aria-label": "workflow graph JSON" },
    JSON.stringify({
      nodes: [
        { id: "start", type: "trigger" },
        { id: "work", type: "llm", data: { prompt: "…"} },
      ],
      edges: [{ from: "start", to: "work" }],
    }, null, 2));
  api("/workflow/runs?project=" + state.project)
    .then((runs) => {
      const runRow = (r) => {
        const act = h("td", { class: "btnrow", style: "margin:0" });
        act.append(h("button", {
          onclick: async () => {
            try {
              const rr = await api("/workflow/step", {
                method: "POST", body: { run: r.id } });
              banner("run " + rr.id + " → " + rr.status, "ok");
              render();
            } catch (e) { banner(e.message); }
          },
        }, "step"));
        if (r.status === "waiting-approval") {
          act.append(h("button", {
            onclick: () => act.replaceChildren(inlineAsk("dev", "approve",
              async (by) => {
                try {
                  const rr = await api("/workflow/approve", {
                    method: "POST", body: { run: r.id, by } });
                  banner("run " + rr.id + " → " + rr.status, "ok");
                  render();
                } catch (e) { banner(e.message); }
              })),
          }, "approve"));
        }
        return h("tr", {},
          h("td", { class: "muted" }, r.id),
          h("td", { class: "st-" + r.status }, r.status),
          h("td", {}, h("span", { class: "btnrow", style: "margin:0" },
            Object.entries(r.nodes || {}).map(([nid, st]) =>
              h("span", {
                class: "chip " + (st.status === "done" ? "green"
                  : st.status === "failed" ? "red" : "dim"),
                title: nid + ": " + st.status }, nid)))),
          act);
      };
      box.replaceChildren(
        h("h3", {}, "Workflow (durable DAG)"),
        h("p", { class: "muted" },
          "Node types: trigger · llm (127.0.0.1:1234) · http · code · logic · human-approve. " +
          "Runs resume across sessions; a node's input hash prevents re-firing succeeded work."),
        h("details", {}, h("summary", {}, "Edit graph JSON"), ta),
        h("div", { class: "btnrow" },
          h("button", {
            onclick: async () => {
              try {
                const g = JSON.parse(ta.value);
                await api("/workflow/graph", {
                  method: "POST",
                  body: { project: state.project, graph: g },
                });
                banner("graph saved", "ok");
              } catch (e) { banner(e.message); }
            },
          }, "save graph"),
          h("button", {
            onclick: async () => {
              try {
                const r = await api("/workflow/start", {
                  method: "POST", body: { project: state.project },
                });
                banner("run " + r.id + " → " + r.status, "ok");
                render();
              } catch (e) { banner(e.message); }
            },
          }, "start run")),
        h("h4", {}, "runs (" + runs.length + ")"),
        runs.length
          ? h("div", { class: "tblwrap" },
            h("table", {},
              h("tr", {}, h("th", { scope: "col" }, "run"),
                h("th", { scope: "col" }, "status"),
                h("th", { scope: "col" }, "nodes"), h("th", { scope: "col" }, "")),
              runs.map(runRow)))
          : emptyBox("no runs yet — save a graph, then start a run"));
    })
    .catch((e) => box.replaceChildren(errBox(e.message)));
  return box;
}

// --- library (WS2) -------------------------------------------------------------
// The library is a created project of its own: items and loadouts are
// versioned in a git repo (committed + pushed on every change) — no
// snapshots. Top-level sub-tabs: items · loadouts.
function libraryTab() {
  const repoBar = h("div", { class: "card" }, loading("library repo"));
  api("/library/repo")
    .then((r) => repoBar.replaceChildren(libraryRepoCard(r)))
    .catch((e) => repoBar.replaceChildren(errBox(e.message)));

  return h("div", {},
    h("div", { class: "subbar" },
      ["items", "loadouts"].map((s) =>
        h("button", {
          class: "tab" + (state.libtab === s ? " on" : ""),
          type: "button",
          "aria-pressed": String(state.libtab === s),
          onclick: () => { state.libtab = s; render(); },
        }, s))),
    repoBar,
    state.libtab === "loadouts" ? libraryLoadouts() : libraryItems());
}

function libraryItems() {
  const box = h("div", { class: "card" }, loading("items"));
  api("/library/items")
    .then((its) => box.replaceChildren(
      h("h3", {}, "Items (" + its.length + ")"),
      its.length ? h("div", { class: "tblwrap" },
        h("table", {},
          h("tr", {}, h("th", { scope: "col" }, "id"), h("th", { scope: "col" }, "type"),
            h("th", { scope: "col" }, "name"), h("th", { scope: "col" }, "version"),
            h("th", { scope: "col" }, "updated")),
          its.map((i) => h("tr", {},
            h("td", {}, i.id), h("td", {}, i.type), h("td", {}, i.name),
            h("td", {}, i.version != null ? String(i.version) : "—"),
            h("td", { class: "muted" }, shortTs(i.updated))))))
        : emptyBox("empty — the Foreman seeds on first run"),
      h("p", { class: "muted" },
        "add/edit items via the API or MCP (library.items.add / .edit) — " +
        "six types: rules · skills · agents · mcp · prompts · hooks")))
    .catch((e) => box.replaceChildren(errBox(e.message)));
  return box;
}

function libraryLoadouts() {
  const box = h("div", { class: "card" }, loading("loadouts"));
  api("/loadouts")
    .then((los) => box.replaceChildren(
      h("h3", {}, "Loadouts (" + los.length + ")"),
      ...(los.length ? los.map((lo) => h("div", { class: "card", style: "margin: 6px 0" },
        h("strong", {}, lo.id + " — " + (lo.name || "")),
        h("div", { class: "btnrow" }, (lo.items || []).map((iid) =>
          h("span", { class: "chip dim" }, iid))),
        h("p", { class: "muted" },
          "filter semantics: in iff (matches any include) AND (no exclude) — " +
          (lo.items || []).length + " items resolve")))
        : [emptyBox("no loadouts yet")]),
      h("p", { class: "muted" },
        "assign a loadout to a project via POST /loadouts/<id>/assign")))
    .catch((e) => box.replaceChildren(errBox(e.message)));
  return box;
}

/** The library-repo card: create it (when missing) or show its git state.
 * Creating wires a GitHub repo + the local clone under the app data dir;
 * from then on every library change is committed + pushed automatically. */
function libraryRepoCard(r) {
  if (!r.configured) {
    const owner = h("input", {
      type: "text", "aria-label": "GitHub owner",
      placeholder: "owner (default: Settings → GitHub)",
    });
    const name = h("input", {
      type: "text", "aria-label": "repo name",
      placeholder: r.default_repo || "si-workbench-library",
    });
    const out = h("div", {});
    const btn = h("button", { type: "button" }, "Create library repo");
    btn.onclick = async () => {
      btn.disabled = true;
      out.replaceChildren(h("span", { class: "muted" }, "creating…"));
      try {
        const rep = await api("/library/repo", {
          method: "POST",
          body: { owner: owner.value.trim(), repo: name.value.trim() },
        });
        if (rep.ok === false) {
          out.replaceChildren(errBox(rep.note || "create failed"));
          btn.disabled = false;
          return;
        }
        banner("library repo ready" + (rep.note ? " — " + rep.note : ""), "ok");
        render();
      } catch (e) {
        out.replaceChildren(errBox(e.message));
        btn.disabled = false;
      }
    };
    return h("div", {},
      h("strong", {}, "Library repo — not created yet"),
      h("p", { class: "muted" },
        "The library is versioned as a real git project: create it and every "
        + "item/loadout change is committed + pushed to GitHub instead of "
        + "being snapshotted."),
      h("div", { class: "btnrow" }, owner, name, btn),
      out);
  }
  const ls = r.last_sync || {};
  const syncLine = ls.ts
    ? "last sync " + shortTs(ls.ts) + ": "
      + (ls.commit ? "commit " + ls.commit + ", " : "")
      + (ls.pushed ? "pushed" : "not pushed"
         + (ls.note ? " (" + ls.note + ")" : ""))
    : "no sync yet";
  const syncBtn = h("button", { class: "ghost", type: "button" }, "Sync now");
  syncBtn.onclick = async () => {
    syncBtn.disabled = true;
    try {
      const rep = await api("/library/repo/sync", { method: "POST", body: {} });
      banner(rep.configured === false ? "library repo not created yet"
        : rep.pushed ? "synced + pushed"
          : "committed" + (rep.note ? " — " + rep.note : ""),
        rep.pushed ? "ok" : "warn");
      render();
    } catch (e) {
      banner(e.message);
      syncBtn.disabled = false;
    }
  };
  return h("div", {},
    h("strong", {}, "Library repo — " + r.owner + "/" + r.repo + " "),
    h("span", { class: "chip green" }, "git"),
    h("p", { class: "muted" },
      h("a", { href: r.url, target: "_blank", rel: "noopener" }, r.url),
      " · local: ", r.local,
      r.is_git ? "" : " · ⚠ the local folder isn't a git repo anymore"),
    h("p", { class: "muted" }, r.head ? r.head + " · " : "", syncLine),
    h("div", { class: "btnrow" }, syncBtn));
}

// --- foreman side panel ------------------------------------------------------
// Built once and kept alive across renders: switching tabs re-attaches the
// same element, so the conversation, scroll position and draft input survive.
// The chat itself persists server-side (/chat); this only keeps the surface
// docked, sticky and resizable.
const FOREMAN_W_MIN = 300, FOREMAN_W_MAX = 640, FOREMAN_W_DEF = 380;

function buildForemanPanel() {
  const msgs = h("div", { class: "chat-msgs", "aria-live": "polite" });
  const input = h("textarea", {
    rows: "2", "aria-label": "message the foreman",
    placeholder: "e.g. what projects do we have? set one up for me",
  });
  const send = h("button", { type: "button" }, "Send");
  const clearBtn = h("button", { class: "ghost", type: "button" }, "clear");
  const clearSlot = h("span", { class: "fclear" });
  const status = h("span", { class: "hint fstat" });
  const errSlot = h("div", { class: "ferr" });
  let current = [];
  let busy = false;

  const renderMsgs = (list) => {
    current = list;
    const names = {};
    for (const m of list) {
      for (const tc of m.tool_calls || []) {
        names[tc.id] = (tc.function || {}).name || "tool";
      }
    }
    if (!list.length) {
      msgs.replaceChildren(emptyBox(
        "no conversation yet — say something to the foreman."));
      return;
    }
    const node = (m) => {
      if (m.role === "user") {
        return h("div", { class: "msg user" }, m.content || "");
      }
      if (m.role === "tool") {
        return h("div", { class: "toolrow" },
          h("span", { class: "toolchip" },
            "⚙ " + (names[m.tool_call_id] || "tool")),
          h("span", { class: "toolarg", title: m.content || "" },
            (m.content || "").slice(0, 160)));
      }
      const row = h("div", { class: "msgrow left" });
      if (m.content) {
        row.append(h("div", { class: "msg assistant" }, m.content));
      }
      for (const tc of m.tool_calls || []) {
        const fn = tc.function || {};
        let args = fn.arguments || "";
        try { args = JSON.stringify(JSON.parse(args)); } catch (e) { /* raw */ }
        row.append(h("div", { class: "toolrow" },
          h("span", { class: "toolchip" }, "⚙ " + (fn.name || "tool")),
          h("span", { class: "toolarg", title: args }, args.slice(0, 160))));
      }
      return row;
    };
    msgs.replaceChildren(...list.map(node));
    msgs.scrollTop = msgs.scrollHeight;
  };

  const load = () => {
    msgs.replaceChildren(loading("conversation"));
    api("/chat")
      .then((c) => renderMsgs(c.messages || []))
      .catch((e) => msgs.replaceChildren(errBox(e.message)));
    api("/settings").then((s) => {
      const wf = (s || {}).workflow || {};
      status.textContent = wf.model
        ? "model: " + wf.model + (wf.infer ? "  ·  " + wf.infer : "")
        : "no model selected — Settings → Workflow";
    }).catch(() => {});
  };

  const doSend = async () => {
    if (busy) return;
    const text = input.value.trim();
    if (!text) return;
    busy = true;
    send.disabled = true;
    input.disabled = true;
    errSlot.replaceChildren();
    input.value = "";
    renderMsgs([...current, { role: "user", content: text }]);
    msgs.append(h("div", { class: "msg assistant" }, loading("foreman")));
    msgs.scrollTop = msgs.scrollHeight;
    try {
      const r = await api("/chat", { method: "POST", body: { message: text } });
      renderMsgs(r.messages || []);
      if (r.tools === false) {
        errSlot.replaceChildren(h("div", { class: "hint" },
          "note: this provider does not accept tool calls — chat only."));
      }
    } catch (e) {
      renderMsgs(current);
      errSlot.replaceChildren(errBox(e.message));
    } finally {
      busy = false;
      send.disabled = false;
      input.disabled = false;
      input.focus();
    }
  };

  send.onclick = doSend;
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); doSend(); }
  });
  clearBtn.onclick = () => {
    clearSlot.replaceChildren(confirmRow(
      "clear the whole conversation?", "clear", async () => {
        try { await api("/chat/clear", { method: "POST" }); load(); }
        catch (e) { banner(e.message); }
      }));
  };

  foremanRefresh = load;
  load();
  applyForemanW();

  const grip = h("div", {
    class: "grip", role: "separator", "aria-orientation": "vertical", tabindex: "0",
    "aria-label": "resize the foreman panel — drag, or focus and use the arrow keys",
    title: "drag to resize · double-click to reset",
  });
  wireForemanGrip(grip);

  return h("aside", { class: "foreman", "aria-label": "foreman chat" },
    grip,
    h("div", { class: "fhead" },
      h("h3", {}, "Foreman"),
      h("button", {
        class: "fclose", type: "button", "aria-label": "close the foreman panel",
        title: "close", onclick: toggleForeman,
      }, "×")),
    h("p", { class: "hint fdesc" },
      "The site foreman drives the workbench for you through the provider "
      + "and model you picked in Settings. It reads state before acting, and "
      + "only approves when you explicitly say so."),
    status,
    msgs,
    errSlot,
    h("div", { class: "chat-input" },
      input,
      h("div", { class: "chat-side" }, send, clearBtn)),
    clearSlot);
}

/** Drag-to-resize for the foreman panel grip (pointer + keyboard). */
function wireForemanGrip(grip) {
  let dragging = false;
  const clampW = (w) => Math.max(FOREMAN_W_MIN, Math.min(FOREMAN_W_MAX, Math.round(w)));
  const curW = () => parseInt(getComputedStyle(foremanPanel).width, 10) || foremanW;
  const setW = (w) => {
    foremanW = clampW(w); // desktop value, survives narrow shrinking
    applyForemanW();
  };
  const save = saveForemanW;
  grip.addEventListener("pointerdown", (e) => {
    dragging = true;
    grip.classList.add("drag");
    grip.setPointerCapture(e.pointerId);
    document.body.style.userSelect = "none";
    e.preventDefault();
  });
  grip.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    setW(foremanPanel.getBoundingClientRect().right - e.clientX);
  });
  const end = () => {
    if (!dragging) return;
    dragging = false;
    grip.classList.remove("drag");
    document.body.style.userSelect = "";
    save();
  };
  grip.addEventListener("pointerup", end);
  grip.addEventListener("pointercancel", end);
  grip.addEventListener("dblclick", () => { setW(FOREMAN_W_DEF); save(); });
  grip.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") { setW(curW() + 24); save(); e.preventDefault(); }
    else if (e.key === "ArrowRight") { setW(curW() - 24); save(); e.preventDefault(); }
    else if (e.key === "Home") { setW(FOREMAN_W_DEF); save(); e.preventDefault(); }
  });
}

// --- harness manager (Settings): built-ins are read-only, custom is CRUD ----
// Custom harnesses are workbench configuration (not library): the universal
// plan shape at the harness's own file names — form entry, zero code.
// Changes apply immediately through /harnesses; the registry cache is
// refreshed so Generate/Config see the new list.
function harnessManager() {
  const listBox = h("div", {});
  const reload = async (force) => {
    listBox.replaceChildren(loading("harness registry"));
    try {
      const specs = await harnessList(force);
      listBox.replaceChildren(...specs.map((spec) => harnessRow(spec, reload)));
    } catch (e) { listBox.replaceChildren(errBox(e.message)); }
  };
  reload(false);

  const nameIn = h("input", { type: "text", placeholder: "My Tool" });
  const idIn = h("input", { type: "text",
    placeholder: "id (optional — derived from name)" });
  const rulesIn = h("input", { type: "text",
    placeholder: "rules file (default <ID>.MD)" });
  const skillsIn = h("input", { type: "text",
    placeholder: "skills dir (default .agents/skills)" });
  const mcpIn = h("input", { type: "text", placeholder: "mcp file (default mcp.json)" });
  const addBtn = h("button", {}, "Add custom harness");
  addBtn.onclick = async () => {
    addBtn.disabled = true;
    try {
      const rec = await api("/harnesses", {
        method: "POST",
        body: {
          name: nameIn.value.trim(), id: idIn.value.trim(),
          rules_file: rulesIn.value.trim(), skills_dir: skillsIn.value.trim(),
          mcp_file: mcpIn.value.trim(),
        },
      });
      banner("harness added: " + rec.id, "ok");
      for (const el of [nameIn, idIn, rulesIn, skillsIn, mcpIn]) el.value = "";
      await reload(true);
    } catch (e) { banner(e.message); }
    finally { addBtn.disabled = false; }
  };

  return h("div", { class: "card" },
    h("h3", {}, "Harnesses"),
    h("p", { class: "muted" },
      "The harness registry: built-ins are fixed; custom harnesses use the "
      + "universal plan shape at your own file names. Changes apply "
      + "immediately — no Save needed."),
    listBox,
    h("details", {},
      h("summary", {}, "Add custom harness"),
      h("div", { class: "f" }, nameIn),
      h("div", { class: "f" }, idIn),
      h("div", { class: "f" }, rulesIn),
      h("div", { class: "f" }, skillsIn),
      h("div", { class: "f" }, mcpIn),
      h("div", { class: "btnrow" }, addBtn)));
}

function harnessRow(spec, reload) {
  const row = h("div", { class: "hrow" });
  if (spec.kind === "builtin") {
    row.append(
      h("strong", {}, spec.name || spec.id), " ",
      h("span", { class: "pidmono" }, spec.id), " ",
      h("span", { class: "chip dim" }, "built-in"));
    return row;
  }
  const cfg = spec.config || {};
  const drawView = () => row.replaceChildren(
    h("strong", {}, spec.name || spec.id), " ",
    h("span", { class: "pidmono" }, spec.id), " ",
    h("span", { class: "chip amber" }, "custom"), " ",
    h("button", { class: "ghost", onclick: drawEdit }, "edit"),
    h("button", { class: "ghost", onclick: drawDelete }, "delete"));
  const drawEdit = () => {
    const nameIn = h("input", { type: "text", value: spec.name || "" });
    const rulesIn = h("input", { type: "text", value: cfg.rules_file || "",
      placeholder: "rules file" });
    const skillsIn = h("input", { type: "text", value: cfg.skills_dir || "",
      placeholder: "skills dir" });
    const mcpIn = h("input", { type: "text", value: cfg.mcp_file || "",
      placeholder: "mcp file" });
    const saveBtn = h("button", {}, "save");
    saveBtn.onclick = async () => {
      saveBtn.disabled = true;
      try {
        await api("/harnesses/" + encodeURIComponent(spec.id), {
          method: "POST",
          body: {
            name: nameIn.value.trim(), rules_file: rulesIn.value.trim(),
            skills_dir: skillsIn.value.trim(), mcp_file: mcpIn.value.trim(),
          },
        });
        banner("harness updated: " + spec.id, "ok");
        await reload(true);
      } catch (e) { banner(e.message); }
      finally { saveBtn.disabled = false; }
    };
    row.replaceChildren(
      h("div", { class: "f", style: "width: 100%" }, "name ", nameIn),
      h("div", { class: "f", style: "width: 100%" }, "rules file ", rulesIn),
      h("div", { class: "f", style: "width: 100%" }, "skills dir ", skillsIn),
      h("div", { class: "f", style: "width: 100%" }, "mcp file ", mcpIn),
      h("div", { class: "btnrow" }, saveBtn,
        h("button", { class: "ghost", onclick: drawView }, "cancel")));
  };
  const drawDelete = () => row.replaceChildren(confirmRow(
    "Delete custom harness '" + spec.id + "'? Projects targeting it will "
    + "fail to generate until it's re-added.",
    "yes, delete", async () => {
      try {
        await api("/harnesses/" + encodeURIComponent(spec.id),
          { method: "DELETE" });
        banner("harness deleted: " + spec.id, "ok");
        await reload(true);
      } catch (e) { banner(e.message); }
    }));
  drawView();
  return row;
}

function settingsTab() {
  const srcNote = h("span", { class: "muted" }, "saving from the form");
  const syncNote = () => srcNote.textContent = rawDirty
    ? "saving raw JSON (form edits ignored)" : "saving from the form";

  const in0 = {}; // dotted key -> element
  let rawDirty = false; // true once the raw JSON box is edited
  const reg = (k, el) => {
    in0[k] = el;
    // editing any form field re-asserts the form as the source of truth,
    // so a later raw-JSON edit can't silently shadow it
    el.addEventListener("input", () => { rawDirty = false; syncNote(); });
    el.addEventListener("change", () => { rawDirty = false; syncNote(); });
    return el;
  };
  const input = (type = "text", ph = "") => {
    const el = h("input", { type });
    if (ph) el.placeholder = ph;
    return el;
  };
  const field = (label, k, el, hint) =>
    h("label", { class: "f" }, label + " ", reg(k, el),
      hint ? h("span", { class: "hint" }, hint) : null);
  const num = (k, label, hint) => field(label, k, input("number"), hint);

  const raw = h("textarea", { rows: "12", "aria-label": "settings raw JSON" });
  raw.addEventListener("input", () => { rawDirty = true; syncNote(); });

  // OAuth App registration reminder — Authorize uses the device flow, so
  // the enabling checkbox is the critical item; the callback URL only
  // matters for the legacy web flow (kept for compatibility).
  const ghNote = h("div", { class: "ghnote" });
  const refreshGhNote = () => {
    const p = Number(in0["oauth.port"] && in0["oauth.port"].value) || 8742;
    ghNote.replaceChildren(
      h("div", {}, "OAuth App reminder — github.com → Settings → Developer settings → OAuth Apps → your app:"),
      h("div", {}, "· Device Flow: ", h("b", {}, "must be enabled"),
        " — scroll to Device Flow, check 'Enable Device Flow', Save. Authorize uses it."),
      h("div", {}, "· scope: repo — then paste the Client ID above"),
      h("div", { class: "hint" },
        "· legacy web flow only (not used by Authorize): callback URL "
        + "http://127.0.0.1:" + p + "/oauth/callback must match exactly; "
        + "the device flow needs no callback URL"),
    );
  };
  // Default owner — a dropdown of discovered identities (your login and
  // your orgs). A saved value that discovery did not return (discovery
  // failed, or the owner was set earlier) stays selectable and pinned
  // first, so the field never loses a valid owner.
  const ownerSel = h("select", {
    "aria-label": "default owner",
    title: "run Discover GitHub identity to fill this dropdown",
  });
  const refreshOwnerSel = (owners) => {
    const cur = ownerSel.value;
    ownerSel.replaceChildren();
    const list = (owners || []).filter(Boolean);
    if (cur && !list.includes(cur)) list.unshift(cur);
    for (const o of list) ownerSel.append(h("option", { value: o }, o));
    if (!list.length) {
      ownerSel.append(h("option", { value: "" }, "— none set —"));
    } else if ([...ownerSel.options].some((o) => o.value === cur)) {
      ownerSel.value = cur;
    } else {
      ownerSel.selectedIndex = 0; // first discovered owner — kept on Save
    }
  };
  refreshOwnerSel([]); // "— none set —" until settings/discovery fill it

  // GitHub identity discovery — needs a token; the discovered identities
  // (login + orgs) become the options of the Default owner dropdown in
  // the same row as this button.
  const identBox = h("div", {});
  const identBtn = h("button", {
    type: "button", class: "ghost",
    title: "GET /user + /user/orgs with the stored token (read-only)",
  }, "Discover GitHub identity");
  identBtn.onclick = async () => {
    identBtn.disabled = true;
    identBox.replaceChildren(h("span", { class: "muted" }, "discovering…"));
    try {
      const r = await api("/github/identity");
      const owners = [r.login].concat(r.orgs || []).filter(Boolean);
      refreshOwnerSel(owners);
      identBox.replaceChildren(
        h("p", { class: "muted", style: "margin:8px 0 6px" },
          "signed in as ", h("b", {}, r.login || "?"),
          r.name && r.name !== r.login ? " (" + r.name + ")" : "",
          " — the identities are now in the Default owner dropdown above; "
          + "pick one and press Save:"),
      );
    } catch (e) {
      identBox.replaceChildren(errBox(e.message));
    } finally {
      identBtn.disabled = false;
    }
  };

  // Token status. The token lives in a file under the app data dir — an
  // internal detail: Authorize writes it, Deauthorise removes it, and the
  // user never has to know its name or path. Status never shows the token
  // itself. It also drives the Authorize/Deauthorise button below:
  // present -> Deauthorise.
  const tokStatus = h("div", { class: "hint" });
  const refreshTok = () => {
    api("/github/token").then((r) => {
      tokStatus.replaceChildren(r.present
        ? h("span", {}, "✓ token present — installed by Authorize, "
            + "removed by Deauthorise")
        : h("span", { class: "dangerhint" },
            "✗ no token yet — click Authorize GitHub to install one"));
      setAuthMode(r.present ? "deauth" : "auth");
    }).catch((e) => tokStatus.replaceChildren(errBox(e.message)));
  };

  // GitHub authorize — device flow (GitHub's documented flow for desktop
  // apps): needs only the client_id (no secret), no redirect URI, no
  // loopback listener. The user enters a short code on github.com while
  // this page polls; the backend writes the token file on success.
  const devBox = h("div", { class: "hint" });
  let devTimer = null;
  let devGen = 0;
  const devStop = () => {
    devGen += 1;
    if (devTimer) { clearTimeout(devTimer); devTimer = null; }
  };
  const authBtn = h("button", {
    type: "button", class: "ghost",
    title: "device flow — enter a code on github.com; no client secret needed",
  }, "Authorize GitHub");
  authBtn.onclick = async () => {
    devStop();
    const gen = devGen;
    authBtn.disabled = true;
    try {
      const r = await api("/oauth/device", { method: "POST" });
      if (gen !== devGen) return;  // a newer attempt owns the UI now
      const uri = r.verification_uri || "https://github.com/login/device";
      const openUri = r.verification_uri_complete || uri;
      const code = r.user_code || "";
      const status = h("div", { class: "hint" });
      // Opening the page: webviews block window.open, and a silent null
      // return made the old button do nothing at all. Ask the backend —
      // it runs on the same machine — to hand the URL to the OS default
      // browser instead; window.open stays as the fallback.
      const winOpen = () => {
        let w = null;
        try { w = window.open(openUri, "_blank", "noopener"); }
        catch (e) { /* blocked — the banner covers it */ }
        if (!w) banner("could not open a page — open " + uri
          + " manually and enter the code below");
      };
      const openNow = () => {
        api("/oauth/device-open", { method: "POST", body: { url: openUri } })
          .then((o) => { if (!o.opened) winOpen(); })
          .catch(() => winOpen());
      };
      const openBtn = h("button", { type: "button", class: "ghost" },
        "Open " + uri.replace(/^https?:\/\//, ""));
      openBtn.onclick = openNow;
      // copy-to-clipboard helper. navigator.clipboard needs a secure
      // context, so fall back to execCommand for webviews where it is
      // missing or blocked.
      const copyText = (text, onOk, onNo) => {
        const legacy = () => {
          try {
            const ta = document.createElement("textarea");
            ta.value = text;
            ta.setAttribute("readonly", "");
            ta.style.position = "fixed";
            ta.style.opacity = "0";
            document.body.appendChild(ta);
            ta.select();
            const done = document.execCommand("copy");
            ta.remove();
            if (done) onOk(); else onNo();
          } catch (e) { onNo(); }
        };
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(onOk, legacy);
          } else legacy();
        } catch (e) { legacy(); }
      };
      const copyNote = h("span", { class: "muted" });
      const copyCode = () => copyText(code,
        () => { copyNote.textContent = "copied ✓"; },
        () => { copyNote.textContent = "copy blocked — select the code"; });
      const copyBtn = h("button", {
        type: "button", class: "ghost copybtn",
        title: "copy the code to the clipboard",
        "aria-label": "copy the code",
      });
      copyBtn.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" width="13"'
        + ' height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor"'
        + ' stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        + '<rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>'
        + '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1">'
        + "</path></svg>";
      copyBtn.onclick = copyCode;
      devBox.replaceChildren(
        h("div", {}, "1. approve on ", h("code", {}, uri),
          " — it should open in your browser; if not, use the button"),
        h("div", { class: "inlineform", style: "margin:6px 0" },
          h("span", {}, "2. enter this code:"),
          h("code", { style: "font-size:16px;letter-spacing:2px" }, code),
          copyBtn, copyNote),
        h("div", { class: "btnrow" }, openBtn),
        status,
      );
      // Make the code impossible to miss: a banner at the top of the app
      // plus an automatic clipboard copy — and open the page in the
      // default browser straight away, the way a desktop app should.
      banner("GitHub device code " + code + " — approve at " + uri, "ok");
      copyCode();
      openNow();
      let interval = Number(r.interval) || 5;
      const tick = async () => {
        if (gen !== devGen || !devBox.isConnected) { devStop(); return; }
        let st;
        try {
          st = await api("/oauth/device-poll", { method: "POST" });
        } catch (e) {
          status.replaceChildren(errBox(e.message));
          devStop();
          return;
        }
        if (st.ok) {
          banner("GitHub authorized — token installed ✓", "ok");
          refreshTok();
          devBox.replaceChildren();
          devStop();
          return;
        }
        if (st.interval) interval = st.interval;  // slow_down bumps it
        status.textContent = "waiting for you to approve on github.com "
          + "(checking every " + interval + "s)…";
        devTimer = setTimeout(tick, interval * 1000);
      };
      status.textContent = "waiting for you to approve on github.com "
        + "(checking every " + interval + "s)…";
      devTimer = setTimeout(tick, interval * 1000);
    } catch (e) {
      if (gen === devGen) {
        banner(e.message);
        devBox.replaceChildren(errBox(e.message));
      }
    } finally {
      if (gen === devGen) authBtn.disabled = false;
    }
  };

  // Authorize <-> Deauthorise share one slot; refreshTok picks the mode
  // from the token's presence. Deauthorise removes the token file behind
  // a yes/cancel confirm (reversible: Authorize again any time).
  const authSlot = h("div", { class: "btnrow" }, authBtn);
  const setAuthMode = (mode) => {
    if (mode === "deauth") {
      const deBtn = h("button", {
        type: "button", class: "ghost",
        title: "remove the stored GitHub token — Authorize again any time",
      }, "Deauthorise");
      deBtn.onclick = () => {
        const yes = h("button", {}, "deauthorise");
        const no = h("button", { class: "ghost", "aria-label": "cancel" },
          "cancel");
        yes.onclick = async () => {
          yes.disabled = true;
          try {
            await api("/github/token", { method: "DELETE" });
            identBox.replaceChildren();
            banner("deauthorised — GitHub token removed; "
              + "Authorize again any time", "ok");
            refreshTok();  // status now missing -> slot flips back
          } catch (e) {
            banner(e.message);
            setAuthMode("deauth");  // stay put, re-render the button
          }
        };
        no.onclick = () => setAuthMode("deauth");  // restore the button
        authSlot.replaceChildren(
          h("span", { class: "inlineform" },
            h("span", { class: "muted" }, "remove the stored GitHub token?"),
            yes, no));
      };
      authSlot.replaceChildren(deBtn);
    } else {
      authSlot.replaceChildren(authBtn);
    }
  };

  const gh = h("div", { class: "card" },
    h("h3", {}, "GitHub"),
    field("Client ID", "github.client_id", input("text", "BYO — register a GitHub OAuth App"),
      "OAuth App client id (repo scope). Leave blank to use the shipped default."),
    field("Scope", "github.scope", input("text")),
    tokStatus,
    authSlot,
    devBox,
    h("div", { class: "modelrow" }, "Default owner",
      h("div", { class: "ctl" },
        reg("github.default_owner", ownerSel), identBtn),
      h("span", { class: "hint" },
        "fallback owner when creating/importing a project without one — "
        + "Discover GitHub identity fills this dropdown")),
    identBox,
    ghNote,
  );
  // LLM model selector — dropdown fed live from the provider's /v1/models.
  // A text box stays as a fallback so a model can still be set when the
  // provider is unreachable or lists nothing.
  const modelSel = h("select", { "aria-label": "LLM model" });
  const modelCustom = input("text");
  modelCustom.placeholder = "or type a model id";
  const modelNote = h("span", { class: "hint" });
  const modelRefresh = h("button", {
    type: "button", class: "ghost",
    title: "reload the model list from the provider",
  }, "↻");
  const loadModels = (preselect) => {
    modelNote.replaceChildren(h("span", { class: "muted" }, "loading models…"));
    api("/models").then((r) => {
      const models = r.models || [];
      modelSel.replaceChildren();
      if (!models.length) {
        modelSel.append(h("option", { value: "" }, "— no models found —"));
      } else {
        modelSel.append(h("option", { value: "" }, "— select a model —"));
        for (const mo of models) {
          modelSel.append(h("option", { value: mo.id },
            mo.id + (mo.owned_by ? "  ·  " + mo.owned_by : "")));
        }
      }
      const want = (preselect != null ? preselect : "")
        || modelCustom.value.trim();
      if (want && [...modelSel.options].some((o) => o.value === want)) {
        modelSel.value = want;
      }
      modelNote.replaceChildren(h("span", { class: "muted" },
        models.length
          ? models.length + " model" + (models.length === 1 ? "" : "s")
            + " · " + (r.source || "")
          : "the provider returned no models"));
    }).catch((e) => modelNote.replaceChildren(errBox(e.message)));
  };
  modelRefresh.onclick = () =>
    loadModels(modelCustom.value.trim() || modelSel.value);
  reg("workflow.model", modelSel);
  reg("workflow.model_custom", modelCustom);

  const wf = h("div", { class: "card" },
    h("h3", {}, "Workflow"),
    h("div", { class: "modelrow" }, "LLM model",
      h("div", { class: "ctl" }, modelSel, modelRefresh)),
    h("label", { class: "f" }, "custom id ", modelCustom),
    modelNote,
    field("Inference endpoint", "workflow.infer",
      input("text", "http://127.0.0.1:1234"),
      "OpenAI-compatible provider — llm nodes and the model list read from it"),
  );
  const gw = h("div", { class: "card" },
    h("h3", {}, "OAuth"),
    num("oauth.port", "PKCE loopback port", "legacy web-flow callback port — the device flow (Authorize) does not use it"),
  );
  const adv = h("details", {},
    h("summary", {}, "Advanced — raw JSON"),
    raw);

  const box = h("div", { class: "cards" }, gh,
    h("div", { class: "card" }, wf, gw, adv), harnessManager());

  // keep the reminder in step with the port field and with loaded settings
  in0["oauth.port"].addEventListener("input", refreshGhNote);
  in0["oauth.port"].addEventListener("change", refreshGhNote);
  refreshGhNote();

  // The token file's NAME stays an internal detail: captured from the
  // loaded settings and echoed back on Save, never user-editable.
  let ghTokFile = "github-token";
  const loadNote = h("p", { class: "muted" }, loading("settings"));
  api("/settings").then((s) => {
    loadNote.replaceChildren();
    for (const [k, el] of Object.entries(in0)) {
      const v = k.split(".").reduce((o, p) => (o || {})[p], s);
      if (el.type === "checkbox") el.checked = !!v;
      else if (v != null) el.value = v;
    }
    // the owner dropdown has no options yet, so the loop above could not
    // seed it — rebuild it around the saved value
    const savedOwner = ((s.github || {}).default_owner) || "";
    ghTokFile = (((s.github || {}).token_file) || "").trim() || "github-token";
    ownerSel.replaceChildren(
      h("option", { value: savedOwner }, savedOwner || "— none set —"));
    raw.value = JSON.stringify(s, null, 2);
    rawDirty = false;
    refreshGhNote();
    refreshTok();
    loadModels(((s.workflow || {}).model) || "");
  }).catch((e) => loadNote.replaceChildren(errBox(e.message)));

  const save = h("button", {}, "Save");
  save.onclick = async () => {
    let doc;
    if (rawDirty) {
      try { doc = JSON.parse(raw.value); }
      catch (e) { banner("raw JSON invalid: " + e.message); return; }
    } else {
      doc = {
        github: {
          client_id: in0["github.client_id"].value,
          scope: in0["github.scope"].value || "repo",
          token_file: ghTokFile,
          default_owner: (in0["github.default_owner"].value || "").trim(),
        },
        oauth: { port: Number(in0["oauth.port"].value) || 8742 },
      };
      const custom = (modelCustom.value || "").trim();
      const model = custom || modelSel.value;
      const infer = (in0["workflow.infer"].value || "").trim();
      if (model || infer) {
        doc.workflow = {};
        if (model) doc.workflow.model = model;
        if (infer) doc.workflow.infer = infer;
      }
    }
    save.disabled = true;
    try {
      await api("/settings", { method: "POST", body: doc });
      banner("saved", "ok");
      rawDirty = false;
      syncNote();
    } catch (e) { banner(e.message); }
    finally { save.disabled = false; }
  };

  return h("div", {}, loadNote, box,
    h("div", { class: "btnrow", style: "margin-top: 10px" }, save, srcNote));
}

function mount(el) {
  root = el;
  root.classList.add("siwb");
  style();
  render();
}

// Kiro Crew host: the host injects React before import and renders this
// default export; it mounts the vanilla app into its own container div.
export default function WorkbenchApp() {
  const React = window.__kirocrew_modules && window.__kirocrew_modules.react;
  if (!React) return null; // non-host context: dev auto-mount below handles it
  return React.createElement("div", {
    ref: (node) => {
      if (node && !node.dataset.siMounted) {
        node.dataset.siMounted = "1";
        mount(node);
      }
    },
    style: { height: "100%", overflow: "hidden" },
  });
}

// Local dev (dev.html): mount into #app (or body) on load.
if (!window.__kirocrew_modules) {
  let el = document.getElementById("app");
  if (!el) { el = document.createElement("div"); el.id = "app"; document.body.append(el); }
  mount(el);
}
