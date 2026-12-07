// SI Workbench — v0.1 tab shell (WS1 1a). Plain DOM, zero dependencies.
// Kiro Crew page bundle: the host injects React/lucide-react on
// window.__kirocrew_modules before import and renders the default-exported
// component. The component mounts this vanilla app into its own container.
// Talks to the backend only through the gateway proxy
// (/apps/si-crewapp-workbench/api/*) — no CORS, no direct ports (PLAN §9).
// For local dev (dev.html), set window.SI_WORKBENCH_API before load.
const API = window.SI_WORKBENCH_API || "/apps/si-crewapp-workbench/api";
const state = { tab: "projects", project: null, subtab: "overview" };

let root = null;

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
  const el = h("div", { class: `banner ${kind}` }, msg);
  root.prepend(el);
  setTimeout(() => el.remove(), 6000);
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
      min-height: 100%;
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
      animation: siwb-fade-up .55s cubic-bezier(.22,1,.36,1) both;
    }
    .siwb .topbar { display: flex; gap: 8px; align-items: center; margin-bottom: 18px; }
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
    .siwb .st-done, .siwb .st-closed { color: #4ade80; text-shadow: 0 0 8px rgba(74,222,128,.35); }
    .siwb .st-failed { color: #f87171; }
    .siwb .st-needs-run, .siwb .st-ready, .siwb .st-claimed, .siwb .st-review { color: #fbbf24; }
    .siwb .muted { color: #64748b; }
    .siwb .banner { padding: 10px 14px; border-radius: 10px; margin-bottom: 10px; font-size: 13px; animation: siwb-fade-up .3s ease both; }
    .siwb .banner.error { background: rgba(248,113,113,.1); border: 1px solid rgba(248,113,113,.45); color: #fca5a5; box-shadow: 0 0 14px rgba(248,113,113,.18); }
    .siwb .banner.ok { background: rgba(74,222,128,.1); border: 1px solid rgba(74,222,128,.45); color: #86efac; box-shadow: 0 0 14px rgba(74,222,128,.18); }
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
    @media (prefers-reduced-motion: reduce) {
      .siwb, .siwb .banner { animation: none !important; }
      .siwb .card, .siwb .tab, .siwb button, .siwb input[type=text] { transition: none !important; }
    }
  `;
  document.head.append(s);
}

// --- views ------------------------------------------------------------------
function render() {
  root.replaceChildren(
    topbar(),
    state.project ? projectView() : tabView(),
  );
}

function topbar() {
  const tabs = ["projects", "library", "fleet", "settings"];
  return h("header", { class: "topbar" },
    h("span", { class: "logo" }, "SI Workbench"),
    h("nav", {}, tabs.map((t) =>
      h("button", {
        class: "tab" + (!state.project && state.tab === t ? " on" : ""),
        onclick: () => { state.tab = t; state.project = null; render(); },
      }, t)))
  );
}

function tabView() {
  if (state.tab === "projects") return projectsTab();
  if (state.tab === "library") return libraryTab();
  if (state.tab === "fleet") return fleetTab();
  return settingsTab();
}

function placeholder(name, note) {
  return h("div", { class: "card" },
    h("h3", {}, name),
    h("p", { class: "muted" }, note +
      ". Nothing to show yet — see PLAN.md §8 workstreams."));
}

function field(name, label, required = false) {
  return h("label", { class: "f" }, label + " ",
    h("input", { type: "text", name, required: required || null }));
}

function projectsTab() {
  const list = h("div", {}, h("p", { class: "muted" }, "loading…"));
  api("/projects")
    .then((ps) => list.replaceChildren(ps.length ? table(ps)
      : h("p", { class: "muted" },
          "no projects yet — create or import one above.")))
    .catch((e) => list.replaceChildren(
      h("p", { class: "muted" },
        "no backend reachable (" + e.message + ") — in dev, start " +
        "`python backend/main.py --dev` and set window.SI_WORKBENCH_API.")));

  const newForm = h("form", {
    class: "card",
    onsubmit: async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const p = await api("/projects", {
          method: "POST",
          body: {
            name: fd.get("name"), path: fd.get("path"),
            owner: fd.get("owner"), repo: fd.get("repo"),
            crew: fd.get("crew"), radar: fd.get("radar") === "on",
          },
        });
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
    h("button", {}, "Create"));

  const importForm = h("form", {
    class: "card",
    onsubmit: async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const r = await api("/projects/import", {
          method: "POST", body: { path: fd.get("path") },
        });
        banner("imported → " + r.project, "ok");
        openProject(r.project);
      } catch (err) { banner(err.message); }
    },
  },
    h("h3", {}, "Import existing"),
    field("path", "Folder to import", true),
    h("p", { class: "muted" },
      "Detects git/remote/radar/ledger/harness state, creates the project, " +
      "plans only the missing steps."),
    h("button", {}, "Detect + import"));

  return h("div", {}, h("div", { class: "cards" }, newForm, importForm), list);
}

function table(ps) {
  const row = (p) => h("tr", {
    class: "click",
    onclick: () => openProject(p.id),
  },
    h("td", {}, p.name),
    h("td", {}, p.type),
    h("td", {}, [p.repo.owner, p.repo.repo].filter(Boolean).join("/") || "—"),
    h("td", {}, p.radar.registered ? "radar on" : "radar off"),
    h("td", { class: "muted" }, p.steps.map((s) => s.status).join(" · ")),
    h("td", { class: "muted" }, p.updated || p.created));
  return h("div", { class: "card" },
    h("table", {},
      h("tr", {}, h("th", {}, "name"), h("th", {}, "type"), h("th", {}, "repo"),
        h("th", {}, "radar"), h("th", {}, "steps"), h("th", {}, "updated")),
      ps.map(row)));
}

function openProject(id) {
  state.project = id;
  state.subtab = "overview";
  render();
}

function projectView() {
  const subs = ["overview", "setup", "work", "issues", "generate", "workflow"];
  return h("div", {},
    h("div", { class: "subbar" },
      h("button", {
        class: "tab",
        onclick: () => { state.project = null; render(); },
      }, "← projects"),
      subs.map((s) =>
        h("button", {
          class: "tab" + (state.subtab === s ? " on" : ""),
          onclick: () => { state.subtab = s; render(); },
        }, s)),
      h("span", { class: "pid" }, state.project)),
    state.subtab === "overview" ? overview()
      : state.subtab === "setup" ? setup()
        : state.subtab === "work" ? workView()
          : state.subtab === "issues" ? issuesView()
            : state.subtab === "generate" ? generateView()
              : workflowView());
}

function overview() {
  const box = h("div", { class: "card" }, h("p", { class: "muted" }, "loading…"));
  api(`/projects/${state.project}/state`)
    .then((st) => box.replaceChildren(
      h("h3", {}, "Dependency chips"),
      h("div", {}, Object.entries(st.chips).map(([k, v]) =>
        h("span", { class: "chip " + v }, k + ": " + v))),
      h("h3", {}, "Setup"),
      h("pre", {}, JSON.stringify(st.steps, null, 2)),
      h("p", { class: "muted" },
        "Frontier (ready / claimed / closed) arrives with the ledger — WS1 1b.")))
    .catch((e) => box.replaceChildren(h("p", {}, e.message)));
  return box;
}

function setup() {
  const box = h("div", { class: "card" }, h("p", { class: "muted" }, "loading…"));
  api(`/projects/${state.project}/setup`)
    .then((steps) => box.replaceChildren(
      h("h3", {}, "Setup pipeline"),
      h("table", {},
        h("tr", {}, h("th", {}, "step"), h("th", {}, "name"),
          h("th", {}, "status"), h("th", {}, "")),
        steps.map((s) => h("tr", {},
          h("td", {}, s.id),
          h("td", {}, s.name),
          h("td", { class: "st-" + s.status }, s.status + (s.note ? " · " + s.note : "")),
          h("td", {}, h("button", {
            onclick: async () => {
              try {
                await api(`/projects/${state.project}/setup/run`,
                  { method: "POST", body: { step: s.id } });
                render();
              } catch (e) { banner(e.message); }
            },
          }, "run")))))))
    .catch((e) => box.replaceChildren(h("p", {}, e.message)));
  return box;
}

// --- ledger board (WS1 1b) -------------------------------------------------
function beadRow(b) {
  const legs = b.gate ? Object.entries(b.gate).filter(([, v]) => v)
    .map(([k, v]) => `${k}:${typeof v === "object" ? (v.status || (v.by ? "recorded" : "pending")) : v}`)
    .join(" ") : "";
  return h("tr", {},
    h("td", {}, b.id),
    h("td", {}, b.title),
    h("td", { class: "st-" + b.state }, b.state),
    h("td", { class: "muted" }, b.claim ? `@${b.claim.by} (hb ${b.claim.last_heartbeat})` : "—"),
    h("td", { class: "muted" }, legs || "—"),
    h("td", { class: "muted" }, (b.blockers || []).map((x) => x.leg + ": " + x.reason).join("; ")),
    h("td", {},
      b.state === "ready" ? h("button", {
        onclick: async () => {
          try {
            await api("/ledger/claim", {
              method: "POST",
              body: { project: b.project, bead: b.id, by: prompt("claim as:", "dev") },
            });
            render();
          } catch (e) { banner(e.message); }
        },
      }, "claim")
        : b.state === "claimed" ? h("span", {},
          h("button", {
            onclick: async () => {
              const n = prompt("PR number:");
              if (!n) return;
              try {
                await api("/ledger/link-pr", {
                  method: "POST",
                  body: { project: b.project, bead: b.id,
                          number: parseInt(n, 10) },
                });
                render();
              } catch (e) { banner(e.message); }
            },
          }, "link PR"), " ",
          h("button", {
            onclick: async () => {
              try {
                await api("/ledger/approve", {
                  method: "POST",
                  body: { project: b.project, bead: b.id, by: prompt("approve as:", "dev") },
                });
                render();
              } catch (e) { banner(e.message); }
            },
          }, "approve"), " ",
          h("button", {
            onclick: async () => {
              try {
                await api("/ledger/release", {
                  method: "POST",
                  body: { project: b.project, bead: b.id },
                });
                render();
              } catch (e) { banner(e.message); }
            },
          }, "release"))
          : "—"));
}

function workView() {
  const box = h("div", { class: "card" }, h("p", { class: "muted" }, "loading…"));
  Promise.all([
    api(`/ledger/beads?project=${state.project}`),
    api("/issues/bridge/status"),
  ]).then(([beads, bs]) => {
    const byState = (s) => beads.filter((b) => b.state === s);
    box.replaceChildren(
      h("h3", {}, "Ledger — " + state.project),
      h("p", { class: "muted" },
        "mode: " + (bs.mode) + " · " + beads.length + " beads · " +
        "3-leg gate: PR merged + CI green + human approval. " +
        "Unverifiable legs surface as blockers — never a silent pass."),
      h("button", {
        style: "margin: 8px 0",
        onclick: async () => {
          try { await api("/issues/bridge/sync", { method: "POST", body: { project: state.project } }); banner("bridge synced", "ok"); render(); }
          catch (e) { banner(e.message); }
        },
      }, "sync bridge"),
      h("button", {
        style: "margin: 8px 0",
        onclick: async () => {
          try { await api("/ledger/poll", { method: "POST", body: {} }); banner("polled", "ok"); render(); }
          catch (e) { banner(e.message); }
        },
      }, "poll tick"),
      ...["ready", "claimed", "review", "closed"].map((s) =>
        h("div", {},
          h("h4", {}, s + " (" + byState(s).length + ")"),
          byState(s).length ? h("table", {},
            h("tr", {}, h("th", {}, "bead"), h("th", {}, "title"), h("th", {}, "state"),
              h("th", {}, "claim"), h("th", {}, "legs"), h("th", {}, "blockers"), h("th", {}, "")),
            byState(s).map(beadRow))
            : h("p", { class: "muted" }, "none"))),
    );
  }).catch((e) => box.replaceChildren(h("p", {}, e.message)));
  return box;
}

// --- issues / bridge (WS1 1c) ----------------------------------------------
function issuesView() {
  const box = h("div", { class: "card" }, h("p", { class: "muted" }, "loading…"));
  Promise.all([
    api("/issues/bridge/eligibility?project=" + state.project),
    api("/issues/linked?project=" + state.project),
    api("/issues/bridge/status?project=" + state.project),
  ]).then(([rules, linked, bs]) => {
    box.replaceChildren(
      h("h3", {}, "Issues → Beads (auto bridge)"),
      h("p", { class: "muted" },
        "mode: " + bs.mode + " · eligibility: " +
        (rules ? JSON.stringify(rules) : "n/a")),
      h("h4", {}, "linked (" + linked.length + ")"),
      linked.length ? h("table", {},
        h("tr", {}, h("th", {}, "issue"), h("th", {}, "bead"), h("th", {}, "state"), h("th", {}, "title")),
        linked.map((l) => h("tr", {},
          h("td", {}, l.issue ? (l.issue.repo || "") + "#" + l.issue.number : "—"),
          h("td", { class: "muted" }, l.bead),
          h("td", {}, l.state),
          h("td", {}, l.title))))
        : h("p", { class: "muted" }, "no linked issues — run the bridge sync from the Work tab"),
      h("p", { class: "muted" },
        "The bridge is automatic and idempotent; there is no manual convert " +
        "button (PLAN §3)."));
  }).catch((e) => box.replaceChildren(h("p", {}, e.message)));
  return box;
}

// --- generation (WS2) --------------------------------------------------------
function generateView() {
  const box = h("div", { class: "card" }, h("p", { class: "muted" }, "loading…"));
  const ta = h("pre", {}, "loading…");
  api(`/projects/${state.project}`)
    .then(async (p) => {
      const hs = prompt("harnesses (comma-separated: kiro, claude-code, opencode, codex, roo, universal)", "universal");
      if (!hs) return;
      const plan = await api("/generate/preview", {
        method: "POST",
        body: { project: p.id, harnesses: hs.split(",").map((s) => s.trim()).filter(Boolean) },
      });
      ta.replaceChildren(JSON.stringify(plan, null, 2));
      box.append(h("h3", {}, "Generate preview"), ta,
        h("button", {
          style: "margin-top: 8px",
          onclick: async () => {
            if (!confirm("Write these files into the project and git-commit?")) return;
            try {
              const r = await api("/generate/run", {
                method: "POST",
                body: { project: p.id, harnesses: plan.harnesses },
              });
              banner("generated: " + r.written.length + " files" + (r.committed ? " (committed)" : ""), "ok");
              render();
            } catch (e) { banner(e.message); }
          },
        }, "write + commit"));
    })
    .catch((e) => { ta.replaceChildren(e.message); });
  return box;
}

// --- workflow (WS4) -----------------------------------------------------------
function workflowView() {
  const box = h("div", { class: "card" }, h("p", { class: "muted" }, "loading…"));
  const ta = h("textarea", { rows: "14" },
    JSON.stringify({
      nodes: [
        { id: "start", type: "trigger" },
        { id: "work", type: "llm", data: { prompt: "…"} },
      ],
      edges: [{ from: "start", to: "work" }],
    }, null, 2));
  api("/workflow/runs?project=" + state.project)
    .then((runs) => {
      box.replaceChildren(
        h("h3", {}, "Workflow (durable DAG)"),
        h("p", { class: "muted" },
          "Node types: trigger · llm (127.0.0.1:1234) · http · code · logic · human-approve. " +
          "Runs resume across sessions; a node's input hash prevents re-firing succeeded work."),
        ta,
        h("button", {
          style: "margin-top: 8px",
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
          style: "margin-top: 8px",
          onclick: async () => {
            try {
              const r = await api("/workflow/start", {
                method: "POST", body: { project: state.project },
              });
              banner("run " + r.id + " → " + r.status, "ok");
              render();
            } catch (e) { banner(e.message); }
          },
        }, "start run"),
        h("h4", {}, "runs (" + runs.length + ")"),
        runs.map((r) => h("div", { class: "muted" },
          r.id + " — " + r.status + ": " +
          Object.entries(r.nodes).map(([nid, st]) =>
            `${nid}=${st.status}`).join(" "))),
        h("button", {
          style: "margin-top: 8px",
          onclick: async () => {
            const rid = prompt("run id to step:", runs[0] && runs[0].id);
            if (!rid) return;
            try {
              const r = await api("/workflow/step", {
                method: "POST", body: { run: rid },
              });
              banner("run " + r.id + " → " + r.status, "ok");
              render();
            } catch (e) { banner(e.message); }
          },
        }, "step run"),
        h("button", {
          style: "margin-top: 8px",
          onclick: async () => {
            const rid = prompt("run id to approve:", runs[0] && runs[0].id);
            if (!rid) return;
            try {
              const r = await api("/workflow/approve", {
                method: "POST", body: { run: rid, by: prompt("as:", "dev") },
              });
              banner("run " + r.id + " → " + r.status, "ok");
              render();
            } catch (e) { banner(e.message); }
          },
        }, "approve run"));
    })
    .catch((e) => box.replaceChildren(h("p", {}, e.message)));
  return box;
}

// --- library (WS2) -------------------------------------------------------------
function libraryTab() {
  const items = h("div", { class: "card" }, h("p", { class: "muted" }, "loading…"));
  const loadouts = h("div", { class: "card" }, h("p", { class: "muted" }, "loading…"));
  const snaps = h("div", { class: "card" }, h("p", { class: "muted" }, "loading…"));
  api("/library/items")
    .then((its) => items.replaceChildren(
      h("h3", {}, "Items (" + its.length + ")"),
      its.length ? h("table", {},
        h("tr", {}, h("th", {}, "id"), h("th", {}, "type"), h("th", {}, "name"),
          h("th", {}, "version"), h("th", {}, "updated")),
        its.map((i) => h("tr", {},
          h("td", {}, i.id), h("td", {}, i.type), h("td", {}, i.name),
          h("td", {}, String(i.version)), h("td", { class: "muted" }, i.updated))))
        : h("p", { class: "muted" }, "empty — the Foreman seeds on first run"),
      h("p", { class: "muted" },
        "add/edit items via the API or MCP (library.items.add / .edit) — " +
        "six types: rules · skills · agents · mcp · prompts · hooks")))
    .catch((e) => items.replaceChildren(h("p", {}, e.message)));
  api("/loadouts")
    .then((los) => loadouts.replaceChildren(
      h("h3", {}, "Loadouts (" + los.length + ")"),
      los.map((lo) => h("div", {},
        h("strong", {}, lo.id + " — " + (lo.name || "")),
        h("p", { class: "muted" },
          "includes " + lo.items.length + " items: " + (lo.items || []).join(", ")),
        h("p", { class: "muted" },
          "filter semantics: in iff (matches any include) AND (no exclude)")))))
    .catch((e) => loadouts.replaceChildren(h("p", {}, e.message)));
  api("/library/snapshots")
    .then((ss) => snaps.replaceChildren(
      h("h3", {}, "Snapshots (" + ss.length + ")"),
      ss.length ? h("table", {},
        h("tr", {}, h("th", {}, "ts"), h("th", {}, "kind"), h("th", {}, "note")),
        ss.slice(-20).map((s) => h("tr", {},
          h("td", { class: "muted" }, s.ts), h("td", {}, s.kind),
          h("td", { class: "muted" }, s.note || ""))))
        : h("p", { class: "muted" }, "none yet"),
      h("p", { class: "muted" },
        "restore via POST /library/restore {ts} (cap 50)")))
    .catch((e) => snaps.replaceChildren(h("p", {}, e.message)));
  return h("div", {}, items, loadouts, snaps);
}

// --- fleet (WS1 1b cross-project views) ----------------------------------------
function fleetTab() {
  const mk = (title, path) => {
    const box = h("div", { class: "card" }, h("p", { class: "muted" }, "loading…"));
    api(path).then((beads) => box.replaceChildren(
      h("h3", {}, title + " (" + beads.length + ")"),
      beads.length ? h("table", {},
        h("tr", {}, h("th", {}, "project"), h("th", {}, "bead"), h("th", {}, "title"),
          h("th", {}, "state"), h("th", {}, "claim")),
        beads.map((b) => h("tr", {},
          h("td", {}, b.project),
          h("td", { class: "muted" }, b.id),
          h("td", {}, b.title),
          h("td", {}, b.state),
          h("td", { class: "muted" },
            b.claim ? "@" + b.claim.by : "—"))))
        : h("p", { class: "muted" }, "none")))
      .catch((e) => box.replaceChildren(h("p", {}, e.message)));
    return box;
  };
  return h("div", {},
    h("p", { class: "muted" },
      "Cross-project ledger views. Re-claimable on stale lease OR lease " +
      "expiry, whichever hits first (contracts.md §4)."),
    mk("Ready", "/fleet/ready"),
    mk("Claimed", "/fleet/claims"),
    mk("Closed", "/fleet/closed"));
}

function settingsTab() {
  const in0 = {}; // dotted key -> element
  const reg = (k, el) => { in0[k] = el; return el; };
  const input = (type = "text", ph = "") => {
    const el = h("input", { type });
    if (ph) el.placeholder = ph;
    return el;
  };
  const field = (label, k, el, hint) =>
    h("label", { class: "f" }, label + " ", reg(k, el),
      hint ? h("span", { class: "hint" }, hint) : null);
  const check = (k, label, hint) => {
    const c = h("input", { type: "checkbox" });
    return h("label", { class: "f check" }, reg(k, c), " " + label,
      hint ? h("span", { class: "hint" }, hint) : null);
  };
  const num = (k, label, hint) => field(label, k, input("number"), hint);

  const raw = h("textarea", { rows: "12" });
  let rawDirty = false;
  raw.addEventListener("input", () => { rawDirty = true; });

  const gh = h("div", { class: "card" },
    h("h3", {}, "GitHub"),
    field("Client ID", "github.client_id", input("text", "BYO — register a GitHub OAuth App"),
      "OAuth App client id (repo scope). Leave blank to use the shipped default."),
    field("Scope", "github.scope", input("text")),
    field("Token file", "github.token_file", input("text")),
    num("github.poll_minutes", "Poll interval (min)"),
    check("github.mock", "Mock mode", "offline: issues/PRs/CI served from <data-dir>/mock-github.json"),
    check("github.no_ci_pass", "no-CI repos pass leg ②", "locked gate behaviour: a repo without CI counts as green"),
  );
  const ld = h("div", { class: "card" },
    h("h3", {}, "Ledger"),
    num("ledger.lease_minutes", "Lease (min)"),
    num("ledger.heartbeat_minutes", "Heartbeat (min)"),
    num("ledger.stale_factor", "Stale factor", "a claim goes stale at 2× the heartbeat"),
  );
  const wf = h("div", { class: "card" },
    h("h3", {}, "Workflow"),
    field("LLM model", "workflow.model", input("text", "qwen3.8-27b"),
      "model id for llm nodes — the local inference server at 127.0.0.1:1234"),
  );
  const gw = h("div", { class: "card" },
    h("h3", {}, "Gateway / OAuth"),
    field("Bridge label", "bridge.label", input("text")),
    num("oauth.port", "PKCE loopback port", "127.0.0.1 only — the OAuth callback target"),
    field("Outbox dir", "gateway.outbox", input("text")),
  );
  const adv = h("details", {},
    h("summary", {}, "Advanced — raw JSON"),
    raw);

  const box = h("div", { class: "cards" }, gh, ld, h("div", { class: "card" }, wf, gw, adv));

  api("/settings").then((s) => {
    for (const [k, el] of Object.entries(in0)) {
      const v = k.split(".").reduce((o, p) => (o || {})[p], s);
      if (el.type === "checkbox") el.checked = !!v;
      else if (v != null) el.value = v;
    }
    raw.value = JSON.stringify(s, null, 2);
  }).catch((e) => { banner(e.message); });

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
          token_file: in0["github.token_file"].value || "github-token",
          poll_minutes: Number(in0["github.poll_minutes"].value) || 5,
          mock: in0["github.mock"].checked,
          no_ci_pass: in0["github.no_ci_pass"].checked,
        },
        ledger: {
          lease_minutes: Number(in0["ledger.lease_minutes"].value) || 30,
          heartbeat_minutes: Number(in0["ledger.heartbeat_minutes"].value) || 5,
          stale_factor: Number(in0["ledger.stale_factor"].value) || 2,
        },
        bridge: { label: in0["bridge.label"].value || "bead" },
        oauth: { port: Number(in0["oauth.port"].value) || 8742 },
        gateway: { outbox: in0["gateway.outbox"].value || "outbox" },
      };
      const m = in0["workflow.model"].value;
      if (m) doc.workflow = { model: m };
    }
    try {
      await api("/settings", { method: "POST", body: doc });
      banner("saved", "ok");
    } catch (e) { banner(e.message); }
  };

  return h("div", {}, box, h("div", { style: "margin-top: 10px" }, save));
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
    style: { height: "100%", overflow: "auto" },
  });
}

// Local dev (dev.html): mount into #app (or body) on load.
if (!window.__kirocrew_modules) {
  let el = document.getElementById("app");
  if (!el) { el = document.createElement("div"); el.id = "app"; document.body.append(el); }
  mount(el);
}
