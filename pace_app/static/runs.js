import { announce, api, ask, confirm, copyButton, count, duration, field, h, markField, problemBox, repeat, size, when, working, quickly } from "./lib.js";
import { useDraft } from "./new.js";
import { livePlotPart, pathLine, plotViewer } from "./plots.js";
import { saveDialog } from "./saves.js";

// Pure job-control helpers shared by the run dashboard and regression tests.
const ACTIVE = ["queued", "starting", "meshing", "solving", "saving", "restarting"];
// A case view must never silently turn a case stop into a whole-run stop.
function stopTarget(run, caseView) {
  if (caseView && run.cases.length > 1) return ACTIVE.includes(caseView.state) ? { case: caseView.case } : undefined;
  return run.cases.some(c => ACTIVE.includes(c.state)) ? { case: null } : undefined;
}
function canRestart(run, c) {
  return ["failed","stopped"].includes(c.state) ||
    (c.state === "incomplete" && c.checkpoint && ["single","mesh","sweep","rbv"].includes(run.kind));
}
function recoveryText(cases) {
  const available = cases.filter(c => c.checkpoint).length;
  if(cases.some(c=>c.state==="incomplete")) {
    return "The selected incomplete result is missing. Pace will verify its checkpoint and idle status before reopening the case; it will not overwrite an existing finished result. " +
      (available===cases.length ? "It will try to resume from the saved state." : "Other selected cases without a checkpoint start from the original simulation.");
  }
  if (!available) return "No usable save point was found. Starting again will begin from the original simulation.";
  if (available === cases.length) return "A saved simulation was found for each selected case. The launcher will try to resume from it; if it cannot be read, recovery may fail.";
  return `${available} of ${cases.length} selected cases have a saved simulation. Cases without one start from the beginning.`;
}

// ----------------------------------------------------------------------
// Your runs: the list on the left, the open run on the right.

const seen = {
  all: () => { try { return JSON.parse(localStorage.getItem("pace-seen")) || {}; } catch { return {}; } },
  is: (run) => seen.all()[run.id] === run.state,
  mark: (run) => { try { localStorage.setItem("pace-seen", JSON.stringify({ ...seen.all(), [run.id]: run.state })); } catch { /* private window */ } },
};
const narrow = () => matchMedia("(max-width: 860px)").matches;

export function runsView(main, [runId, caseId], app) {
  const list = h("ul", {}), listNote = h("div", {}), others = h("div", { class: "others" }), missing = h("div", { class: "others" }), detail = h("section", { class: "run", "aria-label": "Open run" });
  const addLink = h("p", { style: "margin-top:20px" }, h("button", { class: "link", type: "button", onclick: () => addOld() }, "Add a results folder from PACE"));
  const aside = h("aside", {}, h("h1", {}, "Your runs"), list, listNote, missing, others, addLink);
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
    lostRuns(missing, data.lost || [], () => loadList(true));
    if (!data.runs.length) {
      list.replaceChildren();
      detail.replaceChildren(empty(), missing, others);
      main.querySelector(".runs").classList.add("open", "none");
      aside.hidden = true;
      return;
    }
    if (aside.hidden) {
      aside.hidden = false;
      main.querySelector(".runs").classList.remove("none");
      aside.append(missing, others);
      list.dataset.key = "";
      if (!runId && !narrow()) { location.replace(`#/runs/${data.runs[0].id}`); return; }
      if (!runId) {
        main.querySelector(".runs").classList.remove("open");
        detail.replaceChildren();
      }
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
        h("span", { class: run.state === "failed" || run.invalid ? "failed" : "" }, run.label),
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
  stops.push(repeat(15, () => loadList(), true));
  return () => { left = true; stops.forEach((stop) => stop()); };
}

const remaining = (minutes) => minutes < 1 ? "Less than a minute left" : `About ${duration(minutes)} left`;
const meter = (progress, state) => h("div", { class: "meter" + (["failed", "stopped", "unknown", "incomplete"].includes(state) ? " halt" : ""), role: "progressbar", "aria-valuenow": Math.round(progress * 100), "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": "Progress" }, h("i", { style: `width:${Math.max(progress * 100, 0)}%` }));

const empty = () => h("div", { class: "empty" }, h("h1", {}, "No runs yet"),
  h("p", {}, "Start with a STAR-CCM+ .sim file from your laptop. It goes to the supercomputer, gets meshed and solved, and is then ready to save back here."),
  h("div", { class: "row" }, h("a", { class: "button primary", href: "#/new" }, "Start your first run"), h("a", { href: "#/presets" }, "See the team presets"), h("button", { class: "link", type: "button", onclick: () => addOld() }, "Add a results folder from PACE")));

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
  const slots = new Map(), view = { tab: "residuals", charts: new Map() };
  let run = null, loadedCase = null, lastState = "", left = false, saving = [], parts = null, updated = null;

  /** Redraw one part of the page only when what it shows has changed, keeping keyboard focus. */
  function slot(name, key, build) {
    let place = slots.get(name);
    if (!place) { place = { el: h("div", {}), key: null }; slots.set(name, place); root.append(place.el); }
    const signature = JSON.stringify(key);
    if (place.key === signature) return;
    place.key = signature;
    const focus = place.el.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    // Polling replaces the table, not the user's horizontal reading position.
    const scrollLeft = name === "cases" ? place.el.querySelector(".case-scroll")?.scrollLeft : null;
    const built = [build()].flat().filter(Boolean);
    place.el.hidden = !built.length;
    for (const child of place.el.children) child.dispose?.();
    place.el.replaceChildren(...built);
    if (focus) place.el.querySelector(`[data-key="${focus}"]`)?.focus({ preventScroll: true });
    if (scrollLeft != null) { const scroll = place.el.querySelector(".case-scroll"); if (scroll) scroll.scrollLeft = scrollLeft; }
  }

  async function load() {
    try {
      const fresh = await api(`/runs/${runId}`), many = fresh.cases.length > 1;
      const number = caseId !== undefined ? Number(caseId) : many ? null : fresh.cases[0].case;
      const have = loadedCase?.plots?.version;
      const opened = number === null ? null : await api(`/runs/${runId}/cases/${number}${have ? "?have=" + have : ""}`);
      if (left) return;
      // Unchanged curves aren't sent again; keep the ones already on the page.
      if (opened?.plots?.same) opened.plots = Boolean(opened.plots.previous_attempt) === Boolean(loadedCase.plots.previous_attempt) ? loadedCase.plots : { ...loadedCase.plots, previous_attempt: opened.plots.previous_attempt };
      run = fresh; loadedCase = opened;
    } catch (problem) {
      if (run && !left && problem.code !== "signed_out") slot("stale", updated, () => h("div", { class: "notice", role: "status" }, h("h3", {}, `Live data unavailable since ${new Date(updated).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`), h("p", {}, `${problem.message}. ${problem.help}`), h("p", {}, "What you see below may be out of date.")));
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
    slot("head", [subject.state, subject.minutes_left, subject.label, subject.results, subject.checkpoint, run.cases.map((x) => [x.state, x.checkpoint]), loadedCase?.failure?.fix, home(c)], () => head(many, c));
    if (c) slot("path", [c.state, c.progress, c.iteration, c.points, c.stage, home(c)], () => casePath(run, c, home(c)));
    else slot("path", [run.progress, run.state], () => meter(run.progress, run.state));
    slot("health", [c?.invalid, loadedCase?.health], () => c && health(c, loadedCase.health));
    slot("notice", [subject.state, loadedCase?.failure, c?.restarts, c?.checkpoint, c?.watcher_missing, loadedCase?.ignored], () => notice(c));
    if (!c) { slot("cases", run.cases, () => caseTable(run)); return; }
    work();
    slot("numbers", [loadedCase.reports, loadedCase.points], () => loadedCase.points ? pointTable(loadedCase.points) : numbers(loadedCase.reports, c.invalid));
  }

  /** How far a finished case has come home, from 0 to 1. Null while PACE is still working on it. */
  function home(c) {
    if (!c || c.state !== "finished") return null;
    if (run.saved?.[c.case]) return 1;
    const t = [...saving].reverse().find((x) => x.run === runId && x.cases.includes(c.case) && x.solved);
    return !t ? 0 : t.state === "finished" ? 1 : t.total ? Math.min(.97, t.done / t.total) : 0;
  }

  function head(many, c) {
    const ready = (c ? [c] : run.cases).flatMap((x) => x.results || []), bytes = ready.reduce((n, f) => n + f.size, 0);
    const stopChoice = stopTarget(run, c), again = (c ? [c] : run.cases).filter(x => canRestart(run,x)).map(x => x.case);
    return h("header", { class: "run-head" },
      h("div", {}, h(c && many ? "p" : "h1", c && many ? { class: "title" } : { class: "title", tabindex: "-1", "data-key": "title" }, run.name), c && many && h("h1", { tabindex: "-1", "data-key": "title", style: "margin-top:10px;font-size:22px;letter-spacing:-.012em" }, caseName(run, c.case)), h("p", {}, home(c) === 1 ? savedSentence(c) : sentence(run, c, bytes)),
        run.where && h("p", { class: "where small" }, "On PACE in ", h("code", {}, run.where + (c && many ? `/case_${c.case}` : "")), " ", copyButton(run.full_path + (c && many ? `/case_${c.case}` : ""), "the full path on PACE"))),
      h("button", { class: ready.length && home(c) !== 1 ? "home" : "", type: "button", "data-key": "save", onclick: () => saveDialog(run, c ? [c.case] : run.cases.map((x) => x.case)) }, "Save to my laptop"),
      h("div", { class: "run-tools", style: "flex-basis:100%" },
        again.length > 0 && run.script && !["file", "settings"].includes(loadedCase?.failure?.fix) && h("button", { class: "link", type: "button", "data-key": "again", onclick: () => startAgain(run, again) }, again.length > 1 ? `Start ${again.length} cases again` : "Start again"),
        stopChoice && h("button", { class: "link danger", type: "button", "data-key": "stop", onclick: () => stop(stopChoice.case) }, stopChoice.case === null ? "Stop this run" : "Stop this case"),
        (many || ["rbv", "continuation"].includes(run.kind)) && h("a", { class: "small", style: "font-weight:600;font-size:15px", href: `/api/runs/${runId}/results.csv`, download: "" }, "Download the results table"),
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
  function changeSettings() { useDraft({ ...run.spec }, "", { step: ["sweep", "rbv", "scripts"].includes(run.spec.kind) && loadedCase.failure.title.startsWith("A column") ? 1 : 2, all: !planned(), advanced: true }); location.hash = "#/new"; }

  async function stop(number) {
    const what = number === null ? run.name : `${run.name}, ${caseName(run, number)}`;
    if (!await confirm(`Stop ${what}?`, recoveryText(number === null ? run.cases.filter(x => ACTIVE.includes(x.state)) : run.cases.filter(x => x.case === number)) + " Any work since the last successful save may be lost.", number === null ? "Stop the run" : "Stop the case", "Keep it going")) return;
    try { await api(`/runs/${runId}/stop`, number === null ? {} : { case: number }); announce("Stopping"); await load(); changed(); } catch (problem) { slots.get("notice").key = null; slots.get("notice").el.hidden = false; slots.get("notice").el.replaceChildren(problemBox(problem)); }
  }

  async function startAgain(r, cases) {
    const done = await ask(cases.length > 1 ? `Start ${cases.length} cases again?` : "Start this case again?", (close) => {
      const short = loadedCase?.failure?.fix === "memory", was = { cores: r.spec?.cores || 24, memory: r.spec?.memory || 7500 };
      const hours = h("input", { type: "number", min: 1, max: 500, value: String(r.spec?.hours || 7) });
      const nodes = h("input", { type: "number", min: 1, max: 10, value: String(r.spec?.nodes || 1), oninput: () => total() });
      // Half the cores with twice the memory each still fits the same computer.
      const cores = h("input", { type: "number", min: 1, max: 64, value: String(short ? Math.max(1, Math.round(was.cores / 2)) : was.cores), oninput: () => total() }), memory = h("input", { type: "number", min: 256, max: 262144, step: 1, value: String(short ? was.memory * 2 : was.memory), oninput: () => total() });
      const sum = h("p", { class: "quiet", role: "status" }), total = () => { const gb = cores.value * memory.value / 1000; sum.textContent = `${Number(nodes.value) * Number(cores.value)} total cores, ${Math.round(gb)} GB per node (${Math.round(gb * Number(nodes.value))} GB total). ` + (gb > 187 ? "A standard PACE computer has up to 187 GB, so this could wait a very long time." : "It fits a standard PACE computer."); };
      total();
      const paid = r.spec?.queue === "inferno" && h("input", { type: "checkbox" }), trouble = h("div", {});
      const form = h("form", { class: "stack", onsubmit: async (e) => {
        e.preventDefault();
        const ok = await working(form.querySelector(".primary"), null, () => api(`/runs/${runId}/restart`, { cases, hours: Number(hours.value), memory: Number(memory.value), ...(r.kind !== "continuation" ? {nodes: Number(nodes.value), cores: Number(cores.value)} : {}), paid_ok: paid?.checked }).catch((p) => { if (!markField(form, p)) trouble.replaceChildren(problemBox(p)); }));
        if (ok) close(true);
      } }, h("p", {}, recoveryText(r.cases.filter(c => cases.includes(c.case)))),
      h("div", { class: "grid" }, field("Time limit (hours)", hours, null, "hours"), r.kind !== "continuation" && field("Computers (nodes)", nodes, null, "nodes"), r.kind !== "continuation" && field("Cores per node", cores, null, "cores"), field("Memory per core (MB)", memory, null, "memory")), sum,
      paid && h("label", { class: "choice" }, paid, h("span", {}, h("b", {}, "Charge the team's account"), h("small", {}, "This run uses the paid queue."))), trouble,
      h("div", { class: "row" }, h("button", { class: "primary" }, "Start again"), h("button", { type: "button", onclick: () => close() }, "Cancel")));
      return form;
    });
    if (done) { await load(); changed(); }
  }

  function notice(c) {
    if (!c) return null;
    if (c.state === "incomplete") return h("div", { class: "notice bad" }, h("h2", {}, "Saved simulation missing"),
      h("p", {}, canRestart(run,c) && run.script
        ? "A completion marker exists, but the saved result is missing or empty. A checkpoint is available. Start again to recover the result; Pace will verify that the case is idle."
        : "A completion marker exists, but the saved result is missing or empty. Restore it from a saved copy, or use these settings for a new run. Logs and reports may still be available."));
    if (c.state === "unknown") return h("div", { class: "notice", role: "status" }, h("h2", {}, c.label), h("p", {}, "Pace cannot verify the job's current state. Check the Slurm queue before stopping or starting it again."));
    const f = loadedCase.failure;
    if (f) return h("div", { class: "notice bad" }, h("h2", {}, f.title), h("p", {}, f.why), h("p", {}, h("b", {}, "What to do: "), f.next), f.line && h("pre", {}, f.line),
      h("div", { class: "row" }, f.fix === "file" && run.spec?.kind ? h("button", { class: "primary", type: "button", onclick: copySettings }, "Start a new run with a fixed file") : f.fix === "settings" && run.spec?.kind ? h("button", { class: "primary", type: "button", onclick: changeSettings }, "Change settings and run again") : run.script && h("button", { class: "primary", type: "button", onclick: () => startAgain(run, [c.case]) }, "Start again"), h("button", { type: "button", onclick: fullLog }, "Read the full log")));
    if (c.watcher_missing && ACTIVE.includes(c.state)) return h("div", { class: "notice", role: "status" }, h("h2", {}, "Automatic recovery not scheduled"), h("p", {}, "The solver was submitted, but PACE did not accept its recovery job. If the run is interrupted, check its status before starting it again."));
    if (c.restarts && c.state !== "finished" && c.state !== "stopped") return h("p", { class: "quiet" }, `This case has been restarted ${count(c.restarts, "time")}. ${c.checkpoint ? "A saved simulation is available for recovery." : "No usable save point is visible; the run may have to start from the beginning."}`);
    if (loadedCase.ignored.length) return h("div", { class: "notice bad" }, h("h2", {}, `Not used: ${loadedCase.ignored.join(", ")}`), h("p", {}, "These columns in your case table don't match a global parameter in the .sim, so the case used the values saved in the file instead."));
    return null;
  }

  /** Plots and latest lines. Built once, then updated in place so focus, choices and scrolling survive. */
  function work() {
    const data = loadedCase.plots, lines = loadedCase.lines;
    if (!data && !lines.length && !loadedCase.native_plots?.length) {
      parts?.plot.dispose(); parts = null;
      slot("work", ["none", loadedCase.case.state], () => loadedCase.case.state === "queued" ? null : h("p", { class: "quiet" }, "Plots and log lines appear here once STAR-CCM+ starts."));
      return;
    }
    slot("work", "open", () => { parts = { plot: plotViewer({runId, caseNumber:loadedCase.case.case, createLive:()=>livePlotPart({runName:run.name, caseNumber:loadedCase.case.case, view})}), tail: tailPart() }; return h("div", { class: "solver-work" }, parts.plot.el, parts.tail.el); });
    parts.plot.update(data, loadedCase.native_plots || [], ACTIVE.includes(loadedCase.case.state));
    parts.tail.update(lines, loadedCase.warning, loadedCase.source);
  }

  function tailPart() {
    const box=h("pre",{class:"lines",tabindex:"0","aria-label":"Latest log lines"}),note=h("p",{class:"quiet small"}),label=h("span",{class:"quiet small"},"Latest 25 lines");
    const el=h("details",{class:"solver-log"},h("summary",{},"Solver / Slurm log"),h("div",{class:"block-head"},label,h("button",{class:"link",type:"button",onclick:fullLog},"Full log")),box,note);
    let latest=[], warning="", last=null;
    function render(){
      if(!el.open)return;
      const text=latest.join("\n"),follow=box.scrollTop+box.clientHeight>=box.scrollHeight-24;
      note.textContent=warning;
      if(text===last)return;
      const top=box.scrollTop,left=box.scrollLeft;
      last=text;box.textContent=text||"Nothing has been written yet.";
      // Keep a reader's offset, while still following the bottom when requested.
      box.scrollLeft=left;box.scrollTop=follow?box.scrollHeight:top;
    }
    el.addEventListener("toggle",render);
    return {el,update(lines,w,source){latest=lines;warning=w||"";label.textContent=source?"Latest 25 lines · "+source:"Latest 25 lines";render();}};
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

  const onSaves = (event) => {
    const previous = new Set(saving.filter(t=>t.state==="finished").map(t=>t.id));
    saving = event.detail;
    if (run) {
      render();
      if (saving.some(t=>t.run===runId && t.state==="finished" && !previous.has(t.id))) load();
    }
  };
  document.addEventListener("pace-saves", onSaves);
  root.replaceChildren(h("p", { class: "quiet" }, "Loading this run."));
  const stopRepeat = repeat(8, async () => { if (!run || run.cases.some((c) => ACTIVE.includes(c.state))) await load(); }, true);
  return () => { left = true; parts?.plot.dispose(); for (const child of slots.get("path")?.el.children || []) child.dispose?.(); stopRepeat(); document.removeEventListener("pace-saves", onSaves); };
}


/** Finished isn't the same as right: say so when the results aren't numbers, or the forces were still moving. */
function health(c, found) {
  const bad = c.invalid?.length ? c.invalid : found?.state === "invalid" ? found.monitors.map((m) => m.name) : [];
  if (bad.length) return h("div", { class: "notice bad", role: "alert" }, h("h2", {}, "This solution isn't valid"),
    h("p", {}, `These came out as NaN or infinity: ${bad.join(", ")}. The solution diverged, so don't use any numbers or pictures from this case.`),
    h("p", {}, h("b", {}, "What to do: "), "run it again with a lower CFL number or a slower ramp, and check the mesh near small gaps and sharp edges."));
  if (found?.state === "moving") {
    const percent = (v) => v >= 10 ? "over 1000%" : `${(v * 100).toPrecision(2)}%`;
    return h("div", { class: "notice", role: "status" }, h("h2", {}, "May not be converged"),
      h("p", {}, `Over the last ${found.window} iterations these were still changing:`),
      h("ul", {}, found.monitors.slice(0, 8).map((m) => h("li", {}, h("b", {}, m.name), `: average moved ${percent(m.drift)}, swinging over a ${percent(m.swing)} range`))),
      h("p", {}, "Check the plot before using the final values. It may need more iterations, or the flow may be unsteady."));
  }
  return null;
}

/** Every angle of a continuation run, as its macro recorded them. */
function pointTable(points) {
  const show = (v) => v === null ? "Not available" : typeof v === "number" ? String(+v.toPrecision(6)) : v.replaceAll("_", " ");
  return h("div", {}, h("h2", { style: "margin-bottom:8px" }, "Results at each angle"), h("div", { class: "scroll", tabindex: "0", "aria-label": "Scrollable results" }, h("table", { class: "points" },
    h("thead", {}, h("tr", {}, points.columns.map((c) => h("th", { class: "num" }, c === "point_status" ? "Status" : c)))),
    h("tbody", {}, points.rows.map((r) => h("tr", {}, r.map((v) => h("td", { class: "num" }, show(v)))))))));
}

function numbers(reports, invalid = []) {
  const rows = Object.entries(reports);
  return rows.length ? h("div", {}, h("h2", { style: "margin-bottom:8px" }, "Results"), h("table", { class: "numbers" }, h("thead", {}, h("tr", {}, h("th", {}, "Report"), h("th", { class: "num" }, "Final value"))),
    h("tbody", {}, rows.map(([k, v]) => h("tr", {}, h("td", {}, k), h("td", { class: "num" }, v === null ? (invalid.includes(k) ? "Not a number" : "Not available") : String(+v.toPrecision(6)))))))) : null;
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
    solving: left !== null && left !== undefined ? remaining(left) : run.kind === "scripts" ? "Running the team scripts. Follow the plot below; the finish time isn't known." : run.kind === "continuation" ? (c.points_total ? `Stepping through the angles. ${c.points} of ${c.points_total} solved.` : "Stepping through the angles.") : run.spec?.use_file_stopping ? "Solving using the simulation’s stopping criteria. Finish time is unknown." : "Solving. Working out the time left.",
    saving: "Saving the result on PACE.", finished: c.invalid?.length ? "Finished, but the results aren't valid numbers." : bytes ? `Finished. The solved file is on PACE, ready to save to your laptop${saved}.` : "Finished.",
    restarting: c.checkpoint ? "Waiting to resume from an available save point." : "Waiting to run again. No usable save point is visible.", stopped: run.kind === "existing" ? "Not running. Made with the original app." : c.checkpoint ? "Stopped. A saved simulation is available for recovery." : "Stopped. No usable save point was found; starting again begins from the original simulation.", failed: c.label, unknown: c.label, incomplete: "The completion marker exists, but the saved simulation is missing or empty.",
  }[c.state];
}

function casePath(run, c, home) {
  const meshes = run.spec?.mesh !== false || run.kind === "rbv";
  const kind = [...({ mesh: [["Queued", 2], ["Meshing", 5]], continuation: [["Queued", 2], ["Solving", 5.5]] }[run.kind] || (meshes ? [["Queued", 2], ["Meshing", 2.1], ["Solving", 3.2]] : [["Queued", 2], ["Solving", 5.3]])), ["Saved on PACE", 1.9], ["On your laptop", 1.9]];
  const solve = kind.findIndex(([k]) => k === "Solving"), mesh = kind.findIndex(([k]) => k === "Meshing");
  const stages = kind.map(([label, share], i) => ({ label, share, note: i === solve && c.points_total ? `${c.points} of ${c.points_total} angles` : i === solve && c.iterations ? `${(c.iteration || 0).toLocaleString()} of ${c.iterations.toLocaleString()}` : "" }));
  if (c.state === "finished") return pathLine(stages, home >= 1 ? stages.length : stages.length - 1.01, "home", undefined, home || 0);
  const place = { saving: stages.length - 1.6, queued: .45, starting: .8 }[c.state];
  const at = place ?? ((c.iteration || c.points) && solve >= 0 ? solve + Math.min(.98, c.progress) : c.stage === "solving" || c.state === "solving" ? solve + .02 : (c.stage === "meshing" || c.state === "meshing") && mesh >= 0 ? mesh + .5 : .6);
  return pathLine(stages, at, { failed: "fail", stopped: "halt", restarting: "halt", unknown: "halt", incomplete: "fail" }[c.state] || "live");
}

function caseTable(run) {
  const columns = run.table?.columns || [];
  const parameterWidths = columns.map(c => Math.max(100, Math.min(240, c.length * 8 + 24)));
  const widths = [100, ...parameterWidths, 184, 140, 120, 120];
  const cell = (value, props = {}) => h("td", {...props, title: String(value)}, value);
  return h("div", { class: "scroll case-scroll", tabindex: "0", "data-key": "cases-scroll", "aria-label": "Scrollable cases table" },
    h("table", {class: "case-table", style: `min-width:${widths.reduce((a,b)=>a+b,0)}px`},
      h("caption", { class: "sr" }, "Cases in this run"),
      h("colgroup", {}, widths.map((w,i)=>h("col",{style:i===widths.length-4?undefined:`width:${w}px`}))),
      h("thead", {}, h("tr", {}, h("th", {}, "Case"), columns.map((c) => h("th", { class: "num", title:c }, c)), h("th", {}, "Status"), h("th", {}, "Progress"), h("th", {}, "Time left"), h("th", { class: "num" }, "Solved file"))),
      h("tbody", {}, run.cases.map((c) => h("tr", {}, h("td", {}, h("a", { href: `#/runs/${run.id}/${c.case}`, "data-key": "case-" + c.case }, `Case ${c.case}`)), columns.map((_, i) => cell(run.table.rows[c.case]?.[i] ?? "", {class:"num"})),
        cell(c.label, {style: c.state === "failed" || c.invalid?.length ? "color:var(--red-deep);font-weight:700" : ""}), h("td", {}, meter(c.progress, c.state)), cell(c.state === "solving" ? duration(c.minutes_left) : ""),
        cell(c.results.length ? size(c.results.reduce((n, f) => n + f.size, 0)) : "", {class:"num"}))))));
}

async function addOld() {
  const id = await ask("Add a results folder from PACE", (close) => {
    const pick = h("select", {}), trouble = h("div", {}), button = h("button", { class: "primary", type: "button", disabled: true }, "Add this folder");
    const note = h("p", { class: "quiet small", role: "status" }, "Looking for results folders on PACE.");
    quickly("/results-folders", ({ folders }) => {
      const kept = pick.value, fresh = folders.filter((f) => !f.added), old = folders.filter((f) => f.added);
      const option = (f) => h("option", { value: f.path, disabled: f.added }, `${f.path}, ${f.cases === 1 ? "1 case" : f.cases + " cases"}, ${when(f.changed)}`);
      pick.replaceChildren(...fresh.map(option), ...(old.length ? [h("optgroup", { label: "Already in your runs" }, old.map(option))] : []));
      if (fresh.length) pick.value = fresh.some((f) => f.path === kept) ? kept : fresh[0].path; else pick.selectedIndex = -1;
      button.disabled = !fresh.length;
      note.textContent = fresh.length ? "Only folders with case folders inside are listed. For one that's deeper down, open it under PACE files." : old.length ? "Every results folder is already in your runs." : "No results folders found. If yours is deeper down, open it under PACE files and add it there.";
    }).catch((p) => { note.textContent = ""; trouble.replaceChildren(problemBox(p)); });
    button.addEventListener("click", async () => { const r = await working(button, trouble, () => api("/adopt", { folder: pick.value })); if (r) close(r.run); });
    return [h("p", {}, "Choose a results folder on PACE, one with case_0, case_1 and so on inside. Nothing in it is moved or changed."), field("Folder", pick), note, trouble, h("div", { class: "row" }, button, h("button", { type: "button", onclick: () => close() }, "Cancel"))];
  });
  if (id) location.hash = `#/runs/${id}`;
}

/** Runs whose folder isn't where it was, and couldn't be found again. */
function lostRuns(box, lost, reload) {
  const key = JSON.stringify(lost);
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  const trouble = h("div", {});
  box.replaceChildren(...(lost.length ? [h("h2", {}, "Folder not found"), h("p", { class: "quiet small" }, "These were moved or deleted on PACE. If you moved one, add it again from its new place."),
    h("ul", {}, lost.map((r) => h("li", {}, h("code", {}, r.was), h("button", { class: "link", type: "button", "aria-label": `Take ${r.was} off the list`, onclick: async (e) => { if (await working(e.currentTarget, trouble, () => api("/files/delete", { path: `pace_runs/${r.id}`, kind: "link" }))) reload(); } }, "Take it off the list")))), trouble] : []));
}
