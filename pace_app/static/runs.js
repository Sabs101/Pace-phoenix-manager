// Your runs: the list on the left, the open run on the right.
import { announce, api, ask, confirm, copyButton, count, duration, field, h, markField, problemBox, repeat, size, when, working } from "./lib.js";
import { pathLine, plot, savePicture } from "./drawing.js";
import { saveDialog } from "./saves.js";
import { useDraft } from "./new.js";

const ACTIVE = ["queued", "starting", "meshing", "solving", "saving", "restarting"];
const seen = {
  all: () => { try { return JSON.parse(localStorage.getItem("pace-seen")) || {}; } catch { return {}; } },
  is: (run) => seen.all()[run.id] === run.state,
  mark: (run) => { try { localStorage.setItem("pace-seen", JSON.stringify({ ...seen.all(), [run.id]: run.state })); } catch { /* private window */ } },
};
const narrow = () => matchMedia("(max-width: 860px)").matches;

export function runsView(main, [runId, caseId], app) {
  const list = h("ul", {}), listNote = h("div", {}), others = h("div", { class: "others" }), detail = h("section", { class: "run", "aria-label": "Open run" });
  const addLink = h("p", { style: "margin-top:20px" }, h("button", { class: "link", type: "button", onclick: () => addOld(app) }, "Add a results folder from PACE"));
  const aside = h("aside", {}, h("h1", {}, "Your runs"), list, listNote, others, addLink);
  main.append(h("div", { class: "runs" + (runId ? " open" : "") }, aside, detail));
  const stops = [], rows = {};
  let first = true, left = false;

  async function loadList(fresh = false) {
    let data;
    try {
      data = await api("/runs" + (fresh ? "?fresh=1" : ""));
    } catch (problem) {
      if (first && problem.code !== "signed_out") listNote.replaceChildren(problemBox(problem));
      return;
    }
    if (left) return;
    listNote.replaceChildren(data.queue_problem ? h("p", { class: "quiet small", style: "margin-top:14px" }, "PACE's queue isn't answering, so some statuses may be out of date.") : "");
    otherJobs(others, data.others || []);
    if (!data.runs.length) {
      list.replaceChildren();
      detail.replaceChildren(empty(), others);
      main.querySelector(".runs").classList.add("open", "none");
      aside.hidden = true;
      return;
    }
    // Leave the list alone unless something in it changed, and keep the keyboard where it was.
    const key = JSON.stringify([runId, data.runs.map((r) => [r.id, r.name, r.state, r.label, r.progress, r.minutes_left, seen.is(r)])]);
    for (const r of data.runs) rows[r.id] = r.state;
    if (list.dataset.key === key) return;
    list.dataset.key = key;
    const focused = list.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
    list.replaceChildren(...data.runs.map((run) => {
      const open = run.id === runId, finished = ["finished", "failed"].includes(run.state), busy = ["solving", "restarting"].includes(run.state);
      if (open) seen.mark(run);
      return h("li", {}, h("a", { href: `#/runs/${run.id}`, "aria-current": open ? "true" : undefined },
        h("b", {}, run.name), finished && !seen.is(run) ? h("span", { class: "new" }, "New") : h("span", {}, run.minutes_left && busy ? duration(run.minutes_left) + " left" : ""),
        h("span", { class: run.state === "failed" ? "failed" : "" }, run.label),
        busy || (run.counts.total > 1 && !finished) ? meter(run.progress, run.state) : null));
    }));
    if (focused) list.querySelector(`a[href="${focused}"]`)?.focus();
    if (first && !runId && !narrow()) location.replace(`#/runs/${data.runs[0].id}`);
    first = false;
  }

  // The open run is checked more often than the list, so bring the list along when they differ.
  const agree = (state) => { if (rows[runId] !== undefined && rows[runId] !== state) loadList(true); };
  if (runId) stops.push(openRun(detail, runId, caseId, app, agree));
  else detail.append(h("p", { class: "quiet" }, narrow() ? "" : "Loading your runs."));
  loadList();
  stops.push(repeat(15, () => loadList()));
  return () => { left = true; stops.forEach((stop) => stop()); };
}

const remaining = (minutes) => minutes < 1 ? "Less than a minute left" : `About ${duration(minutes)} left`;
const meter = (progress, state) => h("div", { class: "meter" + (["failed", "stopped"].includes(state) ? " halt" : ""), role: "progressbar", "aria-valuenow": Math.round(progress * 100), "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": "Progress" }, h("i", { style: `width:${Math.max(progress * 100, 0)}%` }));

const empty = () => h("div", { class: "empty" }, h("h1", {}, "No runs yet"),
  h("p", {}, "Start with a STAR-CCM+ .sim file from your laptop. It goes to the supercomputer, gets meshed and solved, and is then ready to save back here."),
  h("div", { class: "row" }, h("a", { class: "button primary", href: "#/new" }, "Start your first run"), h("a", { href: "#/presets" }, "See the team presets")));

/** Jobs in PACE's queue that no run here belongs to, such as ones from the original app. */
function otherJobs(box, groups) {
  const key = JSON.stringify(groups.map((g) => [g.path, g.add, g.jobs.map((j) => j.id + j.state)]));
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  const word = (state) => ({ RUNNING: "running", PENDING: "waiting", COMPLETING: "finishing", CONFIGURING: "starting", REQUEUED: "waiting to continue" })[state] || state.toLowerCase();
  const states = (jobs) => Object.entries(jobs.reduce((n, j) => ({ ...n, [word(j.state)]: (n[word(j.state)] || 0) + 1 }), {})).map(([w, n]) => `${n} ${w}`).join(", ");
  const trouble = h("div", {});
  const watch = (folder, button) => working(button, trouble, () => api("/adopt", { folder })).then((r) => { if (r) location.hash = `#/runs/${r.run}`; });
  box.replaceChildren(...(groups.length ? [h("h2", {}, "Other jobs on PACE"), h("p", { class: "quiet small" }, "In the queue now, but started outside this app, such as from the original app."),
    h("ul", {}, groups.map((g) => h("li", {}, h("code", {}, g.where), h("span", {}, g.jobs.length === 1 ? `${g.jobs[0].name}, ${word(g.jobs[0].state)}` : `${g.jobs.length} jobs: ${states(g.jobs)}`),
      g.add ? h("button", { class: "link", type: "button", onclick: (e) => watch(g.add, e.currentTarget) }, "Watch it here") : h("span", { class: "small" }, "No case folders here, so the app can't show its progress.")))), trouble] : []));
}

// ------------------------------------------------------------------ one run
function openRun(root, runId, caseId, app, changed) {
  const slots = new Map(), view = { tab: "residuals", residuals: { hidden: new Set(), last: 0 }, forces: { hidden: new Set(), last: 0 } };
  let run = null, loadedCase = null, lastState = "", left = false, saving = [], parts = null, updated = null;

  /** Redraw one part of the page only when what it shows has changed, keeping keyboard focus. */
  function slot(name, key, build) {
    let place = slots.get(name);
    if (!place) { place = { el: h("div", {}), key: null }; slots.set(name, place); root.append(place.el); }
    const signature = JSON.stringify(key);
    if (place.key === signature) return;
    place.key = signature;
    const focus = place.el.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    const built = [build()].flat().filter(Boolean);
    place.el.hidden = !built.length;
    place.el.replaceChildren(...built);
    if (focus) place.el.querySelector(`[data-key="${focus}"]`)?.focus();
  }

  async function load() {
    try {
      const fresh = await api(`/runs/${runId}`), many = fresh.cases.length > 1;
      const number = caseId !== undefined ? Number(caseId) : many ? null : fresh.cases[0].case;
      const opened = number === null ? null : await api(`/runs/${runId}/cases/${number}`);
      if (left) return;
      run = fresh; loadedCase = opened;
    } catch (problem) {
      if (run && !left && problem.code !== "signed_out") slot("stale", updated, () => h("div", { class: "notice", role: "status" }, h("h3", {}, `Not updating since ${new Date(updated).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`), h("p", {}, `${problem.message}. ${problem.help}`), h("p", {}, "What you see below may be out of date.")));
      if (!run && !left && problem.code !== "signed_out") root.replaceChildren(problemBox(problem, h("a", { class: "button", href: "#/runs" }, "Back to your runs")));
      return;
    }
    const opening = !slots.size;
    if (opening) root.replaceChildren();
    updated = Date.now();
    slot("stale", null, () => null);
    render();
    if (opening && [document.body, document.getElementById("main")].includes(document.activeElement)) root.querySelector("[data-key=title]")?.focus({ preventScroll: true });
    const now = (loadedCase?.case || run).state;
    if (lastState && now !== lastState) announce(`${run.name}: ${(loadedCase?.case || run).label}`);
    lastState = now;
    changed(run.state);
  }

  function render() {
    const many = run.cases.length > 1, c = loadedCase?.case, subject = c || run;
    const percent = ACTIVE.includes(subject.state) && subject.progress ? `${Math.round(subject.progress * 100)}% ` : "";
    document.title = `${percent}${run.name} | Pace`;
    slot("crumbs", [many, c?.case, run.cases.length], () => [
      h("a", { class: "only-narrow", href: "#/runs" }, "All runs"),
      many && c && caseLinks(run, c.case)]);
    slot("head", [subject.state, subject.minutes_left, subject.label, subject.results, run.cases.map((x) => x.state), loadedCase?.failure?.fix, home(c)], () => head(many, c));
    if (c) slot("path", [c.state, c.progress, c.iteration, c.stage, home(c)], () => casePath(run, c, home(c)));
    else slot("path", [run.progress, run.state], () => meter(run.progress, run.state));
    slot("notice", [subject.state, loadedCase?.failure, c?.restarts, loadedCase?.ignored], () => notice(c));
    if (!c) { slot("cases", run.cases, () => caseTable(run)); return; }
    work();
    slot("numbers", loadedCase.reports, () => numbers(loadedCase.reports));
  }

  /** How far a finished case has come home, from 0 to 1. Null while PACE is still working on it. */
  function home(c) {
    if (!c || c.state !== "finished") return null;
    if (run.saved?.[c.case]) return 1;
    const t = saving.find((x) => x.run === runId && x.cases.includes(c.case) && x.solved);
    return !t ? 0 : t.state === "finished" ? 1 : t.total ? Math.min(.97, t.done / t.total) : 0;
  }

  function head(many, c) {
    const ready = (c ? [c] : run.cases).flatMap((x) => x.results || []), bytes = ready.reduce((n, f) => n + f.size, 0);
    const live = run.cases.some((x) => ACTIVE.includes(x.state)), again = (c ? [c] : run.cases).filter((x) => ["failed", "stopped"].includes(x.state)).map((x) => x.case);
    return h("header", { class: "run-head" },
      h("div", {}, h(c && many ? "p" : "h1", c && many ? { class: "title" } : { class: "title", tabindex: "-1", "data-key": "title" }, run.name), c && many && h("h1", { tabindex: "-1", "data-key": "title", style: "margin-top:10px;font-size:22px;letter-spacing:-.012em" }, caseName(run, c.case)), h("p", {}, home(c) === 1 ? savedSentence(c) : sentence(run, c, bytes)),
        run.where && h("p", { class: "where small" }, "On PACE in ", h("code", {}, run.where + (c && many ? `/case_${c.case}` : "")), " ", copyButton(run.full_path + (c && many ? `/case_${c.case}` : ""), "the full path on PACE", "Copy path"))),
      h("button", { class: ready.length && home(c) !== 1 ? "home" : "", type: "button", "data-key": "save", onclick: () => saveDialog(run, c ? [c.case] : run.cases.map((x) => x.case)) }, "Save to my laptop"),
      h("div", { class: "run-tools", style: "flex-basis:100%" },
        again.length > 0 && run.script && !["file", "settings"].includes(loadedCase?.failure?.fix) && h("button", { class: "link", type: "button", "data-key": "again", onclick: () => startAgain(run, again) }, again.length > 1 ? `Start ${again.length} cases again` : "Start again"),
        live && h("button", { class: "link danger", type: "button", "data-key": "stop", onclick: () => stop(c && many && ACTIVE.includes(c.state) ? c.case : null) }, c && many ? "Stop this case" : "Stop this run"),
        many && h("a", { class: "small", style: "font-weight:600;font-size:15px", href: `/api/runs/${runId}/results.csv`, download: "" }, "Download the results table"),
        run.spec?.kind && h("button", { class: "link", type: "button", "data-key": "copy", onclick: () => planned() && run.state === "finished" ? runAll() : copySettings() }, planned() && run.state === "finished" ? `Run all ${planned()} cases` : "Use these settings for a new run")));
  }

  function savedSentence(c) {
    const folder = run.saved?.[c.case];
    return "Finished, and saved on this laptop" + (folder ? ` in ${folder.split(/[\\/]/).slice(-2).join(" / ")}.` : ".");
  }
  const planned = () => run.spec?.planned?.length || 0;
  function copySettings() { useDraft({ ...run.spec, name: "", sim: loadedCase?.failure?.fix === "file" ? "" : run.spec.sim }); location.hash = "#/new"; }

  /** The test worked: go straight to the last step with the whole table, ready to submit. */
  function runAll() { useDraft({ ...run.spec, name: `${run.name.slice(0, 48)}, all cases` }, "", { step: 2, all: true }); location.hash = "#/new"; }
  function changeSettings() { useDraft({ ...run.spec }, "", { step: run.spec.kind === "sweep" && loadedCase.failure.title.startsWith("A column") ? 1 : 2, all: !planned(), advanced: true }); location.hash = "#/new"; }

  async function stop(number) {
    const what = number === null ? run.name : `${run.name}, ${caseName(run, number)}`;
    if (!await confirm(`Stop ${what}?`, "The work since its last save point is lost. You can start it again from that point later.", number === null ? "Stop the run" : "Stop the case", "Keep it going")) return;
    try { await api(`/runs/${runId}/stop`, number === null ? {} : { case: number }); announce("Stopping"); await load(); changed(); } catch (problem) { slots.get("notice").key = null; slots.get("notice").el.hidden = false; slots.get("notice").el.replaceChildren(problemBox(problem)); }
  }

  async function startAgain(r, cases) {
    const done = await ask(cases.length > 1 ? `Start ${cases.length} cases again?` : "Start this case again?", (close) => {
      const short = loadedCase?.failure?.fix === "memory", was = { cores: r.spec?.cores || 24, memory: r.spec?.memory || 7500 };
      const hours = h("input", { type: "number", min: 1, max: 500, value: String(r.spec?.hours || 7) });
      // Half the cores with twice the memory each still fits the same computer.
      const cores = h("input", { type: "number", min: 1, max: 64, value: String(short ? Math.max(1, Math.round(was.cores / 2)) : was.cores), oninput: () => total() }), memory = h("input", { type: "number", min: 256, step: 100, value: String(short ? was.memory * 2 : was.memory), oninput: () => total() });
      const sum = h("p", { class: "quiet", role: "status" }), total = () => { const gb = cores.value * memory.value / 1000; sum.textContent = `That asks for ${Math.round(gb)} GB. ` + (gb > 187 ? "A standard PACE computer has up to 187 GB, so this could wait a very long time." : "It fits a standard PACE computer."); };
      total();
      const paid = r.spec?.queue === "inferno" && h("input", { type: "checkbox" }), trouble = h("div", {});
      const form = h("form", { class: "stack", onsubmit: async (e) => {
        e.preventDefault();
        const ok = await working(form.querySelector(".primary"), null, () => api(`/runs/${runId}/restart`, { cases, hours: Number(hours.value), memory: Number(memory.value), cores: Number(cores.value), paid_ok: paid?.checked }).catch((p) => { if (!markField(form, p)) trouble.replaceChildren(problemBox(p)); }));
        if (ok) close(true);
      } }, h("p", {}, "It carries on from its last save point. If it hadn't saved yet, it starts from the beginning."),
      h("div", { class: "grid" }, field("Time limit (hours)", hours, null, "hours"), r.kind !== "continuation" && field("Cores", cores, null, "cores"), field("Memory per core (MB)", memory, null, "memory")), sum,
      paid && h("label", { class: "choice" }, paid, h("span", {}, h("b", {}, "Charge the team's account"), h("small", {}, "This run uses the paid queue."))), trouble,
      h("div", { class: "row" }, h("button", { class: "primary" }, "Start again"), h("button", { type: "button", onclick: () => close() }, "Cancel")));
      return form;
    });
    if (done) { await load(); changed(); }
  }

  function notice(c) {
    if (!c) return null;
    const f = loadedCase.failure;
    if (f) return h("div", { class: "notice bad" }, h("h2", {}, f.title), h("p", {}, f.why), h("p", {}, h("b", {}, "What to do: "), f.next), f.line && h("pre", {}, f.line),
      h("div", { class: "row" }, f.fix === "file" && run.spec?.kind ? h("button", { class: "primary", type: "button", onclick: copySettings }, "Start a new run with a fixed file") : f.fix === "settings" && run.spec?.kind ? h("button", { class: "primary", type: "button", onclick: changeSettings }, "Change settings and run again") : run.script && h("button", { class: "primary", type: "button", onclick: () => startAgain(run, [c.case]) }, "Start again"), h("button", { type: "button", onclick: fullLog }, "Read the full log")));
    if (c.restarts && c.state !== "finished" && c.state !== "stopped") return h("p", { class: "quiet" }, `This case has been restarted ${count(c.restarts, "time")}. Each time it carries on from its last save point, so you don't need to do anything.`);
    if (loadedCase.ignored.length) return h("div", { class: "notice bad" }, h("h2", {}, `Not used: ${loadedCase.ignored.join(", ")}`), h("p", {}, "These columns in your case table don't match a global parameter in the .sim, so the case used the values saved in the file instead."));
    return null;
  }

  /** Plots and latest lines. Built once, then updated in place so focus, choices and scrolling survive. */
  function work() {
    const data = loadedCase.plots, lines = loadedCase.lines;
    if (!data && !lines.length) {
      parts = null;
      slot("work", ["none", loadedCase.case.state], () => loadedCase.case.state === "queued" ? null : h("p", { class: "quiet" }, "Plots and log lines appear here once STAR-CCM+ starts."));
      return;
    }
    slot("work", "open", () => { parts = { plot: plotPart(), tail: tailPart() }; return h("div", { class: "two" }, parts.plot.el, parts.tail.el); });
    parts.plot.update(data);
    parts.tail.update(lines, loadedCase.warning);
  }

  function plotPart() {
    const el = h("div", {});
    let figure = null, shape = "", data = null;
    const tabsOf = () => [["residuals", "Residuals"], ["forces", "Forces"]].filter(([k]) => data && Object.keys(data[k]).length);
    function build() {
      const tabs = tabsOf();
      if (!tabs.length) { figure = null; el.replaceChildren(h("h2", { class: "block-head" }, "Residuals"), h("p", { class: "quiet" }, "The plot starts with the first iteration.")); return; }
      if (!tabs.some(([k]) => k === view.tab)) view.tab = tabs[0][0];
      const tab = view.tab, title = tabs.find(([k]) => k === tab)[1];
      figure = plot(title, data.iterations, data[tab], { log: tab === "residuals", view: view[tab], goal: loadedCase.case.iterations });
      const open = (k) => { view.tab = k; build(); el.querySelector("[aria-selected=true]").focus(); };
      const span = h("select", { "aria-label": "Iterations to show", style: "width:auto;min-height:36px;padding:4px 8px;font-size:15px", onchange: (e) => { view[tab].last = Number(e.target.value); figure.update(data.iterations, data[tab], loadedCase.case.iterations); } },
        [[0, "All iterations"], [500, "Last 500"], [100, "Last 100"]].map(([v, t]) => h("option", { value: String(v), selected: view[tab].last === v }, t)));
      el.replaceChildren(h("div", { class: "block-head" },
        h("div", { class: "tabs", role: "tablist", "aria-label": "Plots", onkeydown: (e) => { if (/^Arrow(Left|Right)$/.test(e.key) && tabs.length > 1) open(tabs.find(([k]) => k !== view.tab)[0]); } },
          tabs.map(([k, t]) => h("button", { type: "button", role: "tab", id: "tab-" + k, "aria-controls": "plot-panel", "aria-selected": String(k === tab), tabindex: k === tab ? "0" : "-1", onclick: () => open(k) }, t))), span),
        h("div", { id: "plot-panel", role: "tabpanel", "aria-labelledby": "tab-" + tab }, figure),
        h("button", { class: "link", type: "button", onclick: () => savePicture(figure, `${run.name} ${title}`) }, "Save this plot as a picture"));
    }
    return { el, update(next) {
      data = next;
      const now = tabsOf().map(([k]) => k).join();
      if (!figure || now !== shape || !figure.update(data.iterations, data[view.tab], loadedCase.case.iterations)) { shape = now; build(); }
    } };
  }

  function tailPart() {
    const table = h("table", {}), box = h("div", { class: "tail", tabindex: "0", role: "region", "aria-label": "Latest log lines" }, table), note = h("p", { class: "quiet small" });
    const el = h("div", {}, h("div", { class: "block-head" }, h("h2", {}, "Latest lines"), h("button", { class: "link", type: "button", onclick: fullLog }, "Full log")), box, note);
    let last = "";
    return { el, update(lines, warning) {
      note.textContent = warning || "";
      if (lines.join() === last) return;
      last = lines.join();
      const follow = box.scrollTop + box.clientHeight >= box.scrollHeight - 24;      // only if they haven't scrolled up to read
      table.replaceChildren(...tailRows(lines, Object.keys(loadedCase.plots?.residuals || {})));
      if (follow) requestAnimationFrame(() => { box.scrollTop = box.scrollHeight; });
    } };
  }

  async function fullLog() {
    const number = loadedCase.case.case;
    await ask("Full log", (close) => {
      const body = h("div", { class: "lines", tabindex: "0" }, "Loading"), pick = h("select", { "aria-label": "Log file", onchange: () => read(pick.value) });
      let text = "";
      const read = async (name) => {
        try {
          const log = await api(`/runs/${runId}/cases/${number}/log?lines=3000${name ? "&name=" + encodeURIComponent(name) : ""}`);
          text = log.lines.join("\n");
          body.textContent = text || "Nothing has been written yet.";
          if (!name) pick.replaceChildren(...log.names.map((n) => h("option", { value: n, selected: n === log.name }, n)));
          body.scrollTop = body.scrollHeight;
        } catch (problem) { body.replaceChildren(problemBox(problem)); }
      };
      read("");
      const copy = h("button", { type: "button", onclick: async () => { await navigator.clipboard.writeText(text); copy.textContent = "Copied"; } }, "Copy the lines");
      return [h("p", { class: "quiet" }, "The last 3,000 lines. Save the run with its logs to get everything."), pick, body, h("div", { class: "row" }, copy, h("button", { type: "button", onclick: () => close() }, "Close"))];
    }, { wide: true });
  }

  const onSaves = (event) => { saving = event.detail; if (run) render(); };
  document.addEventListener("pace-saves", onSaves);
  root.replaceChildren(h("p", { class: "quiet" }, "Loading this run."));
  load();
  const stopRepeat = repeat(8, async () => { if (!run || run.cases.some((c) => ACTIVE.includes(c.state))) await load(); });
  return () => { left = true; stopRepeat(); document.removeEventListener("pace-saves", onSaves); };
}

const SHORT = { Continuity: "Contin.", "X-momentum": "X-mom.", "Y-momentum": "Y-mom.", "Z-momentum": "Z-mom." };
/** Solver rows as aligned columns, and anything else STAR-CCM+ said as it was. Progress counts are shown above, so they're left out. */
function tailRows(lines, names) {
  const wide = 3, body = [];
  for (const line of lines) {
    const text = line.trim(), t = text.split(/\s+/);
    if (!text || t[0] === "Iteration" || /^\[(pace|progress)\] iteration/.test(text)) continue;
    const solver = names.length && /^\d+$/.test(t[0]) && t.length > names.length && t.slice(1).every((v) => Number.isFinite(Number(v)));
    body.push(solver ? h("tr", {}, h("td", {}, t[0]), t.slice(1, wide + 1).map((v) => h("td", { class: "num" }, Number(v).toExponential(2)))) : h("tr", {}, h("td", { class: "said", colspan: String(wide + 1) }, text)));
  }
  const solving = body.some((r) => r.children.length > 1);
  return [solving && h("thead", {}, h("tr", {}, h("th", {}, "Iteration"), names.slice(0, wide).map((n) => h("th", { class: "num" }, SHORT[n] || n)))), h("tbody", {}, body)].filter(Boolean);
}

function numbers(reports) {
  const rows = Object.entries(reports);
  return rows.length ? h("div", {}, h("h2", { style: "margin-bottom:8px" }, "Results"), h("table", { class: "numbers" }, h("thead", {}, h("tr", {}, h("th", {}, "Report"), h("th", { class: "num" }, "Final value"))),
    h("tbody", {}, rows.map(([k, v]) => h("tr", {}, h("td", {}, k), h("td", { class: "num" }, v === null ? "Not available" : String(+v.toPrecision(6)))))))) : null;
}

const caseName = (run, n) => {
  const row = run.table?.rows[n], columns = run.table?.columns || [];
  return row ? `Case ${n}: ${columns.slice(0, 3).map((c, i) => `${c} ${row[i]}`).join(", ")}` : `Case ${n}`;
};

function caseLinks(run, n) {
  const at = run.cases.findIndex((c) => c.case === n), link = (c, text) => c && h("a", { href: `#/runs/${run.id}/${c.case}` }, text);
  return h("nav", { class: "row", "aria-label": "Cases" }, h("a", { href: `#/runs/${run.id}` }, `All ${run.cases.length} cases`), link(run.cases[at - 1], "Previous case"), link(run.cases[at + 1], "Next case"));
}

function sentence(run, c, bytes) {
  const x = c || run, left = x.minutes_left, saved = bytes ? ` (${size(bytes)})` : "";
  if (!c) return run.label + (left ? `. ${remaining(left)}.` : bytes ? `. ${size(bytes)} of solved files${run.state === "finished" ? "" : " so far"}.` : ".");
  return {
    queued: "Waiting for a free PACE computer. You can close this app; the run starts by itself.", starting: "Starting on PACE.", meshing: "Building the mesh. Time left appears once it starts solving.",
    solving: left !== null && left !== undefined ? remaining(left) : run.kind === "continuation" ? "Stepping through the angles" : "Solving. Working out the time left.",
    saving: "Saving the result on PACE.", finished: bytes ? `Finished. The solved file is on PACE, ready to save to your laptop${saved}.` : "Finished.",
    restarting: "It continues by itself from its last save point. You don't need to do anything.", stopped: run.kind === "existing" ? "Not running. Made with the original app." : "Stopped. You can start it again from its last save point.", failed: c.label,
  }[c.state];
}

function casePath(run, c, home) {
  const meshes = run.spec?.mesh !== false || run.kind === "rbv";
  const kind = [...({ mesh: [["Queued", 2], ["Meshing", 5]], continuation: [["Queued", 2], ["Solving", 5.5]] }[run.kind] || (meshes ? [["Queued", 2], ["Meshing", 2.1], ["Solving", 3.2]] : [["Queued", 2], ["Solving", 5.3]])), ["Saved on PACE", 1.9], ["On your laptop", 1.9]];
  const solve = kind.findIndex(([k]) => k === "Solving"), mesh = kind.findIndex(([k]) => k === "Meshing");
  const stages = kind.map(([label, share], i) => ({ label, share, note: i === solve && c.iterations ? `${(c.iteration || 0).toLocaleString()} of ${c.iterations.toLocaleString()}` : "" }));
  if (c.state === "finished") return pathLine(stages, home >= 1 ? stages.length : stages.length - 1.01, "home", undefined, home || 0);
  const place = { saving: stages.length - 1.6, queued: .45, starting: .8 }[c.state];
  const at = place ?? (c.iteration && solve >= 0 ? solve + Math.min(.98, c.progress) : c.stage === "solving" || c.state === "solving" ? solve + .02 : (c.stage === "meshing" || c.state === "meshing") && mesh >= 0 ? mesh + .5 : .6);
  return pathLine(stages, at, { failed: "fail", stopped: "halt", restarting: "halt" }[c.state] || "live");
}

function caseTable(run) {
  const columns = run.table?.columns || [];
  return h("div", { class: "scroll" }, h("table", {}, h("caption", { class: "sr" }, "Cases in this run"),
    h("thead", {}, h("tr", {}, h("th", {}, "Case"), columns.map((c) => h("th", { class: "num" }, c)), h("th", {}, "Status"), h("th", {}, "Progress"), h("th", {}, "Time left"), h("th", { class: "num" }, "Solved file"))),
    h("tbody", {}, run.cases.map((c) => h("tr", {}, h("td", {}, h("a", { href: `#/runs/${run.id}/${c.case}`, "data-key": "case-" + c.case }, `Case ${c.case}`)), columns.map((_, i) => h("td", { class: "num" }, run.table.rows[c.case]?.[i] ?? "")),
      h("td", { style: c.state === "failed" ? "color:var(--red-deep);font-weight:700" : "" }, c.label), h("td", {}, meter(c.progress, c.state)), h("td", {}, c.state === "solving" ? duration(c.minutes_left) : ""),
      h("td", { class: "num" }, c.results.length ? size(c.results.reduce((n, f) => n + f.size, 0)) : ""))))));
}

async function addOld(app) {
  const id = await ask("Add a results folder from PACE", (close) => {
    const pick = h("select", {}), trouble = h("div", {}), button = h("button", { class: "primary", type: "button", disabled: true }, "Add this folder");
    api("/files").then((d) => { const f = d.items.filter((i) => i.folder && !["pace_runs", "pace_sims"].includes(i.name)); pick.replaceChildren(...f.map((i) => h("option", { value: i.name }, `${i.name}, ${when(i.changed)}`))); button.disabled = !f.length; }).catch((p) => trouble.replaceChildren(problemBox(p)));
    button.addEventListener("click", async () => { const r = await working(button, trouble, () => api("/adopt", { folder: pick.value })); if (r) close(r.run); });
    return [h("p", {}, "Choose a results folder on PACE, one with case_0, case_1 and so on inside. Nothing in it is moved or changed."), field("Folder", pick), trouble, h("div", { class: "row" }, button, h("button", { type: "button", onclick: () => close() }, "Cancel"))];
  });
  if (id) location.hash = `#/runs/${id}`;
}
