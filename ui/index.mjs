// SI Workbench — v0.1 tab shell (WS1 1a). Plain DOM, zero dependencies.
// Kiro Crew page bundle: the host injects React/lucide-react on
// window.__kirocrew_modules before import and renders the default-exported
// component. The component mounts this vanilla app into its own container.
// Talks to the backend only through the gateway proxy
// (/apps/si-crewapp-workbench/api/*) — no CORS, no direct ports.
// For local dev (dev.html), set window.SI_WORKBENCH_API before load.
const API = window.SI_WORKBENCH_API || "/apps/si-crewapp-workbench/api";
let savedProjMode = "grid";
try { savedProjMode = localStorage.getItem("siwb-proj-mode") === "table" ? "table" : "grid"; } catch {}
let savedForemanOpen = true; // the panel starts open until the user says otherwise
try { savedForemanOpen = localStorage.getItem("siwb-foreman-open") !== "0"; } catch {}
let savedRadarOpen = true; // the Issue Radar box starts open until folded away
try { savedRadarOpen = localStorage.getItem("siwb-radar-open") !== "0"; } catch {}
let savedWizOpen = true; // the Stable importer card starts open until folded away
try { savedWizOpen = localStorage.getItem("siwb-wiz-open") !== "0"; } catch {}
let savedCloneOpen = true; // the GitHub clone importer card starts open until folded away
try { savedCloneOpen = localStorage.getItem("siwb-clone-open") !== "0"; } catch {}
let savedResultsOpen = true; // the import-results card starts open until folded away
try { savedResultsOpen = localStorage.getItem("siwb-results-open") !== "0"; } catch {}
let savedStableProjectsOpen = true; // the Stable projects list starts open until folded away
try { savedStableProjectsOpen = localStorage.getItem("siwb-stable-projects-open") !== "0"; } catch {}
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
  // channel: "stable" opens on the Issue Radar project importer; the
  // "experimental" channel holds every pre-existing feature (projects,
  // library) and only exists when settings.experimental is on.
  tab: "stable", experimental: false,
  expSub: "projects",           // experimental sub-tab: "projects" | "library"
  wiz: null,                     // the stable importer wizard's state
  cwiz: null,                    // the GitHub clone importer wizard's state
  project: null,                 // experimental console: open project id
  stableProject: null,           // stable channel: open project id (the
                                 // stable project view — not the console)
  setup: null,                   // app-setup facts (checkSetup): null =
                                 // unchecked/unknown -> no banner; else
                                 // {ghClientId, ghToken, llmModel, ok}
  libtab: "items",              // library sub-tab: "items" | "loadouts"
  projForm: null,            // null | "new" | "import" — form sub-view
  projMode: savedProjMode,   // "grid" | "table" — persisted in localStorage
  projFilter: "all", projSort: "updated", projQuery: "",
  foremanOpen: savedForemanOpen, // docked side panel — persisted in localStorage
  radarOpen: savedRadarOpen,   // Issue Radar box fold state — persisted in localStorage
  wizOpen: savedWizOpen,       // Stable importer card fold state — persisted in localStorage
  cloneOpen: savedCloneOpen,   // GitHub clone importer card fold state — persisted in localStorage
  resultsOpen: savedResultsOpen, // import-results card fold state — persisted in localStorage
  stableProjectsOpen: savedStableProjectsOpen, // Stable projects list fold state — persisted in localStorage
  stableSel: {},                // Stable projects list: pid -> ticked for deregistration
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

/**
 * The persistent app-setup banner: a strip under the topbar while the app
 * is NOT set up — GitHub OAuth missing (no Client ID in settings, and/or
 * no token installed) and/or no LLM model selected (Settings → AI Agent
 * Endpoint Settings).
 * Facts live in state.setup (checkSetup); the strip names what is missing
 * and offers one action, Open Settings. Not dismissible: it is the app
 * saying "you are not set up yet", and it dies the moment the checks are
 * green. Re-checked on boot, after a settings save, and when the GitHub
 * token is installed or removed.
 */
function setupBannerEl() {
  const s = state.setup;
  if (!s || s.ok) return null;
  const items = [];
  if (!s.ghClientId) {
    items.push("GitHub OAuth — no Client ID set (Settings → GitHub)");
  } else if (!s.ghToken) {
    items.push("GitHub OAuth — no token yet; click Authorize GitHub "
      + "(Settings → GitHub)");
  }
  if (!s.llmModel) {
    items.push("LLM — no model selected "
      + "(Settings → AI Agent Endpoint Settings)");
  }
  return h("div", { class: "setupbar", role: "alert" },
    h("span", {}, h("b", {}, "App not set up: "), items.join(" · ")),
    h("button", {
      class: "ghost",
      title: "open Settings and fix this",
      onclick: () => {
        // already there? do nothing — render() would rebuild the
        // settings form and lose unsaved edits
        if (state.tab === "settings") return;
        state.tab = "settings"; state.project = null;
        state.stableProject = null; state.projForm = null;
        render();
      },
    }, "Open Settings"));
}

/** Insert/replace/remove the setup banner under the topbar. DOM surgery,
 *  never a full re-render: the user may be mid-edit in the Settings form,
 *  and render() would rebuild it from the SAVED settings. */
function syncSetupBanner() {
  if (!root) return;
  const old = root.querySelector(":scope > .setupbar");
  const el = setupBannerEl();
  if (!el) { if (old) old.remove(); return; }
  if (old) { old.replaceWith(el); return; }
  const ws = root.querySelector(":scope > .workspace");
  if (ws) root.insertBefore(el, ws); else root.append(el);
}

/**
 * The app-setup check. GitHub OAuth needs a Client ID in settings AND an
 * authorised token (both the web and device flows 400 without one); the
 * workflow engine and the foreman need an LLM model (Settings → AI Agent
 * Endpoint Settings). Fetched into state.setup on boot / settings save /
 * authorize / deauthorise; syncSetupBanner shows what is missing.
 * Fail-open: unreadable settings (backend down, not booted yet) is NOT
 * the same as an unconfigured app — no banner.
 */
function checkSetup() {
  return Promise.all([
    api("/settings").catch(() => null),
    api("/github/token").catch(() => null),
  ]).then(([s, tok]) => {
    if (!s) { state.setup = null; syncSetupBanner(); return; }
    const gh = s.github || {};
    const wf = s.workflow || {};
    const ghClientId = String(gh.client_id || "").trim() !== "";
    const ghToken = !!(tok && tok.present);
    const llmModel = String(wf.model || "").trim() !== ""
      || String(wf.model_custom || "").trim() !== "";
    state.setup = {
      ghClientId, ghToken, llmModel,
      ok: ghClientId && ghToken && llmModel,
    };
    syncSetupBanner();
  }).catch(() => {}); // the setup check must never break the app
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
  // SI console theme (WS3) — a dense ink-navy project console. Flat
  // surfaces, hairline borders, status pills, brass accent; scoped .siwb
  // so it never collides with the host's own CSS.
  s.textContent = `
    /* --- design tokens ------------------------------------------------- */
    .siwb {
      --ink: #0E1420;
      --panel: #131A2A;
      --panel2: #0D1322;
      --line: #243049;
      --line2: #1B2436;
      --text: #DDE5F2;
      --muted: #7C8AA5;
      --ok: #3FB950;
      --attn: #D29922;
      --bad: #F85149;
      --brass: #D4A24E;
      --mono: ui-monospace, "Cascadia Code", Consolas, "Liberation Mono", monospace;
      height: 100%;
      box-sizing: border-box;
      display: flex; flex-direction: column;
      background: var(--ink);
      color: var(--text);
      font: 13px/1.5 system-ui, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      overflow: hidden;
    }
    .siwb *, .siwb *::before, .siwb *::after { box-sizing: border-box; }

    /* --- shell: topbar + workspace (body column + foreman dock) -------- */
    .siwb .topbar {
      display: flex; gap: 6px; align-items: center; flex-wrap: wrap;
      padding: 7px 14px; flex: 0 0 auto;
      background: var(--panel); border-bottom: 1px solid var(--line);
    }
    .siwb .logo {
      font-weight: 700; font-size: 14px; letter-spacing: .05em;
      color: var(--brass); margin-right: 10px; white-space: nowrap;
    }
    .siwb .topbar nav { display: inline-flex; gap: 2px; }
    .siwb .tab {
      background: none; border: 1px solid transparent; color: var(--muted);
      padding: 4px 12px; cursor: pointer; border-radius: 6px; font-size: 12.5px;
      font-weight: 600;
    }
    .siwb .tab:hover { color: var(--text); background: rgba(255,255,255,.05); }
    .siwb .tab.on {
      color: #E5C489; background: rgba(212,162,78,.13);
      border-color: rgba(212,162,78,.4);
    }
    .siwb .workspace { flex: 1 1 auto; display: flex; min-height: 0; }
    .siwb .maincol {
      flex: 1 1 auto; min-width: 0; overflow-y: auto; overscroll-behavior: contain;
      padding: 12px 16px 24px;
    }
    .siwb .foreman-toggle { margin-left: auto; white-space: nowrap; }
    .siwb .subbar {
      display: flex; gap: 6px; align-items: center; margin-bottom: 12px;
      flex-wrap: wrap;
    }
    .siwb .pid {
      margin-left: auto; color: var(--muted); font-size: 11.5px;
      font-family: var(--mono);
    }

    /* --- cards & sections ----------------------------------------------- */
    .siwb .card {
      background: var(--panel); border: 1px solid var(--line);
      border-radius: 10px; padding: 12px 14px; margin: 0 0 10px;
    }
    .siwb .card:hover { border-color: #2C3A57; }
    .siwb .cards { display: flex; gap: 10px; flex-wrap: wrap; }
    .siwb .cards .card { flex: 1 1 320px; margin: 0; }
    .siwb .card h3 {
      margin: 0 0 8px; font-size: 11px; font-weight: 700;
      letter-spacing: .1em; text-transform: uppercase; color: #A9B6CE;
    }
    .siwb .card h4 {
      margin: 12px 0 5px; font-size: 10.5px; font-weight: 700;
      letter-spacing: .1em; text-transform: uppercase; color: var(--muted);
    }
    .siwb .card.dangercard { border-color: rgba(248,81,73,.35); }
    .siwb .card h3.danger-h { color: var(--bad); }
    .siwb .muted { color: var(--muted); }
    .siwb .hint { display: block; color: #5E6C87; font-size: 11px; margin: 3px 0 0; }
    .siwb .empty {
      border: 1px dashed var(--line); border-radius: 8px;
      padding: 8px 12px; color: var(--muted); font-size: 12px; margin: 6px 0;
    }
    .siwb .errbox {
      background: rgba(248,81,73,.08); border: 1px solid rgba(248,81,73,.4);
      color: #F0A9A5; border-radius: 8px; padding: 8px 12px; font-size: 12.5px;
      margin: 6px 0;
    }
    .siwb .hero { padding: 22px; }
    .siwb .hero h3 { font-size: 13px; }
    .siwb .hero p { max-width: 62ch; font-size: 13px; }
    .siwb .formcard { max-width: 780px; }
    .siwb .spin {
      display: inline-block; width: 11px; height: 11px; margin-right: 7px;
      border: 2px solid var(--line); border-top-color: var(--brass);
      border-radius: 50%; vertical-align: -1px;
      animation: siwb-spin .8s linear infinite;
    }
    @keyframes siwb-spin { to { transform: rotate(360deg); } }

    /* --- buttons (flat) -------------------------------------------------- */
    .siwb button {
      background: rgba(212,162,78,.13);
      border: 1px solid rgba(212,162,78,.5);
      color: #E5C489; font-weight: 600; font-size: 12.5px;
      border-radius: 6px; padding: 5px 12px; cursor: pointer;
    }
    .siwb button:hover { background: rgba(212,162,78,.22); border-color: rgba(212,162,78,.7); }
    .siwb button:active { background: rgba(212,162,78,.3); }
    .siwb button:disabled { opacity: .45; cursor: not-allowed; }
    .siwb button.ghost {
      background: none; border: 1px solid var(--line); color: var(--muted);
      font-weight: 600;
    }
    .siwb button.ghost:hover { color: var(--text); border-color: #35466A; background: rgba(255,255,255,.03); }
    .siwb button.danger {
      background: none; border: 1px solid rgba(248,81,73,.55); color: #F0A9A5;
      font-weight: 600;
    }
    .siwb button.danger:hover { border-color: rgba(248,81,73,.85); background: rgba(248,81,73,.12); }
    .siwb button.copybtn { padding: 4px 7px; line-height: 0; }
    .siwb button.copybtn svg { vertical-align: -2px; }
    .siwb button.pinbtn {
      background: none; border: none; color: #55627C;
      font-size: 15px; padding: 0 2px; line-height: 1.2; flex: 0 0 auto;
    }
    .siwb button.pinbtn:hover { color: var(--attn); background: none; }
    .siwb button.pinbtn.on { color: var(--brass); }
    .siwb button:focus-visible, .siwb .tab:focus-visible,
    .siwb summary:focus-visible, .siwb .grip:focus-visible {
      outline: 2px solid rgba(212,162,78,.75); outline-offset: 2px;
    }
    .siwb tr:focus-visible { outline: 2px solid rgba(212,162,78,.6); outline-offset: -2px; }
    .siwb .btnrow { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; margin: 8px 0 2px; }
    .siwb .inlineform { display: inline-flex; gap: 6px; align-items: center; flex-wrap: wrap; }
    .siwb .inlineform input[type=text] { width: 130px; margin: 0; padding: 4px 8px; }
    /* the clone destination path input: 35% wider than the inline
       default (130px -> 176px); later rule wins at equal specificity */
    .siwb .inlineform input.clonedest { width: 176px; }
    .siwb .dangerhint { color: #F0A9A5; font-size: 12px; margin: 8px 0 4px; }

    /* --- forms & inputs --------------------------------------------------- */
    .siwb label.f { display: block; margin: 7px 0; color: var(--muted); font-size: 12px; }
    .siwb input[type=text], .siwb input[type=number] {
      width: 100%; background: var(--panel2); color: var(--text);
      border: 1px solid var(--line); border-radius: 6px;
      padding: 6px 8px; margin-top: 3px; font: 13px system-ui, sans-serif;
    }
    .siwb input[type=text]:focus, .siwb input[type=number]:focus,
    .siwb select:focus, .siwb textarea:focus {
      border-color: rgba(212,162,78,.6); outline: none;
    }
    .siwb select {
      background: var(--panel2); color: var(--text);
      border: 1px solid var(--line); border-radius: 6px;
      padding: 5px 8px; font: 13px system-ui, sans-serif;
      /* a select's intrinsic width follows its LONGEST option; cap it so
         one long option can never blow out a grid card */
      max-width: 100%; min-width: 0;
    }
    .siwb select option { background: var(--panel); color: var(--text); }
    .siwb label.f select { margin-top: 3px; }
    .siwb textarea {
      width: 100%; background: var(--panel2); color: var(--text);
      border: 1px solid var(--line); border-radius: 6px; padding: 7px 8px;
      font: 12px var(--mono);
    }
    .siwb input[type=checkbox] { accent-color: var(--brass); width: 14px; height: 14px; }
    .siwb .modelrow { display: block; margin: 8px 0; color: var(--muted); font-size: 12px; }
    .siwb .modelrow .ctl { display: flex; gap: 6px; align-items: center; margin-top: 4px; }
    .siwb .modelrow .ctl select { flex: 1 1 auto; width: auto; min-width: 0; }
    .siwb .modelrow .ctl button { flex: 0 0 auto; }
    .siwb pre {
      background: var(--panel2); border: 1px solid var(--line2);
      padding: 9px; border-radius: 8px; overflow: auto; max-height: 400px;
      font: 12px var(--mono);
    }
    .siwb code {
      font-family: var(--mono); font-size: 11.5px;
      background: var(--panel2); border: 1px solid var(--line2);
      border-radius: 5px; padding: 1px 5px; word-break: break-all;
    }
    .siwb a { color: #9DB4D8; text-decoration: none; }
    .siwb a:hover { color: var(--brass); text-decoration: underline; }

    /* --- tables ----------------------------------------------------------- */
    .siwb table { width: 100%; border-collapse: collapse; }
    .siwb th, .siwb td {
      text-align: left; padding: 5px 8px; border-bottom: 1px solid var(--line2);
      font-size: 12.5px;
    }
    .siwb th {
      color: var(--muted); font-weight: 700; font-size: 10px;
      letter-spacing: .1em; text-transform: uppercase;
    }
    .siwb tr.click { cursor: pointer; }
    .siwb tr.click:hover td { background: rgba(255,255,255,.03); }
    /* a project row that is not fully set up (GitHub off, or radar/crew
       missing) — the WHOLE row reads red, not just the chips */
    .siwb tr.bad td { background: rgba(248,81,73,.08); }
    .siwb tr.bad:hover td { background: rgba(248,81,73,.14); }
    .siwb .tblwrap { overflow-x: auto; }
    .siwb .hrow {
      display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
      padding: 6px 0; border-bottom: 1px solid var(--line2); font-size: 12.5px;
    }
    .siwb .hrow:last-child { border-bottom: none; }
    .siwb details { margin-top: 10px; }
    .siwb summary {
      cursor: pointer; color: var(--muted); font-size: 11px; font-weight: 700;
      letter-spacing: .1em; text-transform: uppercase;
    }
    .siwb summary:hover { color: var(--text); }

    /* --- status chips & step colors -------------------------------------- */
    .siwb .chip {
      display: inline-flex; align-items: center; gap: 4px;
      padding: 1px 8px; border-radius: 999px; margin: 1px;
      font-size: 11px; font-weight: 600; white-space: nowrap;
    }
    .siwb .chip.green { color: var(--ok); background: rgba(63,185,80,.09); border: 1px solid rgba(63,185,80,.4); }
    .siwb .chip.amber { color: var(--attn); background: rgba(210,153,34,.09); border: 1px solid rgba(210,153,34,.4); }
    .siwb .chip.red { color: var(--bad); background: rgba(248,81,73,.09); border: 1px solid rgba(248,81,73,.4); }
    .siwb .chip.dim { color: var(--muted); background: rgba(124,138,165,.08); border: 1px solid rgba(124,138,165,.3); }
    .siwb .st-done { color: var(--ok); }
    .siwb .st-failed { color: var(--bad); }
    .siwb .st-needs-run { color: var(--attn); }
    .siwb .st-running { color: var(--brass); }
    .siwb .st-waiting, .siwb .st-waiting-approval { color: var(--attn); }
    .siwb .st-pending, .siwb .st-disabled { color: var(--muted); }

    /* --- setup pipeline: vertical stepper -------------------------------- */
    .siwb .pipeline { display: flex; flex-direction: column; margin: 2px 0 4px; }
    .siwb .pstep {
      position: relative; display: flex; gap: 10px; align-items: flex-start;
      padding: 7px 2px 7px 16px; border-left: 2px solid var(--line2);
    }
    .siwb .pstep:last-child { padding-bottom: 2px; }
    .siwb .pdot {
      position: absolute; left: -7px; top: 11px; width: 12px; height: 12px;
      border-radius: 50%; border: 2px solid #55627C; background: var(--ink);
    }
    .siwb .pstep.st-done { border-left-color: rgba(63,185,80,.45); }
    .siwb .pstep.st-done .pdot { border-color: var(--ok); background: rgba(63,185,80,.25); }
    .siwb .pstep.st-failed { border-left-color: rgba(248,81,73,.45); }
    .siwb .pstep.st-failed .pdot { border-color: var(--bad); background: rgba(248,81,73,.25); }
    .siwb .pstep.st-needs-run { border-left-color: rgba(210,153,34,.4); }
    .siwb .pstep.st-needs-run .pdot { border-color: var(--attn); background: rgba(210,153,34,.2); }
    .siwb .pstep.st-disabled, .siwb .pstep.st-pending { border-left-color: var(--line2); }
    .siwb .prow { display: flex; gap: 7px; align-items: center; flex-wrap: wrap; }
    .siwb .pnum { color: #55627C; font-size: 11px; min-width: 13px; font-family: var(--mono); }
    .siwb .pname { color: var(--text); font-weight: 600; font-size: 12.5px; }
    .siwb .pidmono { color: var(--muted); font-size: 11px; font-family: var(--mono); }
    .siwb .pnote { color: var(--muted); font-size: 12px; margin-top: 3px; }
    .siwb .pacts { margin: 0 0 0 auto; align-self: center; }
    .siwb .pfacts {
      margin: 5px 0 2px 20px; padding: 2px 0 2px 10px;
      border-left: 2px solid var(--line2); min-width: 0;
    }
    .siwb .pfacts .kv { font-size: 12px; padding: 1.5px 0; }
    .siwb .pfacts .kv .k { min-width: 72px; }
    .siwb .pfacts.err { color: var(--bad); font-size: 12px; }

    /* --- project console (WS3): sticky header, dense grid, drawers ------- */
    .siwb .chead {
      position: sticky; top: 0; z-index: 20;
      display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
      padding: 6px 0 8px; margin-bottom: 10px;
      background: var(--ink); border-bottom: 1px solid var(--line);
    }
    .siwb .cname { margin: 0; font-size: 16px; font-weight: 700; }
    .siwb .cpills { display: inline-flex; gap: 4px; flex-wrap: wrap; align-items: center; margin-left: auto; }
    .siwb .cgrid {
      display: grid; grid-template-columns: repeat(auto-fit, minmax(330px, 1fr));
      gap: 10px; align-items: start;
    }
    .siwb .cgrid > * { min-width: 0; }
    .siwb .kv {
      display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap;
      padding: 2.5px 0; font-size: 12.5px;
    }
    .siwb .kv .k {
      color: var(--muted); min-width: 84px; flex: 0 0 auto;
      font-size: 10.5px; text-transform: uppercase; letter-spacing: .07em;
    }
    .siwb .kv .v { min-width: 0; word-break: break-word; }
    .siwb .drawer {
      border: 1px solid var(--line); border-radius: 10px;
      background: var(--panel); margin: 10px 0 0;
    }
    .siwb .drawer > summary {
      padding: 9px 14px; font-size: 11px; color: var(--muted);
      letter-spacing: .1em;
    }
    .siwb .drawer > summary:hover { color: #E5C489; }
    .siwb .drawer[open] > summary { border-bottom: 1px solid var(--line2); }
    .siwb .drawerbody { padding: 8px 14px 12px; }
    /* collapsible cards: the summary is the card header, so the fold needs
       no re-render — native <details>, state persisted by JS. Shared by the
       console Issue Radar box and the Stable importer cards. */
    .siwb .card.foldcard { padding: 10px 14px; }
    .siwb .card.foldcard > summary {
      display: flex; align-items: center; gap: 8px; margin: 0;
      font-size: 11px; font-weight: 700; letter-spacing: .1em;
      text-transform: uppercase; color: #A9B6CE; list-style: none;
    }
    .siwb .card.foldcard > summary::-webkit-details-marker { display: none; }
    .siwb .card.foldcard > summary:hover { color: var(--text); }
    .siwb .card.foldcard > summary .tri { color: var(--muted); font-size: 10px; }
    .siwb .card.foldcard > summary .tri::after { content: "▸"; }
    .siwb .card.foldcard[open] > summary .tri::after { content: "▾"; }
    .siwb .card.foldcard[open] > summary {
      margin-bottom: 9px; padding-bottom: 8px;
      border-bottom: 1px solid var(--line2);
    }
    .siwb .eco {
      border: 1px solid var(--line2); border-radius: 8px;
      padding: 7px 10px; margin: 6px 0;
    }
    .siwb .eco .eh { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
    .siwb .eco ul {
      margin: 4px 0 0; padding-left: 16px; font-size: 11.5px;
      color: var(--muted); font-family: var(--mono);
      max-height: 120px; overflow-y: auto;
    }

    /* --- banners ----------------------------------------------------------- */
    .siwb .banner {
      display: flex; align-items: center; justify-content: space-between;
      gap: 8px; padding: 8px 12px; border-radius: 8px; margin-bottom: 10px;
      font-size: 12.5px; animation: siwb-fade-up .25s ease both;
    }
    @keyframes siwb-fade-up {
      from { opacity: 0; transform: translateY(6px); }
      to { opacity: 1; transform: translateY(0); }
    }
    .siwb .banner.ok { background: rgba(63,185,80,.09); border: 1px solid rgba(63,185,80,.45); color: #7DC983; }
    .siwb .banner.warn { background: rgba(210,153,34,.09); border: 1px solid rgba(210,153,34,.45); color: #DFB45B; }
    .siwb .banner.error { background: rgba(248,81,73,.09); border: 1px solid rgba(248,81,73,.45); color: #F0A9A5; }
    .siwb .banner .x {
      background: none; border: none; color: inherit; font-size: 14px;
      padding: 0 0 0 10px; margin: 0; cursor: pointer; font-weight: 400;
    }
    /* the persistent app-setup banner: a strip under the topbar while
       GitHub OAuth / an LLM model is missing (see checkSetup) */
    .siwb .setupbar {
      display: flex; align-items: center; justify-content: space-between;
      gap: 10px; padding: 8px 14px; flex: 0 0 auto;
      background: rgba(210,153,34,.09);
      border-bottom: 1px solid rgba(210,153,34,.45);
      color: #DFB45B; font-size: 12.5px;
      animation: siwb-fade-up .25s ease both;
    }
    .siwb .setupbar button { flex: 0 0 auto; }

    /* --- projects tab: toolbar, card grid, sections ---------------------- */
    .siwb .projbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 2px 0 12px; }
    .siwb .projtitle { margin: 0; font-size: 16px; font-weight: 700; color: var(--text); }
    .siwb .projcount { color: var(--muted); font-size: 12px; }
    .siwb .projactions { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; margin-left: auto; }
    .siwb input.projsearch { width: 170px; margin: 0; padding: 5px 9px; font-size: 12px; }
    .siwb .projfilters { display: inline-flex; gap: 4px; }
    .siwb .fchip {
      background: none; border: 1px solid var(--line); color: var(--muted);
      font-weight: 600; font-size: 11px; padding: 3px 10px; border-radius: 999px;
    }
    .siwb .fchip:hover { color: var(--text); border-color: #35466A; background: rgba(255,255,255,.03); }
    .siwb .fchip.on {
      color: #E5C489; background: rgba(212,162,78,.13);
      border-color: rgba(212,162,78,.45);
    }
    .siwb select.projsort { width: auto; margin: 0; padding: 4px 8px; font-size: 12px; }
    .siwb .projgrid {
      display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
      gap: 10px; margin: 8px 0 14px;
    }
    .siwb .projcard {
      background: var(--panel); border: 1px solid var(--line);
      border-radius: 10px; padding: 12px 14px; cursor: pointer;
    }
    .siwb .projcard:hover { border-color: #35466A; }
    .siwb .projcard:focus-visible { outline: 2px solid rgba(212,162,78,.75); outline-offset: 2px; }
    .siwb .projcard.pinned { border-color: rgba(212,162,78,.45); }
    .siwb .projcardtop { display: flex; align-items: center; gap: 7px; }
    .siwb .projname { font-weight: 700; font-size: 14px; }
    .siwb .projrepo {
      font-size: 11.5px; margin-top: 2px; overflow: hidden;
      text-overflow: ellipsis; white-space: nowrap; font-family: var(--mono);
    }
    .siwb .projupd { font-size: 11px; margin-top: 7px; }
    .siwb .pstrip { margin-top: 9px; }
    .siwb .pbarrow { display: flex; align-items: center; gap: 8px; }
    .siwb .pcount { font-size: 11px; font-weight: 700; color: var(--muted); white-space: nowrap; font-family: var(--mono); }
    .siwb .pbar {
      flex: 1 1 auto; display: block; height: 5px; border-radius: 999px;
      background: var(--line2); overflow: hidden;
    }
    .siwb .pfill { display: block; height: 100%; border-radius: 999px; background: var(--ok); }
    .siwb .pdots { display: flex; gap: 4px; margin-top: 6px; }
    .siwb .pdot { width: 7px; height: 7px; border-radius: 50%; background: #33405C; }
    .siwb .pdot.done { background: var(--ok); }
    .siwb .pdot.failed { background: var(--bad); }
    .siwb .pdot.skipped { background: transparent; border: 1px dashed #55627C; }
    .siwb .psect {
      display: flex; align-items: center; gap: 8px; margin: 13px 0 0;
      font-size: 10.5px; font-weight: 700; letter-spacing: .12em;
      text-transform: uppercase; color: var(--muted);
    }
    .siwb .psect.warn { color: var(--attn); }
    .siwb .tblsetup { display: inline-flex; align-items: center; gap: 7px; }
    .siwb .tblsetup .pbar { flex: 0 0 46px; width: 46px; }
    .siwb td.pincol { width: 1%; padding-right: 0; }

    /* --- settings extras --------------------------------------------------- */
    .siwb .ghnote {
      border: 1px dashed var(--line); border-radius: 8px;
      padding: 9px 11px; margin: 10px 0 2px; font-size: 12px;
      color: var(--muted); display: flex; flex-direction: column; gap: 4px;
      line-height: 1.5;
    }
    .siwb .ghnote code { word-break: break-all; }

    /* --- foreman side panel: persistent dock, drag-resizable -------------- */
    .siwb .foreman {
      flex: 0 0 auto; width: var(--foreman-w, 380px);
      min-width: 300px; max-width: 640px; align-self: stretch;
      display: flex; flex-direction: column; position: relative;
      background: var(--panel); border-left: 1px solid var(--line);
      overflow: hidden;
    }
    .siwb .foreman .grip {
      position: absolute; left: 0; top: 0; bottom: 0; width: 7px;
      cursor: col-resize; z-index: 5; touch-action: none;
    }
    .siwb .foreman .grip::after {
      content: ""; position: absolute; left: 2px; top: 14px; bottom: 14px;
      width: 2px; border-radius: 2px; background: var(--line);
    }
    .siwb .foreman .grip:hover::after,
    .siwb .foreman .grip.drag::after { background: var(--brass); }
    .siwb .foreman .fhead { display: flex; align-items: center; gap: 8px; padding: 10px 14px 4px; }
    .siwb .foreman .fhead h3 {
      margin: 0; flex: 1 1 auto; font-size: 11px; font-weight: 700;
      letter-spacing: .12em; text-transform: uppercase; color: var(--brass);
    }
    .siwb .foreman .fclose {
      background: none; border: none; color: var(--muted);
      font-size: 16px; line-height: 1; padding: 2px 6px; margin: 0; cursor: pointer;
    }
    .siwb .foreman .fclose:hover { color: var(--text); background: none; }
    .siwb .foreman .fdesc, .siwb .foreman .fstat { padding: 0 14px; margin: 0 0 6px; font-size: 11.5px; }
    .siwb .foreman .chat-msgs {
      flex: 1 1 auto; max-height: none; min-height: 80px; margin: 4px 12px 8px;
      background: var(--panel2); border: 1px solid var(--line2);
      border-radius: 8px; padding: 10px;
    }
    .siwb .foreman .ferr:not(:empty),
    .siwb .foreman .fclear:not(:empty) { padding: 0 12px 8px; }
    .siwb .foreman .chat-input { padding: 0 12px 12px; }
    .siwb .foreman .chat-input textarea { resize: none; }
    .siwb .chat-msgs {
      display: flex; flex-direction: column; gap: 7px;
      max-height: 46vh; min-height: 120px; overflow-y: auto;
    }
    .siwb .msg {
      max-width: 85%; padding: 7px 11px; border-radius: 8px;
      font-size: 12.5px; line-height: 1.45;
      white-space: pre-wrap; word-break: break-word;
    }
    .siwb .msg.user { align-self: flex-end; background: rgba(212,162,78,.12); border: 1px solid rgba(212,162,78,.35); }
    .siwb .msg.assistant { align-self: flex-start; background: var(--panel); border: 1px solid var(--line2); }
    .siwb .msgrow { display: flex; flex-direction: column; gap: 4px; max-width: 92%; }
    .siwb .toolrow { display: flex; gap: 7px; align-items: baseline; }
    .siwb .toolchip {
      flex: 0 0 auto; font-size: 10.5px; padding: 1px 7px; border-radius: 999px;
      border: 1px solid var(--line); color: var(--muted); background: var(--panel2);
      font-family: var(--mono); white-space: nowrap;
    }
    .siwb .toolarg {
      font-size: 11px; color: #5E6C87; overflow: hidden;
      text-overflow: ellipsis; white-space: nowrap; max-width: 42ch;
    }
    .siwb .chat-input { display: flex; gap: 6px; align-items: stretch; }
    .siwb .chat-input textarea { flex: 1 1 auto; resize: vertical; }
    .siwb .chat-side { display: flex; flex-direction: column; gap: 5px; justify-content: flex-end; }

    /* --- narrow screens ---------------------------------------------------- */
    @media (max-width: 760px) {
      .siwb .maincol { padding: 10px; }
      .siwb .foreman { width: min(var(--foreman-w, 380px), 55vw); min-width: 220px; }
      .siwb .cards .card { flex: 1 1 100%; }
      .siwb .subbar .pid { margin-left: 0; width: 100%; }
      .siwb .projactions { margin-left: 0; width: 100%; }
      .siwb input.projsearch { flex: 1 1 120px; width: auto; }
      .siwb .cpills { margin-left: 0; width: 100%; }
    }
    @media (prefers-reduced-motion: reduce) {
      .siwb .banner, .siwb .setupbar, .siwb .spin { animation: none !important; }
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
  // the setup banner is a direct child of root (between topbar and
  // workspace) — re-assert it after the shell is rebuilt
  syncSetupBanner();
  applyForemanW(); // re-assert the width on whatever root node we now have
  // the foreman panel is persistent: re-attach it (never rebuilt here) so the
  // conversation, scroll position and draft input survive view switches —
  // but only on the experimental channel (foreman is an experimental feature)
  if (state.foremanOpen && state.experimental && state.tab === "experimental")
    workspaceEl.append(foremanPanelEl());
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
  if (state.project) return "p:" + state.project;
  if (state.stableProject) return "sp:" + state.stableProject;
  return "t:" + state.tab;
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
  // The app opens on the Stable channel. The Experimental channel (and the
  // foreman that belongs to it) only exists once the settings toggle is on.
  const expOn = !!state.experimental;
  const tabs = [["stable", "Stable"]];
  if (expOn) tabs.push(["experimental", "Experimental"]);
  tabs.push(["settings", "Settings"]);
  return h("header", { class: "topbar" },
    h("span", { class: "logo" }, "SI Workbench"),
    h("nav", { "aria-label": "sections" }, tabs.map(([t, label]) =>
      h("button", {
        class: "tab" + (!state.project && !state.stableProject
                        && state.tab === t ? " on" : ""),
        type: "button",
        "aria-pressed": String(!state.project && !state.stableProject
                              && state.tab === t),
        onclick: () => {
          state.tab = t; state.project = null; state.stableProject = null;
          state.projForm = null; render();
        },
      }, label))),
    expOn && state.tab === "experimental"
      ? h("button", {
          class: "tab foreman-toggle" + (state.foremanOpen ? " on" : ""),
          type: "button",
          "aria-pressed": String(state.foremanOpen),
          title: "toggle the foreman side panel",
          onclick: toggleForeman,
        }, "Chat with Foreman")
      : null);
}

function tabView() {
  // hard guard: the experimental channel dies with the settings toggle
  if (state.tab === "experimental" && !state.experimental) {
    state.tab = "stable";
    return stableTab();
  }
  if (state.tab === "experimental") return experimentalView();
  if (state.tab === "settings") return settingsTab();
  if (state.stableProject) return stableProjectView(state.stableProject);
  return stableTab();
}

/** The experimental channel: every pre-existing feature lives behind this
 *  sub-bar (Projects, Library), reachable only with the toggle on. */
function experimentalView() {
  return h("div", {},
    h("div", { class: "subbar" },
      ["projects", "library"].map((s) =>
        h("button", {
          class: "tab" + (state.expSub === s ? " on" : ""),
          type: "button",
          "aria-pressed": String(state.expSub === s),
          onclick: () => { state.expSub = s; render(); },
        }, s))),
    state.expSub === "library" ? libraryTab() : projectsTab());
}

function field(name, label, required = false) {
  return h("label", { class: "f" }, label + " ",
    h("input", { type: "text", name, required: required || null }));
}

// --- STABLE: the Issue Radar project importer (wizard) ----------------------
// The first stable feature. Walks the user through: pick a parent folder ->
// scan its subfolders -> select the ones to import -> one shared category
// (default: the parent folder's name, or a custom label) -> import. Each
// selected folder is registered in the project registry, categorised, put
// into Issue Radar and given a crew. Owner: git-remote folders are
// reported as found; non-git folders get a per-row owner dropdown (the
// settings default owner, the authenticated login, and the user's orgs),
// and an opt-in box creates the missing GitHub repos under those owners.
function wizardState() {
  if (!state.wiz) state.wiz = {
    folder: "", scan: null, sel: {}, cat: "",
    owners: [], defOwner: "", identOK: false,
    selOwner: {}, createRepos: false,
    results: null, busy: false,
  };
  return state.wiz;
}

function baseName(p) {
  return String(p || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || "";
}

function stableTab() {
  const wiz = wizardState();
  const folderInput = h("input", {
    type: "text", class: "wizpath",
    placeholder: "C:\\path\\to\\parent-folder",
    value: wiz.folder, "aria-label": "parent folder to scan",
    onkeydown: (e) => { if (e.key === "Enter") doScan(folderInput); },
  });
  const scanBtn = h("button", { type: "button" }, "Scan folder");
  scanBtn.onclick = () => doScan(folderInput);

  const scanBox = h("div", {});
  if (wiz.scan) scanBox.replaceChildren(scanResults(wiz));

  // Both Stable cards fold away: native <details> (the summary is the card
  // header, so a fold needs no re-render and no refetch), fold state kept
  // in localStorage — the same pattern as the console's Issue Radar box.
  const wizDet = h("details", {
    class: "card foldcard",
    open: state.wizOpen ? "" : null,
  },
    h("summary", {},
      h("span", { class: "tri" }),
      "Issue Radar Project Importer",
      wiz.scan ? h("span", { class: "chip dim" },
        baseName(wiz.scan.path) + " · " + (wiz.scan.items || []).length +
        " subfolder" + ((wiz.scan.items || []).length === 1 ? "" : "s"))
        : null),
    h("p", { class: "muted" },
      "Point at a parent folder and the wizard enumerates its subfolders. "
      + "Pick the ones to import: each becomes a project in the registry, "
      + "categorised (by the parent folder's name or your custom label). "
      + "Issue Radar registration + a crew follow the REAL GitHub repo — "
      + "a git origin, or one this import creates; a folder with no repo "
      + "yet stays radar-pending instead of being tagged on a guess."),
    h("div", { class: "inlineform", style: "margin:8px 0" }, folderInput, scanBtn),
    scanBox);
  wizDet.ontoggle = () => {
    state.wizOpen = wizDet.open;
    try {
      localStorage.setItem("siwb-wiz-open", wizDet.open ? "1" : "0");
    } catch {}
  };

  let resultsDet = null;
  if (wiz.results) {
    const rows = wiz.results.results || [];
    const nImp = rows.filter((r) => r.status === "imported").length;
    const nSkip = rows.filter((r) => r.status === "skipped").length;
    const nFail = rows.filter((r) => r.status === "failed").length;
    resultsDet = h("details", {
      class: "card foldcard",
      open: state.resultsOpen ? "" : null,
    },
      h("summary", {},
        h("span", { class: "tri" }),
        "Import results",
        nImp ? h("span", { class: "chip green" },
          nImp + " imported") : null,
        nSkip ? h("span", { class: "chip amber" },
          nSkip + " skipped") : null,
        nFail ? h("span", { class: "chip red" },
          nFail + " failed") : null),
      resultsTable(wiz));
    resultsDet.ontoggle = () => {
      state.resultsOpen = resultsDet.open;
      try {
        localStorage.setItem("siwb-results-open", resultsDet.open ? "1" : "0");
      } catch {}
    };
  }

  return h("div", {}, wizDet, cloneImporterCard(), resultsDet,
    stableProjectsCard());
}

// --- STABLE: the registered-projects list (deregistration lives here) --------
// A third fold card on the Stable channel — same pattern as the importer
// cards (native <details>, summary is the header, fold state in localStorage).
// The body lists every registered project, one row each, with a checkbox per
// row (the scanResults multi-select pattern). "Deregister selected" is the
// polite exit, two-step confirmed (the confirmSlot/confirmRow pattern): each
// chosen project leaves the workbench registry, its row leaves Issue Radar,
// and its crews are RETIRED (records kept on disk, hidden from the crew
// list). Local folders are never touched — the deregister route guarantees
// that, so the confirmation says so plainly.
function stableProjectsCard() {
  const sel = state.stableSel;
  const summary = h("summary", {},
    h("span", { class: "tri" }), "Projects");
  const body = h("div", {}, loading("projects"));
  const det = h("details", {
    class: "card foldcard",
    open: state.stableProjectsOpen ? "" : null,
  },
    summary,
    h("p", { class: "muted" },
      "Every registered project, one row each. A row goes red when the "
      + "GitHub side isn't set up, or Issue Radar is off / has no crew. "
      + "Tick the ones to retire and deregister them: the project leaves "
      + "the workbench registry and Issue Radar, and its crews are retired "
      + "(records kept on disk, hidden from the crew list). Local folders "
      + "are never touched."),
    body);
  det.ontoggle = () => {
    state.stableProjectsOpen = det.open;
    try {
      localStorage.setItem("siwb-stable-projects-open", det.open ? "1" : "0");
    } catch {}
  };
  api("/projects")
    .then((ps) => {
      summary.append(h("span", { class: "chip dim" },
        ps.length
          ? ps.length + (ps.length === 1 ? " project" : " projects")
          : "none yet"));
      body.replaceChildren(stableProjectsList(ps, sel));
    })
    .catch((e) => body.replaceChildren(
      errBox("no backend reachable (" + e.message + ") — start the backend "
        + "(`python backend/main.py --dev`), or in the host check the gateway.")));
  return det;
}

function stableProjectsList(ps, sel) {
  if (!ps.length) {
    return h("p", { class: "muted" },
      "no projects registered yet — use the importer above, or create one "
      + "in the experimental Projects tab.");
  }
  const row = (p) => {
    const cb = h("input", {
      type: "checkbox", "aria-label": "deregister " + p.name,
      checked: sel[p.id] ? "" : null,
      // the row itself opens the project's overview — a tick must not
      // bubble up and open it too (the pinButton stopPropagation pattern)
      onclick: (e) => e.stopPropagation(),
      onchange: () => { sel[p.id] = cb.checked; refresh(); },
    });
    // Live status from the backend (GitHub API + Issue Radar registry +
    // live crew records on disk) — the stored step flags go stale and
    // must never judge a row. Reported like the radar chip (on/off).
    const live = p.live || {};
    const gh = live.github || {};
    const ghOk = gh.status === "done";
    const ghText = ghOk ? "github on" : "github off";
    const rd = live.radar || {};
    const radarOk = rd.status === "done" && rd.crew_ok;
    const radarText = radarOk ? "radar on"
      : rd.status === "done" ? "no crew" : "radar off";
    // the whole row goes red when either side is not set up
    const bad = !ghOk || !radarOk;
    const repo = [p.repo.owner, p.repo.repo].filter(Boolean).join("/") || "—";
    return h("tr", {
      class: "click" + (bad ? " bad" : ""),
      tabindex: "0",
      title: bad
        ? "open " + p.name + "'s overview — not fully set up ("
          + [!ghOk ? ghText : null, !radarOk ? radarText : null]
            .filter(Boolean).join(", ") + ")"
        : "open " + p.name + "'s overview",
      onclick: () => openStableProject(p.id),
      onkeydown: (e) => {
        if (e.target !== e.currentTarget) return;
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openStableProject(p.id); }
      },
    },
      h("td", {}, cb),
      h("td", {}, p.name),
      h("td", { class: "muted" }, p.id),
      h("td", { class: "muted" }, p.category || "—"),
      h("td", {}, repo),
      h("td", {}, h("span",
        { class: "chip " + (radarOk ? "green" : "red"),
          title: radarOk
            ? "verified live: Issue Radar registry has the repo, crew '"
              + (rd.crew || "") + "' is running on it"
            : (rd.note || "Issue Radar side not verified")
              + (rd.status === "done" && !rd.crew_ok
                 ? " — no live crew on this repo" : "") },
        radarText)),
      h("td", {}, h("span",
        { class: "chip " + (ghOk ? "green" : "red"),
          title: gh.note || (ghOk ? "verified live on GitHub"
                                  : "GitHub side not verified") },
        ghText)));
  };
  const allBtn = h("button", { class: "ghost", type: "button" }, "select all");
  allBtn.onclick = () => { for (const p of ps) sel[p.id] = true; refresh(); };
  const noneBtn = h("button", { class: "ghost", type: "button" },
    "select none");
  noneBtn.onclick = () => { for (const p of ps) sel[p.id] = false; refresh(); };
  const countEl = h("span", { class: "muted" }, "");
  const dBtn = h("button", {
    class: "danger", type: "button", disabled: "",
    title: "removes the projects from the registry and Issue Radar and "
      + "retires their crews — local folders are never touched",
  }, "Deregister selected");
  // local refresh: selection is per-row state, no full re-render needed
  const refresh = () => {
    const n = ps.filter((p) => sel[p.id]).length;
    countEl.textContent = ps.length
      + " projects · " + n + " selected";
    if (n) dBtn.removeAttribute("disabled");
    else dBtn.setAttribute("disabled", "");
  };
  // two-step confirmation, the confirmSlot pattern: the consequence is
  // named (registry + Issue Radar + crew retirement, folders kept) before
  // anything irreversible happens; cancel just clears the slot.
  const confirmSlot = h("span", { class: "inlineform" });
  dBtn.onclick = () => {
    const chosen = ps.filter((p) => sel[p.id]);
    confirmSlot.replaceChildren(confirmRow(
      "deregister " + chosen.length
        + (chosen.length === 1 ? " project" : " projects") + " ("
        + chosen.map((p) => p.name).join(", ")
        + ")? registry + Issue Radar rows go, crews retire, folders stay.",
      "deregister", async () => {
        confirmSlot.replaceChildren();
        dBtn.disabled = true;
        const notes = [];
        let ok = 0;
        for (const p of chosen) {
          try {
            const r = await api("/projects/"
              + encodeURIComponent(p.id) + "/deregister",
              { method: "POST" });
            ok += 1;
            const crew = (r.crews || {}).count || 0;
            notes.push(p.name + ": " + ((r.radar || {}).note || "radar untouched")
              + "; " + crew + " crew" + (crew === 1 ? "" : "s") + " retired");
          } catch (e) { notes.push(p.name + ": " + e.message); }
        }
        for (const p of chosen) delete sel[p.id];
        render();
        banner(notes.join(" · "), ok === chosen.length ? "ok" : "error");
      }));
  };
  refresh();
  return h("div", {},
    h("div", { class: "btnrow", style: "margin:6px 0" },
      allBtn, noneBtn, countEl, dBtn, confirmSlot),
    h("div", { class: "tblwrap" },
      h("table", {},
        h("tr", {},
          h("th", { scope: "col" }, ""), h("th", { scope: "col" }, "name"),
          h("th", { scope: "col" }, "id"), h("th", { scope: "col" }, "category"),
          h("th", { scope: "col" }, "repo"), h("th", { scope: "col" }, "radar"),
          h("th", { scope: "col" }, "github")),
        ps.map(row))));
}

// --- STABLE: a project's own view -------------------------------------------
// Click a row in the project list and you land HERE: the project's overview
// on the Stable channel — its own view area, built up incrementally, NOT
// the Experimental console (which keeps its own cards untouched). The
// first card is the Project Setup Health Check Dashboard: collapsed by
// default while every check is green, open when anything needs attention.
// Once a project is set up properly the view answers the operations
// questions instead: where does this live (identity & location), what do
// I do with it now (open & verify — GitHub, Explorer, terminal, a harness
// — plus the bounded file browser), and is the machinery running (Issue
// Radar + crews). The loadout/generation and provisioning cards are the
// shipped Experimental-console cards, reused as-is.
function openStableProject(id) {
  state.stableProject = id;
  render();
}

function stableProjectView(pid) {
  const box = h("div", {}, loading("project"));
  Promise.all([
    // the console fetch carries the record AND the repo & git detection
    // (c.detect) the dashboard injects under each step; /setup rides
    // alongside for the NAMED steps (the console's own steps carry ids
    // only) — the same pairing the Experimental console uses; GitHub
    // identities (best-effort) feed the owner pick-list in the fix
    // flow, so the remediation asks where the repo goes instead of
    // assuming the record's owner
    api("/projects/" + pid + "/console"),
    api("/projects/" + pid + "/setup").catch(() => null),
    api("/github/identity").catch(() => null),
  ])
    .then(([c, steps, ident]) => {
      const proj = c.project || {};
      // named steps where the pipeline knows them; the console's
      // live-verified steps as the fallback
      const named = (steps && steps.length)
        ? steps : ((c.state || {}).steps || []);
      const reg = (proj.radar || {}).registered;
      box.replaceChildren(
        h("div", { class: "chead" },
          h("button", {
            class: "ghost",
            onclick: () => { state.stableProject = null; render(); },
          }, "← projects"),
          h("h2", { class: "cname" }, proj.name || pid),
          h("span", { class: "cpills" },
            h("span", { class: "chip " + (reg ? "green" : "dim") },
              reg ? "radar on" : "radar off"),
            h("span", { class: "pid" }, pid))),
        h("div", { class: "cgrid" },
          healthDashboard(named, pid, c, ident),
          // the daily-moves bar sits directly under the dashboard,
          // full-width so its buttons read as one horizontal row
          quickOpenCard(pid, proj),
          // identity & Issue Radar are the two at-a-glance fact cards —
          // side by side in one grid row (the auto-fit grid packs them
          // whenever the window allows two columns); the data-heavy
          // GitHub Metrics card sits full-width beneath the pair
          identityCard(proj, c),
          radarCard(pid, c),
          githubMetricsCard(pid, proj)));
          // parked from the Stable view for now (0.7.4): the loadout
          // & harnesses generator and the provisioning card still
          // live in the Experimental console; the project-files
          // browser (and its bounded /tree + /file endpoints) stay
          // in the backend, dormant, until they earn their place.
    })
    .catch((e) => box.replaceChildren(errBox(e.message)));
  return box;
}

/** Identity & location: the at-a-glance facts about WHERE this project
 *  lives — record fields plus the live on-disk detection from the console
 *  fetch. Read-only; every fact names its source (record vs disk). */
function identityCard(proj, c) {
  const d = c.detect || {};
  const repo = proj.repo || {};
  const gh = repo.owner && repo.repo ? repo.owner + "/" + repo.repo : "";
  const detOnDisk = d.harnesses
    ? Object.entries(d.harnesses).filter(([, on]) => on).map(([n]) => n)
    : [];
  const kv = (k, v) => h("div", { class: "kv" },
    h("span", { class: "k" }, k), h("span", { class: "v" }, v));
  return h("div", { class: "card" },
    h("h3", {}, "Identity & location"),
    kv("name", proj.name || proj.id),
    kv("id", h("code", {}, proj.id)),
    kv("category", proj.category
      ? proj.category : h("span", { class: "muted" }, "uncategorised")),
    kv("github", gh ? h("code", {}, gh)
      : h("span", { class: "muted" }, "not set on the record")),
    kv("baseline", repo.baseline || h("span", { class: "muted" }, "?")),
    kv("folder", proj.path ? h("code", {}, proj.path)
      : h("span", { class: "muted" }, "not set — add one in Update record")),
    kv("on disk", !proj.path
      ? h("span", { class: "muted" }, "—")
      : d.error
        ? h("span", { class: "chip amber" }, "check failed")
        : d.is_git
          ? h("span", { class: "chip green" }, "git repo")
          : h("span", { class: "chip amber" }, "not git"),
      d.marker ? h("span", { class: "chip green" }, " workbench marker")
        : null),
    kv("harnesses", (proj.harnesses || []).length
      ? proj.harnesses.map((x) => h("span", { class: "chip dim" }, x))
      : h("span", { class: "muted" },
          "none selected (generation falls back to universal)"),
      detOnDisk.length
        ? h("span", { class: "muted" },
            " — detected on disk: " + detOnDisk.join(", "))
        : null));
}

/** The crew shell route of the Issue Radar app (same app name the
 *  backend uses to find its registry under $KIROCREW_HOME/apps). */
const RADAR_APP_ROUTE = "/apps/issue-radar";

/** Jump to the Issue Radar app inside the crew shell, WITH this
 *  project's repo preselected. This UI runs inside the shell SPA,
 *  which routes /apps/:name — so a pushState plus a popstate ask the
 *  shell's router to move WITHOUT a reload. A hidden probe inside our
 *  own tree tells us whether the router actually moved (our tree is
 *  what unmounts when it does); if it hasn't after a beat, force the
 *  change with a full location load — the SPA boots into any route.
 *  Outside the shell (dev.html) there is no router to ask, so say so
 *  instead of navigating somewhere dead. */
function showInRadar(repo) {
  if (!window.location.pathname.startsWith("/apps/")) {
    banner("Issue Radar opens inside Kiro Crew — press this button "
      + "from the app running in the crew shell (this page is "
      + "standalone)");
    return;
  }
  // Point Issue Radar's remembered selection at THIS project before
  // the route changes. Radar's page seeds itself on mount from
  // localStorage["kc:issue-radar:active-repo"] and keeps it whenever
  // the ref matches a connected repo (its own scope key is
  // provider:host:owner/repo, verbatim casing — and the workbench's
  // register wrote this record's owner/repo into Radar's config
  // verbatim, so they match by construction). We share the shell's
  // origin, so it is the same storage. Best-effort: blocked storage,
  // or a future Radar that renames/reshapes the key, degrades to
  // today's behaviour — Radar's loader validates the shape and falls
  // back to its picker.
  const owner = ((repo || {}).owner || "").trim();
  const name = ((repo || {}).repo || "").trim();
  if (owner && name) {
    try {
      localStorage.setItem("kc:issue-radar:active-repo",
        JSON.stringify({ owner: owner, repo: name,
                         provider: "github", host: "github.com" }));
    } catch (e) { /* blocked — the jump still happens */ }
  }
  const probe = document.createElement("span");
  probe.hidden = true;
  (root || document.body).appendChild(probe);
  try {
    window.history.pushState(null, "", RADAR_APP_ROUTE);
    window.dispatchEvent(new PopStateEvent("popstate", { state: null }));
  } catch (e) { /* the probe check below is the safety net */ }
  setTimeout(() => {
    // router moved -> our tree, probe and all, is gone: nothing to do.
    // still attached -> the router ignored the popstate; load it hard.
    if (document.documentElement.contains(probe)) {
      window.location.assign(RADAR_APP_ROUTE);
    }
  }, 800);
}

/** Open & verify: the daily moves on a set-up project, one horizontal
 *  row tucked right under the health dashboard (full-width, same grid
 *  span). GitHub (the repo URL), Issue Radar (the app jump, WITH this
 *  project's repo preselected — Radar keeps the seed only while the
 *  repo is connected, else it falls back to its picker), Explorer, and
 *  a terminal at the project folder — the opens are guarded backend
 *  actions against this project's own folder (POST /projects/<pid>/open;
 *  the backend refuses anything else). Two parked features,
 *  deliberately: Re-verify (every fetch of this view live-verifies the
 *  chips server-side, so a button added nothing) and harness launching
 *  (a raw CLI spawn can't give a visible terminal on Windows — .cmd
 *  shims don't exec and TUIs need a window; the backend launch targets
 *  stay in place, dormant, until that is fixed properly). */
function quickOpenCard(pid, proj) {
  const repo = proj.repo || {};
  const ghUrl = repo.owner && repo.repo
    ? "https://github.com/" + repo.owner + "/" + repo.repo : null;
  const opener = (label, action) => {
    const b = h("button", {}, label);
    b.onclick = async () => {
      b.disabled = true;
      try {
        const out = await api("/projects/" + pid + "/open", {
          method: "POST",
          body: { action },
        });
        banner(out.launched + " → " + out.command.join(" "), "ok");
      } catch (e) { banner(e.message); }
      b.disabled = false;
    };
    return b;
  };
  const btns = [];
  if (ghUrl) {
    const gb = h("button", {}, "Open on GitHub");
    gb.onclick = () => window.open(ghUrl, "_blank", "noopener");
    btns.push(gb);
  } else {
    btns.push(h("span", { class: "muted" },
      "no owner/repo on the record — GitHub link unavailable"));
  }
  const rb = h("button", {}, "Open in Issue Radar");
  rb.title = "jump into the Issue Radar app in the crew shell with this "
    + "project's repo preselected (Radar keeps the selection only while "
    + "the repo is connected — otherwise it opens its picker)";
  rb.onclick = () => showInRadar(repo);
  btns.push(rb);
  btns.push(opener("Open in Explorer", "explorer"),
    opener("Open in terminal", "terminal"));
  return h("div", { class: "card", style: "grid-column: 1 / -1" },
    h("h3", {}, "Open & verify"),
    h("div", { class: "btnrow" }, btns),
    h("span", { class: "hint" },
      "guarded actions on this project's own folder — the backend only "
      + "ever launches fixed command shapes against the registered "
      + "path"));
}

/** GitHub Metrics: the project's status on GitHub at a glance — open
 *  issue / PR counts, stars & forks, a 30-day inflow pulse, the open
 *  milestones as a roadmap (progress, due dates, overdue flags), and
 *  the newest open issues & PRs with their age and draft state. One
 *  read-only backend pull, cached five minutes; Refresh forces a new
 *  one. Rows link straight to github.com — the same source Issue
 *  Radar watches. */
function githubMetricsCard(pid, proj) {
  const card = h("div", { class: "card", style: "grid-column: 1 / -1" },
    loading("github metrics"));
  const repo = proj.repo || {};
  if (!repo.owner || !repo.repo) {
    return h("div", { class: "card", style: "grid-column: 1 / -1" },
      h("h3", {}, "GitHub Metrics"),
      emptyBox("no owner/repo on the record — add one in Update record"));
  }
  const refreshBtn = h("button", { class: "ghost" }, "↻ refresh");
  refreshBtn.title = "force a fresh pull from GitHub — the card "
    + "otherwise rides the backend's five-minute cache";
  const load = async (force) => {
    refreshBtn.disabled = true;
    card.replaceChildren(loading(force ? "github metrics (refreshing)"
      : "github metrics"));
    try {
      const m = await api("/projects/" + pid + "/github"
        + (force ? "?refresh=1" : ""));
      card.replaceChildren(metricsBody(m, refreshBtn));
    } catch (e) {
      card.replaceChildren(h("h3", {}, "GitHub Metrics"), errBox(e.message),
        h("div", { class: "btnrow" }, refreshBtn));
    }
    refreshBtn.disabled = false;
  };
  refreshBtn.onclick = () => load(true);
  load(false);
  return card;
}

/** The pulse rendered: stat chips up top, the roadmap under it, then
 *  the two newest-activity tables. Pure over the payload — the card
 *  owns no fetching logic beyond load(). */
function metricsBody(m, refreshBtn) {
  const repo = m.repo || {};
  const counts = m.counts || {};
  const num = (v) => v == null ? "?" : String(v);
  const kv = (k, v) => h("div", { class: "kv" },
    h("span", { class: "k" }, k), h("span", { class: "v" }, v));
  const link = (url, label) => url
    ? h("a", { href: url, target: "_blank", rel: "noopener" }, label)
    : h("span", {}, label);
  const ageChip = (d) => d == null ? null
    : h("span", { class: "chip " + (d >= 30 ? "amber" : "dim") }, d + "d");
  // the inflow pulse compares against the backend's own clock stamp
  const fetchedMs = Date.parse(m.fetched_at || "") || Date.now();
  const pushMs = Date.parse(repo.pushed_at || "") || 0;
  const pushAgo = pushMs ? Math.max(0,
    Math.floor((fetchedMs - pushMs) / 86400000)) : null;
  const meter = (pct) => {
    const w = Math.max(0, Math.min(100, pct == null ? 0 : pct));
    return h("span", { style: "display:inline-block;vertical-align:middle;"
      + "width:90px;height:8px;background:var(--line2);border-radius:4px;"
      + "margin-right:6px" },
      h("span", { style: "display:block;height:8px;border-radius:4px;"
        + "width:" + w + "%;background:"
        + (w >= 100 ? "var(--ok)" : "var(--brass)") }));
  };
  const dueBit = (x) => x.overdue
    ? h("span", { class: "chip red" }, Math.abs(x.days_left) + "d overdue")
    : x.days_left != null && x.days_left <= 7
      ? h("span", { class: "chip amber" }, "due in " + x.days_left + "d")
      : h("span", { class: "muted" },
          " — due " + String(x.due_on || "").slice(0, 10));

  const ms = m.milestones || [];
  const stale = m.stale_issues || {};
  return h("div", {},
    h("div", { class: "btnrow", style: "margin-top:0" },
      h("h3", { style: "margin:0" }, "GitHub Metrics"),
      h("span", { class: "chip "
        + (counts.issues_open ? "amber" : "green") },
        num(counts.issues_open) + " issues open"),
      h("span", { class: "chip dim" }, num(counts.prs_open) + " PRs open"),
      h("span", { class: "chip dim" }, "★ " + num(repo.stars)),
      h("span", { class: "chip dim" }, "⑂ " + num(repo.forks)),
      repo.archived ? h("span", { class: "chip red" }, "archived") : null,
      refreshBtn),
    kv("last push", pushMs
      ? h("span", {}, link(m.url + "/commits/"
          + String(repo.default_branch || ""), repo.pushed_at)
          + " (" + pushAgo + "d ago)")
      : h("span", { class: "muted" }, "?")),
    kv("30-day inflow", "+" + num(counts.issues_30d) + " issues · +"
      + num(counts.prs_30d) + " PRs opened"),
    stale.count
      ? kv("aging", h("span", {},
          h("span", { class: "chip amber" }, stale.count + " aging"),
          " of the " + stale.sample + " newest open issues are "
          + stale.threshold_days + "+ days old"))
      : null,
    h("h4", { style: "margin:10px 0 4px" }, "Roadmap — open milestones"),
    ms.length
      ? h("div", {}, ms.map((x) => kv(x.title,
          h("span", {},
            meter(x.pct),
            (x.pct == null ? "empty" : x.pct + "%") + " ("
            + x.closed_issues + "/" + (x.open_issues + x.closed_issues) + ")",
            x.due_on ? dueBit(x)
              : h("span", { class: "muted" }, " — no due date"),
            x.url ? h("span", { class: "muted" }, " · ") : null,
            x.url ? link(x.url, "#" + x.number) : null))))
      : h("p", { class: "muted" },
          "no open milestones — GitHub milestones are the roadmap "
          + "signal; none are open right now"),
    h("h4", { style: "margin:10px 0 4px" }, "Open PRs"),
    (m.recent_prs || []).length
      ? h("div", { class: "tblwrap" }, h("table", {},
          h("tr", {}, h("th", {}, "#"), h("th", {}, "title"),
            h("th", {}, "author"), h("th", {}, "age"), h("th", {}, "")),
          m.recent_prs.map((x) => h("tr", {},
            h("td", {}, link(x.url, "#" + x.number)),
            h("td", {}, x.title),
            h("td", { class: "muted" }, x.author || "?"),
            h("td", {}, ageChip(x.age_days)),
            h("td", {}, x.draft
              ? h("span", { class: "chip dim" }, "draft") : null)))))
      : emptyBox("no open PRs"),
    h("h4", { style: "margin:10px 0 4px" }, "Newest open issues"),
    (m.recent_issues || []).length
      ? h("div", { class: "tblwrap" }, h("table", {},
          h("tr", {}, h("th", {}, "#"), h("th", {}, "title"),
            h("th", {}, "labels"), h("th", {}, "age")),
          m.recent_issues.map((x) => h("tr", {},
            h("td", {}, link(x.url, "#" + x.number)),
            h("td", {}, x.title),
            h("td", {}, (x.labels || []).slice(0, 3).map((n) =>
              h("span", { class: "chip dim" }, n))),
            h("td", {}, ageChip(x.age_days))))))
      : emptyBox("no open issues"),
    h("span", { class: "hint" },
      "read-only pull from GitHub (the source Issue Radar watches)"
      + (m.cached ? " · cached " + Math.floor((m.cache_age_s || 0) / 60)
          + "m ago" : " · fresh")));
}

// Owner candidates for the per-row dropdown: the settings default owner
// first, then the authenticated GitHub login and the user's orgs — the
// same identities the Settings default-owner dropdown offers. Best-effort:
// no token / API down -> the saved default alone, rows fall back to a
// free-text owner. The discovered identities are cached for the session,
// but a saved default is NOT discovery: while GitHub identity is missing
// every scan re-tries it (the user may authorise GitHub in between), so
// the dropdown grows from one row to all of them the moment a token exists.
async function loadOwnerCandidates(wiz) {
  if (wiz.owners.length && wiz.identOK) return;
  const [ident, settings] = await Promise.all([
    api("/github/identity").catch(() => null),
    api("/settings").catch(() => null),
  ]);
  const dflt = (((settings || {}).github || {}).default_owner || "").trim();
  const cands = [];
  const push = (o) => {
    o = (o || "").trim();
    if (o && !cands.includes(o)) cands.push(o);
  };
  push(dflt);
  if (ident) { push(ident.login); for (const o of ident.orgs || []) push(o); }
  wiz.identOK = !!(ident
    && ((ident.login || "").trim() || (ident.orgs || []).length));
  wiz.owners = cands;
  wiz.defOwner = dflt || cands[0] || "";
}

async function doScan(folderInput) {
  const wiz = wizardState();
  const f = (folderInput.value || "").trim();
  if (!f) { banner("enter a folder path first"); return; }
  wiz.folder = f;
  let err = null;
  try {
    const r = await api("/projects/scan?path=" + encodeURIComponent(f));
    if (r.error) err = r.error;
    else {
      wiz.scan = r;
      wiz.sel = {};
      for (const it of r.items) wiz.sel[it.path] = !it.imported;
      if (!wiz.cat) wiz.cat = baseName(r.path);
      await loadOwnerCandidates(wiz);
    }
  } catch (e) { err = e.message; }
  // render() first, then banner() — render replaces root's children and
  // would wipe a banner shown before it
  render();
  if (err) banner(err);
}

function scanResults(wiz) {
  const items = wiz.scan.items || [];
  if (!items.length) {
    return h("p", { class: "muted" },
      "no subfolders found in " + wiz.scan.path);
  }
  const cbs = [];  // {cb, path} per row — refresh() syncs the visual tick
  const row = (it) => {
    const cb = h("input", {
      type: "checkbox", "aria-label": "import " + it.name,
      checked: wiz.sel[it.path] ? "" : null,
      // refresh is declared further down — the handler only runs after
      // scanResults has finished building, so the binding is live
      onchange: () => { wiz.sel[it.path] = cb.checked; refresh(); },
    });
    cbs.push({ cb, path: it.path });
    // Owner: a git origin is the truth — report it, never offer to
    // override it. No git remote -> the per-row dropdown (settings
    // default owner, your login, your orgs); with nothing discovered,
    // a free-text field keeps the wizard usable without a token.
    let ownerCell;
    if (it.github_remote) {
      ownerCell = h("span", { class: "chip green" },
        it.github_remote.split("/")[0] + " (git)");
    } else if (wiz.owners.length) {
      const cur = wiz.selOwner[it.path] || wiz.defOwner
        || wiz.owners[0] || "";
      ownerCell = h("select", {
        "aria-label": "owner for " + it.name,
        onchange: (e) => { wiz.selOwner[it.path] = e.target.value; },
      }, wiz.owners.map((o) => h("option", {
        value: o, selected: o === cur ? "" : null,
      }, o)));
    } else {
      ownerCell = h("input", {
        type: "text", style: "width:9em",
        value: wiz.selOwner[it.path] || "",
        placeholder: "owner", "aria-label": "owner for " + it.name,
        oninput: (e) => { wiz.selOwner[it.path] = e.target.value; },
      });
    }
    return h("tr", {},
      h("td", {}, cb),
      h("td", {}, it.name),
      h("td", { class: "muted" }, it.path),
      h("td", {},
        h("span", { class: "chip " + (it.is_git ? "green" : "dim") },
          it.is_git ? "git" : "no git"),
        it.github_remote
          ? h("span", { class: "chip dim" }, it.github_remote) : null),
      h("td", {}, ownerCell),
      h("td", {}, it.harnesses.length
        ? h("span", { class: "chip dim" }, it.harnesses.join(", ")) : "—"),
      h("td", {}, it.imported
        ? h("span", { class: "chip amber" }, "already imported") : "—"));
  };
  const allBtn = h("button", { class: "ghost", type: "button" }, "select all");
  allBtn.onclick = () => {
    for (const it of items) if (!it.imported) wiz.sel[it.path] = true;
    refresh();
  };
  const noneBtn = h("button", { class: "ghost", type: "button" }, "select none");
  noneBtn.onclick = () => {
    for (const it of items) wiz.sel[it.path] = false;
    refresh();
  };
  const countEl = h("span", { class: "muted" }, "");
  const importBtn = h("button", {
    type: "button", disabled: wiz.busy ? "" : null,
  }, "");
  importBtn.onclick = doImport;
  // local refresh: selection is per-row state, no full re-render needed —
  // the count and the import button's label track wiz.sel live (the
  // stableProjectsList pattern)
  const refresh = () => {
    // sync the checkboxes' visual state too — select all / select none
    // change wiz.sel, and without this the ticks on screen go stale
    for (const e of cbs) e.cb.checked = !!wiz.sel[e.path];
    const n = items.filter((it) => wiz.sel[it.path]).length;
    countEl.textContent = items.length + " subfolder"
      + (items.length === 1 ? "" : "s") + " · " + n + " selected";
    importBtn.textContent = wiz.busy
      ? "importing…" : "Import " + n + " selected";
  };
  // the table is built before the first refresh so the checkbox sync has
  // something to sync (row() populates cbs as it builds the rows)
  const tableEl = h("div", { class: "tblwrap" },
    h("table", {},
      h("tr", {},
        h("th", { scope: "col" }, ""), h("th", { scope: "col" }, "folder"),
        h("th", { scope: "col" }, "path"),
        h("th", { scope: "col" }, "git"),
        h("th", { scope: "col" }, "GitHub Owner"),
        h("th", { scope: "col" }, "harnesses"),
        h("th", { scope: "col" }, "registry")),
      items.map(row)));
  refresh();

  const catInput = h("input", {
    type: "text", value: wiz.cat, "aria-label": "category",
    oninput: (e) => { wiz.cat = e.target.value; },
  });
  const crBox = h("input", {
    type: "checkbox", "aria-label": "also create missing github repos",
    checked: wiz.createRepos ? "" : null,
    onchange: (e) => { wiz.createRepos = e.target.checked; },
  });

  return h("div", {},
    h("div", { class: "btnrow", style: "margin:6px 0" }, allBtn, noneBtn,
      countEl),
    tableEl,
    h("div", { class: "inlineform", style: "margin:10px 0 0" },
      h("label", { class: "f" }, "Category ", catInput),
      h("label", { class: "f" }, crBox,
        " create missing GitHub repos (private, empty)"),
      importBtn),
    h("p", { class: "hint" },
      "category defaults to the parent folder's name — override it with any "
      + "custom label. Owner: folders with a git origin are reported as "
      + "found and never touched; for the rest, pick the owner per row — "
      + "that is who the repo and the Issue Radar entry belong to. The box "
      + "creates the GitHub repo (private, empty) for non-git folders; "
      + "unchecked, the import just registers what is found."));
}

async function doImport() {
  const wiz = wizardState();
  const items = (wiz.scan.items || []).filter((it) => wiz.sel[it.path]);
  if (!items.length) { banner("select at least one subfolder"); return; }
  wiz.busy = true;
  render();
  let ok = null;
  try {
    const r = await api("/projects/bulk-import", {
      method: "POST",
      body: {
        folder: wiz.scan.path, category: wiz.cat,
        create_repos: !!wiz.createRepos,
        items: items.map((it) => ({
          path: it.path, name: it.name,
          // git-remote folders: the backend takes the origin, never the
          // pick. Non-git: the per-row dropdown (else the default owner,
          // else the backend falls back to the settings default).
          owner: it.github_remote ? ""
            : (wiz.selOwner[it.path] || wiz.defOwner || ""),
        })),
      },
    });
    wiz.results = r;
    // fresh results always show — a new import re-opens the results card
    // even if it was folded away earlier (the fold re-persists on toggle)
    state.resultsOpen = true;
    try { localStorage.setItem("siwb-results-open", "1"); } catch {}
    const rows = r.results || [];
    const n = rows.filter((x) => x.status === "imported").length;
    const nPend = rows.filter((x) => x.radar_pending).length;
    ok = "imported " + n + " project" + (n === 1 ? "" : "s") +
      " — categorised; radar tags the real repos" +
      (nPend ? " (" + nPend + " pending — no GitHub repo yet)" : "");
  } catch (e) { ok = null; wiz.err = e.message; }
  wiz.busy = false;
  // render() first, then banner() — render replaces root's children and
  // would wipe a banner shown before it
  render();
  if (ok) banner(ok, "ok");
  else if (wiz.err) banner(wiz.err);
}

function resultsTable(wiz) {
  const rows = wiz.results.results || [];
  const chip = (kind, text) => h("span", { class: "chip " + kind }, text);
  return h("div", { class: "tblwrap" },
    h("table", {},
      h("tr", {},
        h("th", { scope: "col" }, "project"),
        h("th", { scope: "col" }, "status"),
        h("th", { scope: "col" }, "category"),
        h("th", { scope: "col" }, "github repo"),
        h("th", { scope: "col" }, "issue radar"),
        h("th", { scope: "col" }, "crew"),
        h("th", { scope: "col" }, "note")),
      rows.map((r) => h("tr", {},
        h("td", {}, r.name),
        h("td", {}, chip(
          r.status === "imported" ? "green"
            : r.status === "skipped" ? "amber" : "red",
          r.status)),
        h("td", {}, r.category || "—"),
        h("td", {}, r.github_repo
          ? chip(r.github_repo.ok ? "green" : "amber",
                 r.github_repo.ok ? "ready" : "not created")
          : "—"),
        h("td", {}, r.radar
          ? chip("green", "registered · " + (r.radar.action || "ok"))
          : r.radar_pending ? chip("amber", "pending")
          : r.radar_error ? chip("red", "error") : "—"),
        h("td", {}, r.crew
          ? chip("green", r.crew.name || "crew")
          : r.crew_error ? chip("red", "error") : "—"),
        h("td", { class: "muted" },
          r.note
          || (r.github_repo && !r.github_repo.ok ? r.github_repo.note : "")
          || r.radar_note || r.radar_error || r.crew_error || "")))));
}

// --- STABLE: the GitHub clone importer (wizard) -------------------------------
// The sibling of the folder importer above. Discovers the repos the stored
// GitHub token can see (GET /github/repos), the user ticks the ones to
// bring local and picks where they land, and one button clones each repo
// and runs the ORDINARY import pipeline on the fresh checkout — registry,
// Issue Radar, crew — so owner/repo come from the real git origin, never
// a derived guess. The token is used for the clone itself only: origin is
// reset to the clean URL straight after, so no credential persists in
// .git/config, and git output that might echo it is scrubbed.
function cloneWizState() {
  if (!state.cwiz) state.cwiz = {
    dest: "", q: "", repos: null, sel: {},
    searching: false, cloning: false, results: null, err: null,
  };
  return state.cwiz;
}

const cwKey = (rp) => rp.owner + "/" + rp.name;

async function doFindRepos(qInput) {
  const cw = cloneWizState();
  cw.q = (qInput.value || "").trim();
  cw.searching = true; cw.err = null;
  render();
  try {
    const r = await api("/github/repos?q=" + encodeURIComponent(cw.q));
    cw.repos = r.repos || [];
    // default tick: everything not registered yet — the folder wizard's
    // "select what isn't imported" rule, repo edition. Registered repos
    // stay unticked but can be ticked individually: re-pointing a project
    // at a fresh clone is legitimate, and the import is idempotent.
    cw.sel = {};
    for (const rp of cw.repos) cw.sel[cwKey(rp)] = !rp.registered;
  } catch (e) { cw.repos = null; cw.err = e.message; }
  cw.searching = false;
  // render() first, then banner() — render replaces root's children and
  // would wipe a banner shown before it
  render();
  if (cw.err) banner(cw.err);
}

async function doCloneImport() {
  const cw = cloneWizState();
  const dest = (cw.dest || "").trim();
  if (!dest) { banner("enter where the clones should land first"); return; }
  cw.dest = dest;
  const repos = (cw.repos || []).filter((rp) => cw.sel[cwKey(rp)]);
  if (!repos.length) { banner("select at least one repo"); return; }
  cw.cloning = true; cw.err = null;
  render();
  let ok = null;
  try {
    const r = await api("/projects/clone-import", {
      method: "POST",
      body: {
        dest,
        repos: repos.map((rp) => ({ owner: rp.owner, repo: rp.name })),
      },
    });
    cw.results = r;
    const n = (r.results || [])
      .filter((x) => x.status === "imported").length;
    ok = "imported " + n + " repo" + (n === 1 ? "" : "s")
      + " — cloned, registered, in Issue Radar, crew stood up";
  } catch (e) { ok = null; cw.err = e.message; }
  cw.cloning = false;
  // render() first, then banner() — render replaces root's children and
  // would wipe a banner shown before it
  render();
  if (ok) banner(ok, "ok");
  else if (cw.err) banner(cw.err);
}

function cloneRepoTable(cw) {
  const repos = cw.repos || [];
  if (!repos.length) {
    return h("p", { class: "muted" },
      cw.q ? "no repos match \"" + cw.q + "\""
        : "no repos visible to the stored token");
  }
  const cbs = [];  // {cb, key} per row — refresh() syncs the visual tick
  const row = (rp) => {
    const k = cwKey(rp);
    const cb = h("input", {
      type: "checkbox", "aria-label": "clone " + k,
      checked: cw.sel[k] ? "" : null,
      // refresh is declared further down — the handler only runs after
      // cloneRepoTable has finished building, so the binding is live
      onchange: () => { cw.sel[k] = cb.checked; refresh(); },
    });
    cbs.push({ cb, key: k });
    return h("tr", {},
      h("td", {}, cb),
      h("td", {}, k),
      h("td", { class: "muted" }, rp.description || "—"),
      h("td", {}, rp.language
        ? h("span", { class: "chip dim" }, rp.language) : "—"),
      h("td", { class: "muted" }, shortTs(rp.pushed_at)),
      h("td", {},
        rp.registered
          ? h("span", { class: "chip green" }, "registered") : null,
        rp.private ? h("span", { class: "chip amber" }, "private") : null,
        rp.fork ? h("span", { class: "chip dim" }, "fork") : null,
        rp.archived ? h("span", { class: "chip dim" }, "archived") : null));
  };
  const allBtn = h("button", { class: "ghost", type: "button" }, "select all");
  allBtn.onclick = () => {
    for (const rp of repos) if (!rp.registered) cw.sel[cwKey(rp)] = true;
    refresh();
  };
  const noneBtn = h("button", { class: "ghost", type: "button" }, "select none");
  noneBtn.onclick = () => {
    for (const rp of repos) cw.sel[cwKey(rp)] = false;
    refresh();
  };
  const countEl = h("span", { class: "muted" }, "");
  const cloneBtn = h("button", {
    type: "button", disabled: cw.cloning ? "" : null,
  }, "");
  cloneBtn.onclick = doCloneImport;
  // local refresh: selection is per-row state — the count, the button
  // label and the checkboxes' visual ticks all track cw.sel live (the
  // scanResults pattern)
  const refresh = () => {
    // sync the checkboxes' visual state too — select all / select none
    // change cw.sel, and without this the ticks on screen go stale
    for (const e of cbs) e.cb.checked = !!cw.sel[e.key];
    const n = repos.filter((rp) => cw.sel[cwKey(rp)]).length;
    countEl.textContent = repos.length + " repos · " + n + " selected";
    cloneBtn.textContent = cw.cloning
      ? "cloning…" : "Clone & import " + n + " selected";
  };
  // the table is built before the first refresh so the checkbox sync has
  // something to sync (row() populates cbs as it builds the rows)
  const tableEl = h("div", { class: "tblwrap" },
    h("table", {},
      h("tr", {},
        h("th", { scope: "col" }, ""), h("th", { scope: "col" }, "repo"),
        h("th", { scope: "col" }, "description"),
        h("th", { scope: "col" }, "lang"),
        h("th", { scope: "col" }, "pushed"),
        h("th", { scope: "col" }, "flags")),
      repos.map(row)));
  refresh();

  return h("div", {},
    h("div", { class: "btnrow", style: "margin:6px 0" }, allBtn, noneBtn,
      countEl),
    tableEl,
    h("div", { class: "inlineform", style: "margin:10px 0 0" }, cloneBtn),
    h("p", { class: "hint" },
      "the destination folder is created if missing; each repo lands "
      + "inside it as its own subfolder. An existing checkout at that "
      + "path is reused, never re-cloned or touched. Clones register as "
      + "projects, join Issue Radar, and get their own crew; owner/repo "
      + "come from the real git origin, never a guess."));
}

function cloneResultsTable(cw) {
  const rows = cw.results.results || [];
  const chip = (kind, text) => h("span", { class: "chip " + kind }, text);
  const nImp = rows.filter((r) => r.status === "imported").length;
  const nFail = rows.filter((r) => r.status === "failed").length;
  return h("div", { style: "margin-top:10px" },
    h("div", { class: "btnrow" },
      h("strong", {}, "Clone results"),
      h("span", { class: "muted" }, cw.results.dest),
      nImp ? chip("green", nImp + " imported") : null,
      nFail ? chip("red", nFail + " failed") : null),
    h("div", { class: "tblwrap" },
      h("table", {},
        h("tr", {},
          h("th", { scope: "col" }, "repo"),
          h("th", { scope: "col" }, "clone"),
          h("th", { scope: "col" }, "status"),
          h("th", { scope: "col" }, "issue radar"),
          h("th", { scope: "col" }, "crew"),
          h("th", { scope: "col" }, "note")),
        rows.map((r) => h("tr", {},
          h("td", {}, r.owner + "/" + r.repo),
          h("td", {}, r.clone
            ? chip(r.clone === "cloned" ? "green" : "amber", r.clone)
            : "—"),
          h("td", {}, chip(
            r.status === "imported" ? "green"
              : r.status === "skipped" ? "amber" : "red",
            r.status)),
          h("td", {}, r.radar
            ? chip("green", "registered · " + (r.radar.action || "ok"))
            : r.radar_pending ? chip("amber", "pending")
            : r.radar_error ? chip("red", "error") : "—"),
          h("td", {}, r.crew
            ? chip("green", r.crew.name || "crew")
            : r.crew_error ? chip("red", "error") : "—"),
          h("td", { class: "muted" },
            r.note || r.radar_note || r.radar_error || r.crew_error || ""))))));
}

function cloneImporterCard() {
  const cw = cloneWizState();
  const destInput = h("input", {
    type: "text", class: "wizpath clonedest",
    placeholder: "C:\\path\\to\\clones-folder",
    value: cw.dest, "aria-label": "clone destination folder",
    oninput: (e) => { cw.dest = e.target.value; },
    onkeydown: (e) => { if (e.key === "Enter") doFindRepos(qInput); },
  });
  const qInput = h("input", {
    type: "text", placeholder: "filter: name, owner or description…",
    value: cw.q, "aria-label": "repo filter",
    onkeydown: (e) => { if (e.key === "Enter") doFindRepos(qInput); },
  });
  const findBtn = h("button", {
    type: "button", disabled: cw.searching ? "" : null,
  }, cw.searching ? "searching…" : "Find repos");
  findBtn.onclick = () => doFindRepos(qInput);

  const body = h("div", {});
  if (cw.repos) body.replaceChildren(cloneRepoTable(cw));
  else if (cw.err) body.replaceChildren(errBox(cw.err));

  const kids = [
    h("summary", {},
      h("span", { class: "tri" }),
      "GitHub Clone Importer",
      cw.repos ? h("span", { class: "chip dim" },
        cw.repos.length + " repos found") : null),
    h("p", { class: "muted" },
      "Discover the repos your GitHub token can see, tick the ones to "
      + "bring local, and one button clones them into the destination "
      + "folder and runs the full import: project registry, Issue Radar, "
      + "and a crew per repo."),
    h("div", { class: "inlineform", style: "margin:8px 0" },
      h("label", { class: "f" }, "Clone into ", destInput),
      qInput, findBtn),
    body,
  ];
  if (cw.results) kids.push(cloneResultsTable(cw));

  const det = h("details", {
    class: "card foldcard",
    open: state.cloneOpen ? "" : null,
  }, ...kids);
  det.ontoggle = () => {
    state.cloneOpen = det.open;
    try {
      localStorage.setItem("siwb-clone-open", det.open ? "1" : "0");
    } catch {}
  };
  return det;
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
// explicit skip and must not hold the project hostage forever. A project
// with no enabled steps is never "complete" — nothing is actually set up.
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
  // optional per-project provisioning: the picker is
  // the only place an approach gets chosen at create time; null = none.
  const approachSel = h("select", { name: "approach", "aria-label": "provisioning approach" },
    h("option", { value: "" }, "none — unprovisioned (default)"),
    h("option", { value: "config-emit" },
      "config-emit — emit the harness config into the project"),
    h("option", { value: "aidlc" },
      "aidlc — deploy the AIDLC scaffold from a source"),
    h("option", { value: "gas-city" },
      "gas-city — gc/bd rig setup + workflow verification "
      + "(only while NOT radar-connected)"));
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
      if (approach === "config-emit" || approach === "gas-city") {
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
  state.projForm = null;
  render();
}

/**
 * The one-page project console (WS3). A sticky header with status pills
 * over a dense grid of live cards — the whole project, no sub-tabs.
 * Everything read-only rides in ONE fetch (GET /projects/{id}/console);
 * /setup rides alongside for the NAMED pipeline steps (the console's own
 * steps carry ids only), and GitHub identities (best-effort) feed the
 * owner pick-list in the update drawer. Heavy editors live in lazy
 * drawers below the grid.
 */
function projectView() {
  const pid = state.project;
  const box = h("div", {}, loading("console"));
  Promise.all([
    api(`/projects/${pid}/console`),
    api(`/projects/${pid}/setup`).catch(() => null),
    api("/github/identity").catch(() => null),
  ])
    .then(([c, steps, ident]) => {
      const proj = c.project || {};
      const named = (steps && steps.length)
        ? steps : ((c.state || {}).steps || []);
      box.replaceChildren(
        h("div", { class: "chead" },
          h("button", {
            class: "ghost",
            onclick: () => { state.project = null; render(); },
          }, "← projects"),
          h("h2", { class: "cname" }, proj.name || pid),
          h("span", { class: "cpills" },
            Object.entries((c.state || {}).chips || {}).map(([k, v]) =>
              h("span", { class: "chip " + v, title: k + " status" }, k)),
            h("span", { class: "pid" }, pid))),
        h("div", { class: "cgrid" },
          h("div", { class: "card", style: "grid-column: 1 / -1" },
            h("h3", {}, "Setup pipeline"),
            h("p", { class: "muted" },
              "Run steps individually or in order; steps can be toggled "
              + "off to skip them (idempotent — safe to re-run). "
              + "git-baseline's status is verified live against GitHub, "
              + "not remembered."),
            pipelineView(named, pid)),
          radarCard(pid, c),
          repoCard(c),
          intelCard(c),
          provisionCard(pid, proj, c),
          configGenerateCard(pid, proj)),
        drawer("Update record", () => updForm(proj, ident)),
        drawer("Workflow (durable DAG)", workflowView),
        drawer("Danger zone", () => dangerCard(proj)));
    })
    .catch((e) => box.replaceChildren(errBox(e.message)));
  return box;
}

/** Lazy drawer: the body is built on first open only (never on a closed
 *  render), so heavy editors cost nothing until asked for. */
function drawer(title, makeBody) {
  const body = h("div", { class: "drawerbody" });
  const det = h("details", { class: "drawer" },
    h("summary", {}, title), body);
  let built = false;
  det.addEventListener("toggle", () => {
    if (det.open && !built) { built = true; body.replaceChildren(makeBody()); }
  });
  return det;
}

/** Issue Radar: the crew list, nothing else. Registration moved to the
 *  setup dashboard — the radar step's 'Register in Radar' button (one
 *  click: the repo's row in Issue Radar's config + one named crew, the
 *  importer's registration; the route refuses a repo GitHub says
 *  doesn't exist).
 *  The card folds away: the summary keeps the title + status chip
 *  visible when collapsed, the fold is a native <details> (no
 *  re-render, no refetch), and the fold state persists in localStorage
 *  — same pattern as the foreman panel. */
function radarCard(pid, c) {
  const r = c.radar || {};
  const crews = r.crews || [];
  const repo = (c.project || {}).repo || {};
  const det = h("details", {
    class: "card foldcard",
    open: state.radarOpen ? "" : null,
  },
    h("summary", {},
      h("span", { class: "tri" }),
      "Issue Radar",
      h("span", { class: "chip " + (r.connected ? "green" : "amber") },
        r.connected ? "connected" : "not connected"),
      crews.length
        ? h("span", { class: "chip dim" },
            crews.length + " crew" + (crews.length === 1 ? "" : "s"))
        : null),
    crews.length
      ? h("div", { class: "tblwrap" },
          h("table", {},
            h("tr", {}, h("th", { scope: "col" }, "crew"),
              h("th", { scope: "col" }, "agent"),
              h("th", { scope: "col" }, "model"),
              h("th", { scope: "col" }, "enabled"),
              h("th", { scope: "col" }, "max open")),
            crews.map((cr) => h("tr", {},
              h("td", {}, cr.name || cr.id),
              h("td", {}, cr.agent || "—"),
              h("td", {}, cr.model || "—"),
              h("td", {}, cr.enabled === false ? "no" : "yes"),
              h("td", {}, cr.max_open == null ? "—" : String(cr.max_open))))))
      : emptyBox("no crews on "
          + ((repo.owner || "?") + "/" + (repo.repo || "?")) + " yet — "
          + "the setup dashboard's 'Register in Radar' button stands one "
          + "up"));
  det.ontoggle = () => {
    state.radarOpen = det.open;
    try {
      localStorage.setItem("siwb-radar-open", det.open ? "1" : "0");
    } catch {}
  };
  return det;
}

/** Repo & git facts, straight from the folder on disk (read-only). */
function repoCard(c) {
  const d = c.detect;
  if (!d) {
    return h("div", { class: "card" },
      h("h3", {}, "Repo & git"),
      emptyBox("no project folder set — add one in Update record"));
  }
  if (d.error) {
    return h("div", { class: "card" },
      h("h3", {}, "Repo & git"), errBox(d.error));
  }
  const remotes = Object.entries(d.remotes || {});
  return h("div", { class: "card" },
    h("h3", {}, "Repo & git"),
    h("div", { class: "kv" },
      h("span", { class: "k" }, "folder"),
      h("span", { class: "v" }, h("code", {}, d.path))),
    h("div", { class: "kv" },
      h("span", { class: "k" }, "git"),
      h("span", { class: "v" },
        d.is_git
          ? h("span", { class: "chip green" }, "repo")
          : h("span", { class: "chip amber" }, "not git"),
        d.baseline ? h("span", { class: "pidmono" }, " " + d.baseline) : null)),
    h("div", { class: "kv" },
      h("span", { class: "k" }, "github"),
      h("span", { class: "v" },
        d.github_remote
          ? h("code", {}, d.github_remote)
          : h("span", { class: "muted" }, "no origin remote"))),
    h("div", { class: "kv" },
      h("span", { class: "k" }, "remotes"),
      h("span", { class: "v" },
        remotes.length
          ? remotes.map(([name, url]) => h("span", {
              class: "pidmono", style: "display: block",
            }, name + " → " + url))
          : h("span", { class: "muted" }, "none"))),
    h("div", { class: "kv" },
      h("span", { class: "k" }, "marker"),
      h("span", { class: "v" },
        d.marker
          ? h("span", { class: "chip green" }, "workbench marker")
          : h("span", { class: "chip dim" }, "none"))),
    h("div", { class: "kv" },
      h("span", { class: "k" }, "harnesses"),
      h("span", { class: "v" },
        Object.entries(d.harnesses || {}).map(([name, on]) =>
          h("span", { class: "chip " + (on ? "green" : "dim") }, name)))));
}/** Bounded project intelligence: what's on disk, what runs here. Never
 *  fake-green — every detection names the marker or tool that proved it. */
function intelCard(c) {
  const it = c.intel;
  if (!it) {
    return h("div", { class: "card" },
      h("h3", {}, "Project intelligence"),
      emptyBox("no project folder set"));
  }
  if (it.error || !it.exists) {
    return h("div", { class: "card" },
      h("h3", {}, "Project intelligence"),
      errBox(it.error || "folder not found"));
  }
  const walk = it.walk || {};
  const exts = it.extensions || {};
  const top = it.top || [];
  const eco = it.ecosystems || {};
  const ecoBlock = (title, e, tail) => h("div", { class: "eco" },
    h("div", { class: "eh" },
      h("b", {}, title),
      h("span", { class: "chip " + (e && e.detected ? "green" : "dim") },
        e && e.detected ? "detected" : "absent"),
      tail || null),
    e && e.markers && e.markers.length
      ? h("ul", {}, e.markers.map((m) => h("li", {}, m)))
      : null);
  const tool = (t) => !t
    ? h("span", { class: "muted" }, "?")
    : h("span", { class: "muted" },
        t.on_path
          ? ("on PATH" + (t.version ? " · " + t.version : "")
             + (t.note ? " · " + t.note : ""))
          : "not on PATH");
  const gc = eco.gas_city || {};
  return h("div", { class: "card" },
    h("h3", {}, "Project intelligence"),
    h("div", { class: "kv" },
      h("span", { class: "k" }, "scanned"),
      h("span", { class: "v" },
        String(walk.files || 0) + " files"
        + (walk.truncated ? " (capped)" : "")
        + " · depth-capped, heavy dirs skipped")),
    top.length ? h("div", { class: "kv" },
      h("span", { class: "k" }, "top level"),
      h("span", { class: "v" },
        top.map((t) => h("span", {
          class: "chip dim",
          title: t.kind + (t.bytes != null ? " · " + t.bytes + " B" : ""),
        }, t.name)),
        it.top_truncated ? h("span", { class: "muted" }, " …truncated") : null))
      : null,
    Object.keys(exts).length ? h("div", { class: "kv" },
      h("span", { class: "k" }, "extensions"),
      h("span", { class: "v" },
        Object.entries(exts).map(([e, n]) =>
          h("span", { class: "chip dim" }, e + " ×" + n))))
      : null,
    h("h4", {}, "Ecosystems"),
    ecoBlock("AIDLC", eco.aidlc, tool(eco.aidlc && eco.aidlc.tool)),
    ecoBlock("Beads", eco.beads, null),
    ecoBlock("Gas City", gc,
      h("span", {}, tool(gc.tool_gc), " ", tool(gc.tool_bd))),
    gc.rigs && gc.rigs.length
      ? h("ul", {}, gc.rigs.map((r) => h("li", {}, r)))
      : (gc.rig_note
          ? h("p", { class: "muted", style: "margin: 4px 0 0" }, gc.rig_note)
          : null));
}

/**
 * Project Setup Health Check Dashboard — the FIRST card of the stable
 * project view (a project's own view on the Stable channel). A fold card
 * (the house <details> pattern): the summary keeps the title and live
 * status chips visible when folded away. The fold default is computed from
 * the live step states, never stored: ALL checks green (every enabled step
 * done) -> collapsed by default, so a healthy project's overview stays
 * tight; anything less -> open, so whatever needs attention greets you.
 * Toggling is pure DOM (native <details>), like the other fold cards; the
 * next re-render (after a run check etc.) recomputes the default from the
 * fresh states. Its stepper is the shared pipelineView in dashboard mode:
 * per-step Validate labels (no disable toggle) and the repo & git facts
 * injected as indented rows under each step (see stepFacts). The
 * Experimental console keeps its own plain Setup pipeline card — left
 * there deliberately, to be built out incrementally.
 */
function healthDashboard(steps, pid, c, ident) {
  const all = steps || [];
  const enabled = all.filter((s) => s.enabled !== false);
  const done = enabled.filter((s) => s.status === "done").length;
  const skipped = all.length - enabled.length;
  const allGreen = enabled.length > 0 && done === enabled.length;
  // A GREEN step gets NO button: if it's set up, it IS set up. The
  // git-baseline step keeps its button only while the live check is
  // red — and that button is the REAL remediation: it creates the
  // missing repo on GitHub, commits what's on disk and pushes. And it
  // asks WHERE the repo goes first (owner pick-list) — the record's
  // owner may be a silently-applied default, and a repo created in the
  // wrong org is the failure worth guarding. The radar step's button
  // was never a validate either: it IS the registration — 'Register in
  // Radar' (the repo's row in Issue Radar's config + one named crew,
  // the same registration the importer performs). While the GitHub
  // side is affirmatively red the register button is disabled: Issue
  // Radar only watches real repos (the route refuses a definitive 404
  // too — the button just doesn't offer a click that would fail).
  const ghStep = all.find((s) => s.id === "git-baseline");
  const ghFix = !ghStep || ghStep.status !== "done";
  const ghRed = !!ghStep && ghStep.enabled !== false
    && ghStep.status !== "done";
  const radarStep = all.find((s) => s.id === "radar-onboard");
  const radarHide = !radarStep || radarStep.status === "done"
    || radarStep.enabled === false;
  const regBtn = h("button", {
    title: ghRed
      ? "GitHub says the repo isn't there yet — run 'Fix GitHub Setup' "
        + "first; Issue Radar only watches real repos"
      : "one click: the repo's row in Issue Radar's config + one named "
        + "crew — the importer's registration; refused when GitHub says "
        + "the repo doesn't exist",
  }, "Register in Radar");
  if (ghRed) regBtn.disabled = true;
  regBtn.onclick = async () => {
    regBtn.disabled = true;
    try {
      const out = await api("/projects/" + pid + "/radar/register",
        { method: "POST" });
      // render() first, then banner() — render replaces root's children;
      // the re-fetch re-reads the registry, so the chip turns green only
      // if the write actually stuck
      render();
      const parts = [out.note || ("registered " + out.owner + "/" + out.repo)];
      if (out.crew && out.crew.note) parts.push(out.crew.note);
      if (out.crew_error) parts.push(out.crew_error);
      banner(parts.join(" · "), out.crew_error ? "warn" : "ok");
    } catch (e) { banner(e.message); regBtn.disabled = false; }
  };
  return h("details", {
    class: "card foldcard",
    style: "grid-column: 1 / -1",
    open: allGreen ? null : "",
  },
    h("summary", {},
      h("span", { class: "tri" }),
      "Project Setup Health Check Dashboard",
      allGreen
        ? h("span", { class: "chip green" }, "all green")
        : h("span", { class: "chip amber" },
            done + "/" + enabled.length + " done"),
      skipped
        ? h("span", { class: "chip dim",
            title: "step(s) toggled off — skipped, don't block setup" },
            skipped + " skipped")
        : null),
    h("p", { class: "muted" },
      ghFix
        ? "The GitHub side isn't verified yet — 'Fix GitHub Setup' does "
          + "the real work: it asks which owner and repo name the repo "
          + "should go under and which visibility it should get (private, "
          + "public or internal — nothing is created until you confirm), "
          + "then creates it on GitHub if it's missing, commits what's "
          + "on disk and pushes (idempotent, safe to re-run). Until the "
          + "repo is real, the radar step stays pending — 'Register in "
          + "Radar' refuses a repo GitHub says doesn't exist. The "
          + "indented rows carry the repo & git facts exactly as the "
          + "folder on disk reports them."
        : radarHide
          ? "A green step needs no button — if it's set up, it IS set "
            + "up. The indented rows carry the repo & git facts exactly "
            + "as the folder on disk reports them; git-baseline's status "
            + "is verified live against GitHub, not remembered."
          : "The GitHub side is verified — no button there; a green "
            + "check needs no button. The radar step's one action is "
            + "'Register in Radar': the repo's row in Issue Radar's "
            + "config plus one named crew — the same registration the "
            + "importer performs. The indented rows carry the repo & "
            + "git facts exactly as the folder on disk reports them."),
    pipelineView(all, pid, {
      // a green step gets NO button at all; red GitHub keeps the
      // owner-asked remediation flow; an unconnected radar step keeps
      // the registration itself (hidden once connected or skipped)
      hide: { "git-baseline": !ghFix, "radar-onboard": radarHide },
      actions: {
        ...(ghFix
          ? { "git-baseline": () => gitFixFlow(pid, c.project || {}, ident) }
          : {}),
        "radar-onboard": () => h("div", { class: "pacts btnrow" }, regBtn),
      },
      hideDisable: true,
      facts: (s) => stepFacts(s, c),
    }));
}

/**
 * The indented facts row under a stepper step: the repo & git detection —
 * the same read-only facts the Experimental console's Repo & git card
 * reports — tucked under the step it informs, so the dashboard shows the
 * folder's current state without a separate section. The radar step gets
 * the record's crew + registration facts instead.
 */
function stepFacts(s, c) {
  const kv = (k, ...vs) => h("div", { class: "kv" },
    h("span", { class: "k" }, k),
    h("span", { class: "v" }, ...vs));
  if (s.id === "git-baseline") {
    const d = c && c.detect;
    if (!d) {
      return h("div", { class: "pfacts" },
        h("span", { class: "muted" },
          "no project folder set — nothing on disk to validate"));
    }
    if (d.error) return h("div", { class: "pfacts err" }, d.error);
    const remotes = Object.entries(d.remotes || {});
    return h("div", { class: "pfacts" },
      kv("folder", h("code", {}, d.path)),
      kv("git",
        d.is_git
          ? h("span", { class: "chip green" }, "repo")
          : h("span", { class: "chip amber" }, "not git"),
        d.baseline ? h("span", { class: "pidmono" }, " " + d.baseline)
                   : null),
      kv("github",
        d.github_remote
          ? h("code", {}, d.github_remote)
          : h("span", { class: "muted" }, "no origin remote")),
      kv("remotes", remotes.length
        ? remotes.map(([name, url]) => h("span", {
            class: "pidmono", style: "display: block",
          }, name + " → " + url))
        : h("span", { class: "muted" }, "none")),
      kv("marker",
        d.marker
          ? h("span", { class: "chip green" }, "workbench marker")
          : h("span", { class: "chip dim" }, "none")),
      kv("harnesses",
        Object.entries(d.harnesses || {}).map(([name, on]) =>
          h("span", { class: "chip " + (on ? "green" : "dim") }, name))));
  }
  if (s.id === "radar-onboard") {
    const r = ((c && c.project) || {}).radar || {};
    return h("div", { class: "pfacts" },
      kv("crew", r.crew ? h("span", {}, r.crew)
                        : h("span", { class: "muted" }, "none set")),
      kv("radar",
        r.registered
          ? h("span", { class: "chip green" }, "on")
          : h("span", { class: "chip amber" }, "off")));
  }
  return null;
}

/** Banner the REAL outcome of a setup/run: a step that didn't reach
 *  "done" (e.g. an unconfigured provisioning approach) must never
 *  masquerade as a green success. failed -> red, ran-but-stalled ->
 *  amber, done-with-notes -> ok. Shared by the plain stepper run and
 *  the remediation flow, which must report identically. */
function bannerStepResults(out) {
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
}

/**
 * The setup pipeline as a vertical stepper: status rail + dot per step,
 * name / id / status chip, note underneath, and — when `pid` is given —
 * run and disable actions on the right. Read-only when pid is null.
 * `opts` (all optional) restyles it per caller WITHOUT touching the
 * Experimental console's plain usage: { labels: {stepId: runButtonLabel},
 * titles: {stepId: runButtonTooltip}, actions: {stepId: step -> node},
 * hideDisable, facts: step -> node } — the Stable health dashboard uses
 * all five (per-step Fix/Validate labels + tooltips, the git-baseline
 * owner-asked remediation flow while red, no disable toggle, and the
 * repo & git facts injected as indented rows under each step).
 */
function pipelineView(steps, pid, opts) {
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
      bannerStepResults(out);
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
        s.note ? h("div", { class: "pnote" }, s.note) : null,
        (opts && opts.facts) ? opts.facts(s) : null),
      pid ? ((opts && opts.hide && opts.hide[s.id]) ? null
        : (opts && opts.actions && opts.actions[s.id])
          ? opts.actions[s.id](s)
          : h("div", { class: "pacts btnrow" },
            h("button", { onclick: runStep(s),
              title: (opts && opts.titles && opts.titles[s.id]) || null },
              (opts && opts.labels && opts.labels[s.id]) || "run check"),
            (opts && opts.hideDisable) ? null
              : h("button", { class: "ghost",
                  onclick: toggleStep(s, enabled) },
                  enabled ? "disable" : "enable"))) : null);
  }));
}

/**
 * The GitHub remediation WITH THE OWNER ASKED — never assumed. The fix
 * creates a repo on GitHub under an owner, and the record's owner may be
 * a silently-applied settings default or an inferred slug; creating under
 * the wrong org is exactly the failure worth guarding. So the button
 * opens a panel that states the precise target, offers every discovered
 * identity (and the record's owner, preselected) as a pick, lets the repo
 * name AND the visibility (private / public / internal) be chosen,
 * previews the live target, and only then writes the chosen owner/repo to
 * the record and runs the step. No identities in hand (no token / API
 * down) -> a plain text owner field.
 */
function gitFixFlow(pid, proj, ident) {
  const repo = proj.repo || {};
  const recOwner = (repo.owner || "").trim();
  const wrap = h("div", { class: "pacts btnrow" });
  const openBtn = h("button", {
    title: "creates the repo on GitHub if it's missing, commits what's on "
      + "disk and pushes — asks which owner, repo name and visibility "
      + "first; never clobbers an existing origin remote",
    onclick: () => wrap.replaceChildren(panel()),
  }, "Fix GitHub Setup");
  const panel = () => {
    // candidates: the record's owner always (it's the preselected
    // target, even when no identity list confirms it), then the
    // authenticated login and the user's orgs from OAuth. The pick-list
    // only makes sense WITH identities to pick from — no token / API
    // down -> a plain text owner field instead.
    const cands = [];
    const push = (o) => {
      o = (o || "").trim();
      if (o && !cands.includes(o)) cands.push(o);
    };
    push(recOwner);
    if (ident) { push(ident.login); (ident.orgs || []).forEach(push); }
    const ownerField = ident && cands.length
      ? h("select", { "aria-label": "GitHub owner" },
          cands.map((v) => h("option",
            { value: v, selected: v === recOwner ? "" : null }, v)))
      : h("input", { type: "text", "aria-label": "GitHub owner",
          value: recOwner });
    const repoIn = h("input", { type: "text", "aria-label": "GitHub repo name",
      value: repo.repo || proj.id || "" });
    // visibility is chosen at creation and nowhere else: an existing repo
    // is reused as-is. Private is the preselected safe default; internal
    // only exists for org repos on GitHub Enterprise — GitHub rejects it
    // elsewhere and the error surfaces verbatim.
    const visSel = h("select", { "aria-label": "Repository visibility" },
      h("option", { value: "private", selected: "" }, "private"),
      h("option", { value: "public" }, "public"),
      h("option", { value: "internal" }, "internal"));
    const target = h("span", { class: "hint" });
    const confirmBtn = h("button", { disabled: "" }, "create & push");
    const refresh = () => {
      const o = (ownerField.value || "").trim();
      const r = (repoIn.value || "").trim();
      target.replaceChildren(document.createTextNode(o && r
        ? "target: " + o + "/" + r + " (created " + visSel.value + ")"
          + " — nothing is created until you confirm; the record's "
          + "owner/repo are corrected first"
        : "owner and repo name are both required"));
      confirmBtn.disabled = !(o && r);
    };
    ownerField.addEventListener("change", refresh);
    ownerField.addEventListener("input", refresh);
    repoIn.addEventListener("input", refresh);
    visSel.addEventListener("change", refresh);
    confirmBtn.onclick = async () => {
      confirmBtn.disabled = true;
      try {
        const o = ownerField.value.trim();
        const r = repoIn.value.trim();
        // the step runs against the RECORD, so the chosen owner/repo go
        // there first — a correction made here is what gets created
        if (o !== recOwner || r !== (repo.repo || "")) {
          await api(`/projects/${pid}/update`,
            { method: "POST", body: { owner: o, repo: r } });
        }
        const out = await api(`/projects/${pid}/setup/run`,
          { method: "POST",
            body: { step: "git-baseline", visibility: visSel.value } });
        render();
        bannerStepResults(out);
      } catch (e) { banner(e.message); confirmBtn.disabled = false; }
    };
    refresh();
    return h("div", { class: "inlineform" },
      h("span", { class: "muted" },
        "confirm where the repo goes before anything is created:"),
      h("label", { class: "f" }, "GitHub owner ", ownerField),
      h("label", { class: "f" }, "repo name ", repoIn),
      h("label", { class: "f" }, "visibility ", visSel),
      h("span", { class: "hint" },
        "private — only you and people you grant access (the safe "
        + "default); public — visible to anyone; internal — organisation "
        + "repos only, needs GitHub Enterprise"),
      target,
      h("div", { class: "btnrow" },
        confirmBtn,
        h("button", { class: "ghost", "aria-label": "cancel",
          onclick: () => wrap.replaceChildren(openBtn) }, "cancel")));
  };
  wrap.append(openBtn);
  return wrap;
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

/**
 * Loadout + harness selection + generation, on one card. The loadout and
 * harness chips persist to the project record; generate is a per-run
 * override on top of the selection (preview first, then write + commit).
 */
function configGenerateCard(pid, proj) {
  const box = h("div", { class: "card" }, loading("config"));
  Promise.all([api("/loadouts"), harnessList()])
    .then(([loadouts, specs]) => {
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

      // harness selection — persisted on the project record; the generate
      // chips below default to it (an explicit pick there is per-run only)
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

      // generate: preview exactly what lands where, then write + commit
      const preview = h("div", {});
      const confirmSlot = h("span", { class: "btnrow" });
      const runBtn = h("button", { disabled: "disabled" }, "preview first");
      let lastPlan = null;
      const doPreview = async () => {
        if (!chosen.size) { banner("pick at least one harness"); return; }
        preview.replaceChildren(loading("preview"));
        runBtn.disabled = true;
        runBtn.textContent = "preview first";
        lastPlan = null;
        try {
          const plan = await api("/generate/preview", {
            method: "POST",
            body: { project: proj.id, harnesses: [...chosen] },
          });
          lastPlan = plan;
          preview.replaceChildren(
            h("h4", {}, "Generate preview"),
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
            h("div", { class: "btnrow" }, runBtn, confirmSlot));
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
                body: { project: pid, harnesses: lastPlan.harnesses },
              });
              banner("generated: " + r.written.length + " files" +
                (r.committed ? " (committed)" : ""), "ok");
              render();
            } catch (e) { banner(e.message); }
          }));
      };

      box.replaceChildren(
        h("h3", {}, "Loadout & harnesses"),
        h("label", { class: "f" }, "Loadout ", loSel, " ", saveLo),
        h("h4", {}, "Target harnesses"),
        harnessChips(specs, chosen),
        h("div", { class: "btnrow" }, saveH,
          h("span", { class: "muted" },
            chosen.size ? "" : "empty selection falls back to universal")),
        h("h4", {}, "Generate harness files"),
        h("p", { class: "muted" },
          "Compose the loadout into harness-specific files — the chips "
          + "default to the project's own selection; preview shows exactly "
          + "what lands where, writing commits to git."),
        h("div", { class: "btnrow" },
          h("button", { onclick: doPreview }, "preview")),
        preview);
    })
    .catch((e) => box.replaceChildren(errBox(e.message)));
  return box;
}/**
 * Provisioning: pick the approach, save it on the record, run it on demand.
 * The live status comes from the console fetch (c.provision) — no second
 * round-trip; save/run re-render the whole console so nothing goes stale.
 */
function provisionCard(pid, proj, c) {
  const prov = proj.provisioning || {};
  const approachSel = h("select", { "aria-label": "provisioning approach" },
    h("option", { value: "" }, "none — unprovisioned"),
    h("option", { value: "config-emit" },
      "config-emit — emit the harness config into the project"),
    h("option", { value: "aidlc" },
      "aidlc — deploy the AIDLC scaffold from a source"),
    h("option", { value: "gas-city" },
      "gas-city — gc/bd rig setup + workflow verification "
      + "(only while NOT radar-connected)"));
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

  const saveBtn = h("button", {}, "Save provisioning");
  saveBtn.onclick = async () => {
    const approach = approachSel.value;
    let block = null;
    if (approach === "config-emit" || approach === "gas-city") {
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
      await api(`/projects/${pid}/update`, {
        method: "POST", body: { provisioning: block },
      });
      // render() first, then banner() — render replaces root's children
      render();
      banner(block ? "provisioning set: " + block.approach
        : "provisioning removed (unprovisioned)", "ok");
    } catch (e) { banner(e.message); }
  };

  // provisioning is NOT a setup step anymore: this dedicated route runs
  // the configured approach and returns a single {status, note}.
  const runBtn = h("button", { class: "ghost" }, "Run provisioning");
  runBtn.onclick = async () => {
    runBtn.disabled = true;
    try {
      const r = await api(`/projects/${pid}/provision/run`,
        { method: "POST" });
      render();
      banner("provisioning: " + (r.status || "?")
        + (r.note ? " — " + r.note : ""),
        r.status === "done" ? "ok" : r.status === "failed" ? "error" : "warn");
    } catch (e) { banner(e.message); }
    finally { runBtn.disabled = false; }
  };

  return h("div", { class: "card" },
    h("h3", {}, "Provisioning"),
    h("p", { class: "muted" },
      "Optional per-project configuration — none means unprovisioned. "
      + "config-emit writes the loadout/harness config into the project "
      + "folder; aidlc deploys a scaffold from a per-project source; "
      + "gas-city sets up a gc/bd rig and is only offered while the "
      + "project is NOT connected in Issue Radar (the live check decides "
      + "— a radar-connected project refuses the run)."),
    h("label", { class: "f" }, "Approach ", approachSel),
    aidlcFields,
    h("div", { class: "btnrow" }, saveBtn, runBtn),
    h("h4", {}, "Live status"),
    provisionStatus(c.provision || {}));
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

/** Danger zone: drop the record; the folder's fate is always stated. */
function dangerCard(proj) {
  return h("div", {},
    h("p", { class: "muted" },
      "Drops the record from the workbench. The local folder is never "
      + "touched unless you explicitly choose to delete it — that takes "
      + "typing the project id."),
    removeFlow(proj.id, proj.path, async (deleteFiles) => {
      const r = await api(`/projects/${proj.id}/remove`, {
        method: "POST", body: { delete_files: deleteFiles } });
      // render() first, then banner() — render replaces root's children
      state.project = null;
      state.tab = state.experimental ? "experimental" : "stable";
      state.expSub = "projects";
      render();
      banner("removed " + (r.name || r.removed) + " — " + r.files, "ok");
    }));
}

// --- workflow (durable DAG) ----------------------------------------------------
function workflowView() {
  const box = h("div", {}, loading("workflow"));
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
        : "no model selected — Settings → AI Agent Endpoint Settings";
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
  // The github section as last loaded/saved — the Authorize button's
  // implicit save compares the form's Client ID against this
  let savedGithub = {};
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
  // The device flow reads the Client ID from SAVED settings — typing one
  // and clicking Authorize without Save first would 400 ("no github
  // client_id"). Persist the GitHub card first when the form holds an id
  // the store doesn't know yet, so Authorize just works. The settings
  // POST merges per top-level key, so only settings.github is touched
  // (workflow / experimental / oauth.port stay put). Skipped when the
  // raw JSON box is the source of truth (rawDirty) — saved settings win.
  const persistGithubIfNeeded = async () => {
    if (rawDirty) return;
    const cid = (in0["github.client_id"].value || "").trim();
    if (!cid || cid === String(savedGithub.client_id || "").trim()) return;
    const section = {
      client_id: cid,
      scope: in0["github.scope"].value || "repo",
      token_file: ghTokFile,
      default_owner: (in0["github.default_owner"].value || "").trim(),
    };
    await api("/settings", { method: "POST", body: { github: section } });
    savedGithub = section; // the merge wrote exactly these keys
    banner("Client ID saved — proceeding to Authorize", "ok");
    checkSetup(); // the setup banner's GitHub item follows the saved id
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
      await persistGithubIfNeeded();
      if (gen !== devGen) return;  // a newer attempt owns the UI now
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
          // the banner's GitHub item dies with the token
          checkSetup();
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
            checkSetup();  // the setup banner's GitHub item returns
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
    field("Client ID", "github.client_id", input("text", "register a GitHub OAuth App"),
      "OAuth App client id (repo scope) — REQUIRED: both OAuth flows "
      + "refuse without one. Register an app per the reminder below and "
      + "paste its id here."),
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

  // "AI Agent Endpoint Settings" — the LLM model + inference endpoint the
  // foreman, llm nodes and the model list read from. Named for what it
  // configures, not for the durable-DAG workflow engine (which keeps its
  // own drawer in the Experimental console).
  const wf = h("div", { class: "card" },
    h("h3", {}, "AI Agent Endpoint Settings"),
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
  // The master switch for the Experimental channel. Off by default: the
  // app opens on the Stable channel (the Issue Radar project importer);
  // turning this on adds the Experimental tab with every pre-existing
  // feature behind it.
  const expCard = h("div", { class: "card" },
    h("h3", {}, "Experimental"),
    h("label", { class: "f" }, "Enable experimental features ",
      reg("experimental", h("input", {
        type: "checkbox", "aria-label": "enable experimental features",
      }))),
    h("p", { class: "hint" },
      "off by default — the app opens on the Stable channel (the Issue "
      + "Radar project importer). Turning this on adds the Experimental "
      + "tab, where every pre-existing feature lives: the project "
      + "registry, the library, and the foreman."));
  const adv = h("details", {},
    h("summary", {}, "Advanced — raw JSON"),
    raw);

  const box = h("div", { class: "cards" }, gh, expCard,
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
    savedGithub = s.github || {};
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
        experimental: !!in0["experimental"].checked,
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
      // the experimental switch changes the topbar itself: adopt it and
      // re-render (banner after render — render replaces root's children)
      state.experimental = !!doc.experimental;
      render();
      banner("saved", "ok");
      rawDirty = false;
      // the Authorize implicit-save compares against the last-saved
      // github section — keep it in step with what was just written
      savedGithub = doc.github || {};
      // re-evaluate the setup banner against what was just saved (DOM
      // surgery only — the toast and the form survive)
      checkSetup();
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
  // Bootstrap: the Experimental channel exists only when the settings
  // toggle is on — fetch it once, then re-render if it changed anything.
  api("/settings").then((s) => {
    const on = !!(s && s.experimental);
    if (on !== state.experimental) { state.experimental = on; render(); }
  }).catch(() => {}); // no backend yet: stay on the Stable channel
  // the app-setup check: banner at the top while GitHub OAuth / an LLM
  // model is missing (see checkSetup)
  checkSetup();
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
