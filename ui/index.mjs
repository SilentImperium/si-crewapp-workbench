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
  s.textContent = `
    #app { font: 14px/1.5 system-ui, sans-serif; color: #ddd; padding: 16px; }
    .topbar { display: flex; gap: 4px; align-items: center; margin-bottom: 16px; }
    .logo { font-weight: 700; margin-right: 12px; }
    .tab { background: none; border: 0; color: #aaa; padding: 6px 12px;
           cursor: pointer; border-radius: 6px; font-size: 14px; }
    .tab:hover { background: #222; color: #fff; }
    .tab.on { background: #333; color: #fff; }
    .subbar { display: flex; gap: 4px; align-items: center; margin-bottom: 12px; }
    .pid { margin-left: auto; color: #888; font-family: monospace; }
    .card { background: #1a1a1a; border: 1px solid #2a2a2a; border-radius: 8px;
            padding: 14px; margin: 10px 0; }
    .cards { display: flex; gap: 10px; flex-wrap: wrap; }
    .cards .card { flex: 1 1 320px; }
    .card h3 { margin: 0 0 8px; }
    label.f { display: block; margin: 6px 0; color: #bbb; }
    input[type=text] { width: 100%; box-sizing: border-box; background: #111;
            color: #ddd; border: 1px solid #333; border-radius: 4px;
            padding: 6px; margin-top: 2px; }
    button { background: #2a6cdf; color: #fff; border: 0; border-radius: 4px;
            padding: 6px 14px; cursor: pointer; }
    button:hover { background: #3b7bef; }
    table { width: 100%; border-collapse: collapse; }
    th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid #2a2a2a; }
    th { color: #888; font-weight: 600; font-size: 12px; }
    tr.click { cursor: pointer; }
    tr.click:hover { background: #222; }
    .chip { display: inline-block; padding: 2px 10px; border-radius: 10px;
            margin: 2px; font-size: 12px; }
    .chip.green { background: #1d3a1d; color: #7ec97e; }
    .chip.amber { background: #3a331d; color: #d4b96a; }
    .chip.red { background: #3a1d1d; color: #d47a7a; }
    .st-done { color: #7ec97e; } .st-failed { color: #d47a7a; }
    .st-needs-run { color: #d4b96a; }
    .muted { color: #888; }
    .banner { padding: 8px 12px; border-radius: 6px; margin-bottom: 10px; }
    .banner.error { background: #3a1d1d; color: #d47a7a; }
    .banner.ok { background: #1d3a1d; color: #7ec97e; }
    pre { background: #111; padding: 10px; border-radius: 6px;
          overflow: auto; max-height: 400px; }
    textarea { width: 100%; box-sizing: border-box; background: #111; color: #ddd;
          border: 1px solid #333; border-radius: 4px; padding: 8px;
          font: 12px monospace; }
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
  const ta = h("textarea", { rows: "20" }, "loading…");
  api("/settings")
    .then((s) => { ta.value = JSON.stringify(s, null, 2); })
    .catch((e) => { ta.value = String(e); });
  return h("div", { class: "card" },
    h("h3", {}, "Settings (JSON)"),
    ta,
    h("button", {
      style: "margin-top: 8px",
      onclick: async () => {
        try {
          await api("/settings", {
            method: "POST", body: JSON.parse(ta.value),
          });
          banner("saved", "ok");
        } catch (e) { banner(e.message); }
      },
    }, "Save"));
}

function mount(el) {
  root = el;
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
