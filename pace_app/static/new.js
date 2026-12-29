import { api, ask, clearFields, confirm, count, field, h, icon, iconButton, markField, problemBox, size, when, working, quickly } from "./lib.js";
import { pathLine } from "./plots.js";
import { claim, mayStopUpload, onUpload, startUpload, stopUpload, upload, uploading, uploadText } from "./saves.js";

// Pure case-table parsing, validation, and bounded range expansion.
const MAX_CASES = 500;
const NUMBER_SOURCE = "[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?";
const DECIMAL = new RegExp("^" + NUMBER_SOURCE + "$");
const RANGE = new RegExp("^(" + NUMBER_SOURCE + ")\\s+to\\s+(" + NUMBER_SOURCE + ")\\s+by\\s+(" + NUMBER_SOURCE + ")$", "i");
const isNumber = value => DECIMAL.test(String(value ?? "").trim()) && Number.isFinite(Number(value));
const isId = name => /^id$/i.test(name);
const limit = () => new Error("That makes more than 500 cases. Split the sweep into smaller runs.");

function namesOf(columns, allowId = false) {
  if (!Array.isArray(columns) || !columns.length) throw new Error("Name at least one parameter.");
  const names = columns.map(c => String(c ?? "").trim());
  if (names.some(c => !c)) throw new Error("Name every parameter column or remove unused columns.");
  if (names.some(c => /[,\t\r\n"]/.test(c))) throw new Error("Parameter names cannot contain commas, quotes, tabs or line breaks.");
  if (!allowId && names.some(isId)) throw new Error("ID is reserved for case numbers. Remove that parameter column.");
  const keys = names.map(n => isId(n) ? "ID" : n);
  if (new Set(keys).size !== keys.length) throw new Error("Parameter names must be unique.");
  return names;
}

function validateTable(columns, rows) {
  const names = namesOf(columns);
  if (!Array.isArray(rows) || !rows.length) throw new Error("Add at least one case.");
  if (rows.length > MAX_CASES) throw limit();
  const data = rows.map((row, i) => {
    if (!Array.isArray(row) || row.length !== names.length) throw new Error("Case " + i + " must have exactly " + names.length + " values.");
    return row.map((value, j) => {
      const v = String(value ?? "").trim();
      if (!isNumber(v)) throw new Error("Case " + i + ": " + names[j] + " needs a finite number.");
      return v;
    });
  });
  return {columns: names, rows: data};
}

// Excel can quote a CSV cell even if the name or numeric value has no comma.
function parseLine(line, separator, lineNumber) {
  const cells = [];
  let cell = "", quoted = false, closed = false;
  const bad = () => new Error("Invalid quoting on line " + lineNumber + ".");
  for (let i=0; i<line.length; i++) {
    const c = line[i];
    if (quoted) {
      if (c === '"') {
        if (line[i+1] === '"') { cell += '"'; i++; }
        else { quoted = false; closed = true; }
      } else cell += c;
    } else if (c === separator) {
      cells.push(cell.trim()); cell = ""; closed = false;
    } else if (closed) {
      if (!/\s/.test(c)) throw bad();
    } else if (c === '"') {
      if (cell.trim()) throw bad();
      cell = ""; quoted = true;
    } else cell += c;
  }
  if (quoted) throw bad();
  cells.push(cell.trim());
  return cells;
}

function parseSweepTable(text, currentColumns) {
  const lines = String(text).replace(/^\uFEFF/, "").split(/\r\n|\n|\r/).filter(line => line.trim());
  if (!lines.length) throw new Error("The case table is empty.");
  if (lines.length > MAX_CASES + 1) throw limit();
  const separator = lines[0].includes("\t") ? "\t" : ",";
  const records = lines.map((line,i) => parseLine(line, separator, i+1));
  const header = !records[0].every(isNumber);
  let names;
  if (header) {
    names = namesOf(records.shift(), true);
    if (names.some(isNumber)) throw new Error("The first row must contain all parameter names or all numeric values.");
  } else names = namesOf(currentColumns);
  if (!records.length) throw new Error("The table needs at least one data row.");
  if (records.length > MAX_CASES) throw limit();
  records.forEach((row,i) => {
    if (row.length !== names.length) throw new Error("Row " + (i + (header ? 2 : 1)) + " has " + row.length + " values; expected " + names.length + ". Include a header if your columns have changed.");
  });
  const keep = names.map((name,i) => isId(name) ? -1 : i).filter(i => i >= 0);
  return validateTable(keep.map(i => names[i]), records.map(row => keep.map(i => row[i])));
}

function combine(text) {
  const lines = String(text).split(/\r?\n/).filter(l => l.trim());
  if (!lines.length) throw new Error("Write at least one parameter.");
  const axes = [];
  let total = 1;
  for (const line of lines) {
    const m = line.match(/^\s*([^=:]+?)\s*[=:]\s*(.+?)\s*$/);
    if (!m) throw new Error("Write each line as a parameter name, an equals sign, then values.");
    const name = m[1].trim(), range = m[2].match(RANGE);
    namesOf([...axes.map(a => a[0]), name]);
    let values;
    if (range) {
      const [a, b, by] = range.slice(1).map(Number);
      if (![a,b,by].every(Number.isFinite) || by === 0 || (b !== a && Math.sign(b-a) !== Math.sign(by))) {
        throw new Error("Use a non-zero step toward the end of the range for " + name + ".");
      }
      const ratio = (b === a ? 0 : (b-a)/by);
      const n = Math.floor(ratio + 1e-9) + 1;
      if (!Number.isFinite(n) || n > Math.floor(MAX_CASES/total)) throw limit();
      values = Array.from({length:n}, (_,i) => {
        const raw = a+i*by, rounded = Number(raw.toPrecision(15));
        return String(Math.abs(rounded-raw) <= Math.abs(by)*1e-9 ? rounded : raw);
      });
      if (new Set(values).size !== values.length) throw new Error("The step for " + name + " is too small for numeric precision.");
    } else {
      values = m[2].split(/[,\s]+/).filter(Boolean);
      if (!values.length || values.some(v => !isNumber(v))) throw new Error(name + " has a value that isn't a finite number.");
      if (values.length > Math.floor(MAX_CASES/total)) throw limit();
    }
    axes.push([name, values]);
    total *= values.length;
  }
  let rows = [[]];
  for (const [, values] of axes) rows = rows.flatMap(r => values.map(v => [...r, v]));
  return validateTable(axes.map(([name]) => name), rows);
}

// ----------------------------------------------------------------------
// New run, in three steps: the simulation, what to run, then check and submit.

const STEPS = ["Simulation", "Cases", "Check and submit"];
const KINDS = {
  single: ["One simulation", "Runs the file once, with the settings saved inside it."],
  sweep: ["Parameter sweep", "Runs independent cases by varying numeric global parameters in your .sim."],
  rbv: ["Staged parameter sweep", "Meshes once per case, then changes a global parameter in successive stages, reusing the flow solution."],
  continuation: ["Sideslip continuation", "Starts from a solved file and steps the angle, reusing each solution for the next."],
  mesh: ["Mesh only", "Builds the mesh, saves the file and stops."],
  scripts: ["Team scripts", "Runs the imported scripts exactly as written. They decide the mesh, solver settings and iterations."],
};
const load = () => { try { return JSON.parse(sessionStorage.getItem("pace-draft")); } catch { return null; } };
const store = (draft) => { try { sessionStorage.setItem("pace-draft", JSON.stringify(draft)); } catch { /* private window */ } };
/** Which draft is waiting on the New run page, if any. */
export const draftId = () => load()?.id;
/** Start the next new run from these settings: a preset, or an earlier run. */
export function useDraft(spec, from = "", { step = 0, all = false, advanced = false } = {}) { store({ id: crypto.randomUUID(), spec: { ...spec, rows: spec.planned?.length ? spec.planned : spec.rows || [], planned: [] }, step, from, all, advanced, prepared: true }); }

/** Keep the draft pointing at its simulation after a rename in PACE files. */
export function renamedOnPace(from, to) {
  const draft = load(), fix = (p) => p === from ? to : p?.startsWith(from + "/") ? to + p.slice(from.length) : p;
  if (!draft?.spec) return;
  draft.spec.sim = fix(draft.spec.sim); draft.spec.folder = fix(draft.spec.folder);
  if (draft.file?.path) { draft.file.path = fix(draft.file.path); draft.file.name = draft.file.path.split("/").pop(); }
  store(draft);
}

export function newRunView(main, _, app) {
  const { defaults, email } = app.state, saved = load();
  const spec = { ...defaults, email, ...(saved?.spec || {}) };
  if (!spec.email) spec.email = email;
  if (spec.kind === "continuation" && spec.cfl === "ramp") spec.cfl = "file";
  let step = saved?.step || 0, file = saved?.file || (saved?.spec?.sim ? { path: saved.spec.sim, name: saved.spec.sim.split("/").pop() } : null), from = saved?.from || "", checking = null, paid = false, testOnly = !saved?.all, checked = null;
  const id = saved?.id || crypto.randomUUID(), mine = () => upload?.owner === id, sendingMine = () => mine() && uploading();
  const keep = () => store({ id, spec, step, file, from, all: !testOnly, advanced: saved?.advanced });
  const form = h("form", { class: "stack", onsubmit: (e) => { e.preventDefault(); next(); } }), side = h("aside", { "aria-label": "Summary" }), track = h("div", { class: "track" });
  main.append(h("div", { class: "wizard" }, track, form, side));
  document.body.classList.add("on-new");
  const resumed = !!saved && !from && !saved.prepared && (saved.step > 0 || !!saved.file || !!saved.spec?.name);
  async function startOver() {
    if (mine()) { if (!await mayStopUpload()) return; stopUpload(); }
    sessionStorage.removeItem("pace-draft");
    app.refresh();
  }

  const set = (key, value, redraw) => { spec[key] = value; keep(); summary(); if (redraw) draw(); };
  const text = (key, props = {}) => h("input", { value: spec[key] ?? "", oninput: (e) => set(key, e.target.value), ...props });
  const num = (key, props = {}) => h("input", { type: "number", inputmode: "decimal", step: "any", value: String(spec[key] ?? ""), oninput: (e) => set(key, e.target.value === "" ? null : Number(e.target.value)), ...props });
  const tick = (key, title, help, redraw) => h("label", { class: "choice" }, h("input", { type: "checkbox", checked: !!spec[key], onchange: (e) => set(key, e.target.checked, redraw) }), h("span", {}, h("b", {}, title), help && h("small", {}, help)));
  const table = () => ["sweep", "rbv"].includes(spec.kind) || (spec.kind === "scripts" && spec.rows.length > 0);
  const fileStopping = () => ["single", "sweep"].includes(spec.kind) && spec.use_file_stopping;
  const CFL_KINDS = ["single", "sweep", "continuation", "rbv"];
  const cflWords = () => !CFL_KINDS.includes(spec.kind) ? "" : spec.cfl === "fixed" ? `CFL fixed at ${spec.cfl_value}` : spec.cfl === "ramp" ? `CFL ramps to ${spec.cfl_value}` : "CFL from the file";
  const leafOf = (name) => (name || "").trim().replace(/[^A-Za-z0-9_.-]+/g, "_").replace(/^\.+|\.+$/g, "").slice(0, 60) || "Results";
  const where = () => `${spec.folder || "pace_runs"}/${leafOf(spec.name)}`;
  const machine = () => `${Number(spec.nodes) > 1 ? `${spec.nodes} computers \u00d7 ` : ""}${spec.cores} cores, up to ${spec.hours} h`;
  const cases = () => spec.kind === "continuation" && spec.outer_name ? Math.max(1, Math.round((spec.outer_end - spec.outer_start) / spec.outer_step) + 1) : table() ? (step === 2 && testing() ? 1 : spec.rows.length) : 1;

  function summary() {
    const item = (label, value) => value && [h("dt", {}, label), h("dd", {}, value)];
    side.replaceChildren(...[h("h2", {}, spec.name || "Your run"), h("dl", {}, [
      item("Simulation", file?.name || (sendingMine() && `${upload.name}, uploading`)), item("Folder on PACE", spec.name && where()), item("Running", KINDS[spec.kind][0] + (table() || cases() > 1 ? `, ${count(cases(), "case")}` : "")),
      item("Iterations", spec.kind === "scripts" ? "Set by the scripts" : spec.kind === "rbv" ? spec.stages.reduce((n, x) => n + Number(x[1] || 0), 0).toLocaleString() + " per case" : fileStopping() ? "Stopping criteria in the .sim" : ["single", "sweep"].includes(spec.kind) && Number(spec.iterations).toLocaleString()),
      item("Queue", spec.queue === "embers" ? "Free" : `Paid, from ${spec.account}`), item("Computer", machine()), item("Started from", from)].filter(Boolean).map((pair) => h("div", {}, pair))),
      spec.custom_macros?.length > 0 && h("p", { class: "quiet small", style: "margin-top:10px" }, `${spec.custom_macros.length} custom macro(s) will run ${spec.kind === "scripts" ? "before the scripts" : "before solving"}.`),
      resumed && h("p", { class: "quiet small", style: "margin-top:16px" }, "These are the settings you were working on earlier."),
      (resumed || from || file || step > 0) && h("p", { style: "margin-top:10px" }, h("button", { class: "link", type: "button", onclick: startOver }, "Start over"))].filter(Boolean));
  }

  function draw(focus) {
    track.replaceChildren(pathLine(STEPS.map((label) => ({ label, share: 1 })), step + .5, "live", STEPS.map((label, i) => h("button", { type: "button", disabled: i >= step, onclick: () => go(i) }, label))));
    form.replaceChildren(...[[simulation, whatToRun, review][step]()].flat().filter(Boolean));
    summary();
    if (focus) { form.querySelector("h1")?.focus(); window.scrollTo(0, 0); }
  }
  function go(to) { step = to; keep(); draw(true); }
  const heading = (words) => h("h1", { tabindex: "-1", style: "outline:none" }, words);
  const end = (label, back = true) => h("div", { class: "steps-end" }, h("button", { class: "primary" }, label), back && h("button", { type: "button", onclick: () => go(step - 1) }, "Back"));

  function next() {
    clearFields(form);
    const stop = (detail, message, help = "") => markField(form, { detail, message, help });
    if (step === 0) {
      if (!spec.sim && !sendingMine()) return stop("sim", "Choose a simulation first");
      if (!spec.name.trim()) return stop("name", "Give the run a name");
      if (!/^[A-Za-z0-9_.-]+(\/[A-Za-z0-9_.-]+)*$/.test(spec.folder || "pace_runs") || (spec.folder || "").split("/").some((p) => p === "." || p === "..")) return stop("folder", "A folder name can only use letters, numbers, dots, dashes and underscores", "Put / between a folder and the one inside it.");
    }
    if (step === 1 && table()) {
      try { Object.assign(spec, validateTable(spec.columns, spec.rows)); }
      catch (error) { return stop("rows", error.message); }
    }
    if (step === 1 && spec.kind === "rbv") {
      if (!spec.stage_parameter?.trim() || /^ID$/i.test(spec.stage_parameter.trim())) return stop("stage_parameter", "Enter the exact scalar parameter name");
      if (!spec.stages.length || spec.stages.some(r => r[0] === null || !Number.isFinite(r[0]) || !Number.isInteger(r[1]) || r[1] < 1) || spec.stages.reduce((n, r) => n + r[1], 0) > 100000)
        return stop("stages", "Every stage needs a finite value and a positive whole iteration count (100,000 total maximum).");
    }
    if (step === 1 && !spec.sim) return form.querySelector(".steps-end").after(h("p", { class: "problem", role: "alert" }, sendingMine() ? "The file is still uploading. You can go on as soon as it's done." : "Go back and choose a simulation first."));
    if (step < 2) return go(step + 1);
    submit();
  }

  // When the upload lands, take the file, whichever step is showing.
  let showUpload = () => {};
  const landed = () => mine() && upload.state === "done" && !file;
  const take = () => { file = upload.result; spec.sim = file.path; stopUpload(); keep(); };
  const unhook = onUpload(() => {
    if (landed()) { take(); form.querySelectorAll(".steps-end ~ .problem").forEach((e) => e.remove()); }
    if (step === 0) showUpload();
    summary();
  });

  // ---------------------------------------------------------------- step 1
  function simulation() {
    const name = text("name", { placeholder: "Kestrel alpha 12", maxlength: 60 }), place = h("div", { "data-field": "sim", class: "stack" });
    const choose = (f) => {
      file = f; spec.sim = f.path;
      if (!spec.name) { spec.name = f.name.replace(/\.sim$/i, "").replace(/[_-]+/g, " ").trim().slice(0, 60); name.value = spec.name; }
      keep(); summary(); picker();
    };
    function picker() {
      if (!file && mine()) return sending();
      if (file) {
        place.replaceChildren(h("div", { class: "picked" }, h("div", {}, h("b", {}, file.name), h("p", { class: "quiet small" }, file.size ? `${size(file.size)}, on PACE` : "On PACE")), h("button", { class: "link", type: "button", onclick: () => { file = null; spec.sim = ""; keep(); summary(); picker(); } }, "Choose a different file")));
        return;
      }
      const input = h("input", { type: "file", accept: ".sim", class: "sr", tabindex: "-1", onchange: () => input.files[0] && send(input.files[0]) });
      const drop = h("div", { class: "drop", ondragover: (e) => { e.preventDefault(); drop.classList.add("over"); }, ondragleave: () => drop.classList.remove("over"), ondrop: (e) => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files[0]) send(e.dataTransfer.files[0]); } },
        h("h3", {}, "From this laptop"), h("p", { class: "quiet" }, "Drop a .sim file here, or choose one."), h("button", { type: "button", onclick: () => input.click() }, "Choose a .sim file"), input);
      const list = h("div", { class: "pick-list" }, h("p", { class: "quiet", style: "padding:12px 0" }, "Looking for files on PACE."));
      const search = h("input", { type: "search", placeholder: "Find by name", "aria-label": "Find a file on PACE", hidden: true });
      place.replaceChildren(drop, h("div", {}, h("h3", { style: "margin-bottom:10px" }, "Already on PACE"), search, list));
      quickly("/sims", ({ sims }) => {
        if (file || !place.contains(list)) return;
        const fill = () => {
          const found = sims.filter((f) => f.path.toLowerCase().includes(search.value.toLowerCase()));
          list.replaceChildren(...(found.length ? found.map((f) => h("label", {}, h("input", { type: "radio", name: "sim", onchange: () => choose(f) }), h("span", {}, h("b", {}, f.name), h("small", { class: "quiet small" }, f.path.includes("/") ? f.path.slice(0, f.path.lastIndexOf("/")) : "Scratch folder")), h("span", { class: "quiet small" }, `${size(f.size)}, ${when(f.changed)}`)))
            : [h("p", { class: "quiet", style: "padding:12px 0" }, sims.length ? "No file matches that." : "No .sim files there yet. Upload one above.")]));
        };
        search.hidden = sims.length < 6; search.oninput = fill; fill();
        const wanted = spec.sim && sims.find((f) => f.path === spec.sim);
        if (wanted) choose(wanted);
      }).catch((problem) => list.replaceChildren(problemBox(problem)));
    }
    async function send(f, replace = false) {
      if (!/\.sim$/i.test(f.name)) { place.append(h("div", { class: "problem", role: "alert" }, `${f.name} isn't a .sim file`)); return; }
      if (!spec.name) { spec.name = f.name.replace(/\.sim$/i, "").replace(/[_-]+/g, " ").trim().slice(0, 60); name.value = spec.name; }
      if (!await mayStopUpload("Stop it and upload this one")) return;
      startUpload(f, id, replace); keep(); summary(); picker();
    }
    /** The upload itself lives in uploads.js; this only shows how it's going. */
    function sending() {
      const u = upload;
      if (u.state === "exists") {
        place.replaceChildren(h("div", { class: "notice" }, h("h3", {}, u.problem.title), h("p", {}, u.problem.help), h("div", { class: "row" },
          h("button", { class: "primary", type: "button", onclick: () => { const path = u.problem.detail; stopUpload(); choose({ path, name: path.split("/").pop(), size: u.size }); } }, "Use the copy on PACE"),
          h("button", { type: "button", onclick: () => send(u.file, true) }, "Replace it"), h("button", { class: "link", type: "button", onclick: () => { stopUpload(); picker(); } }, "Cancel"))));
      } else if (u.state === "failed") {
        place.replaceChildren(problemBox(Object.assign(new Error(u.problem.title), u.problem), h("button", { class: "primary", type: "button", onclick: () => send(u.file) }, "Try again"), h("button", { type: "button", onclick: () => { stopUpload(); picker(); } }, "Choose a different file")));
      } else if (u.state !== "done") {
        const bar = place.querySelector(".sending"), share = u.done / u.size * 100;
        if (bar) { bar.querySelector("i").style.width = share + "%"; bar.querySelector(".meter").setAttribute("aria-valuenow", Math.round(share)); bar.querySelector("p").textContent = uploadText(u); return; }
        place.replaceChildren(h("div", { class: "picked sending", style: "display:grid" }, h("b", {}, `Uploading ${u.name}`),
          h("div", { class: "meter", role: "progressbar", "aria-label": "Upload", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": Math.round(share) }, h("i", { style: `width:${share}%` })), h("p", { class: "quiet small" }, uploadText(u)),
          h("p", { class: "small" }, "You can carry on setting up the run, or look around the app. Keep this tab open and the laptop awake until it's done."), h("button", { class: "link danger", type: "button", style: "justify-self:start", onclick: async () => { if (await mayStopUpload()) { stopUpload(); picker(); } } }, "Stop the upload")));
      }
    }
    showUpload = picker;
    picker();
    const folder = h("input", { value: spec.folder || "pace_runs", list: "pace-folders", spellcheck: "false", autocapitalize: "none", autocomplete: "off", oninput: (e) => { set("folder", e.target.value.trim()); tellWhere(); } });
    const folders = h("datalist", { id: "pace-folders" });
    const folderField = field("Folder on PACE", folder, " ", "folder"), folderNote = folderField.querySelector("small");
    const tellWhere = () => { folderNote.textContent = `Pick a folder in your scratch folder, or type a new name. This run goes in ${where()}${spec.folder && spec.folder !== "pace_runs" ? ", and is listed under Your runs as well" : ""}.`; };
    name.addEventListener("input", tellWhere);
    tellWhere();
    quickly("/files?path=", (d) => folders.replaceChildren(...d.items.filter((i) => i.folder && !["pace_sims", ".starhome"].includes(i.name) && !i.name.startsWith(".")).map((i) => h("option", { value: i.name })))).catch(() => {});
    return [heading("Which simulation?"), place, field("Name this run", name, "Something you'll recognize later. Its folder on PACE gets this name.", "name"), folderField, folders, end("Next", false)];
  }

  // ---------------------------------------------------------------- step 2
  function whatToRun() {
    const choice = (kind) => h("label", { class: "choice" }, h("input", { type: "radio", name: "kind", checked: spec.kind === kind, onchange: () => {
      if (kind === "rbv" && !spec.stages.length) {
        spec.stage_parameter = spec.columns[0] || "";
        spec.stage_switch_model = false;
        spec.stages = [[null, 1000, false]];
      }
      if (kind === "rbv" && !spec.rows.length) { spec.columns = [spec.stage_parameter || "parameter"]; spec.rows = [["0"]]; }
      if (kind === "sweep" && !spec.columns.length) { spec.columns = ["alpha"]; spec.rows = [["0"], ["4"], ["8"]]; }
      if (kind === "continuation" && spec.cfl === "ramp") spec.cfl = "file";   // its macro can't ramp, so never carry that over
      set("kind", kind, true); form.querySelector("input[name=kind]:checked")?.focus();
    } }), h("span", {}, h("b", {}, KINDS[kind][0]), h("small", {}, KINDS[kind][1])));
    const more = ["rbv", "continuation", "mesh"];
    const parts = [heading("What should it run?"), h("fieldset", {}, h("legend", { class: "sr" }, "Kind of run"), h("div", { class: "choices" }, spec.entry && choice("scripts"), choice("single"), choice("sweep")),
      h("details", { open: more.includes(spec.kind) }, h("summary", {}, "More kinds of run"), h("div", { class: "choices" }, more.map(choice))))];
    if (["single", "sweep"].includes(spec.kind)) parts.push(
      tick("use_file_stopping", "Use stopping criteria from the simulation", "Run until STAR-CCM+ stops according to the .sim. No fixed iteration limit or estimated finish time is imposed by Pace.", true),
      !fileStopping() && h("div", { class: "grid" }, field("Iterations", num("iterations", { min: 1, step: 1 }), "How long the solver runs. 1,000 is a common start.", "iterations")),
      tick("mesh", "Build the mesh first", "Keep this on if any parameter changes geometry or requires remeshing. Turn it off only if the existing mesh is valid."));
    if (spec.kind === "scripts") parts.push(h("details", {}, h("summary", {}, `Read the scripts (starts with ${spec.entry})`),
      Object.keys(spec.custom_scripts).sort((a, b) => (b === spec.entry) - (a === spec.entry) || a.localeCompare(b)).map((f) => h("details", {}, h("summary", {}, f), h("pre", { class: "lines" }, spec.custom_scripts[f].slice(0, 60000))))));
    if (table()) parts.push(caseTable());
    if (spec.kind === "rbv") parts.push(stageTable());
    if (spec.kind === "continuation") parts.push(h("div", { class: "grid" }, field("Angle parameter", text("beta_name"), "Its exact name in the .sim.", "beta_name"), field("First angle", num("beta_start"), "Leave empty to start where the file is.", "beta_start"), field("Last angle", num("beta_end"), null, "beta_end"), field("Step", num("beta_step"), null, "beta_step"),
      field("Fewest iterations per angle", num("beta_min"), null, "beta_min"), field("Most iterations per angle", num("beta_max"), null, "beta_max")),
      tick("beta_fixed", "Always run the most iterations", "Otherwise it moves on when the forces settle."), tick("beta_keep", "Keep a solved file for every angle", "Often 2 to 6 GB each."),
      h("details", { open: !!spec.outer_name }, h("summary", {}, "Sweep a second parameter"), h("div", { class: "grid" }, field("Second parameter", text("outer_name", { placeholder: "Alpha" }), null, "outer_name"), field("Start", num("outer_start"), null, "outer_start"), field("End", num("outer_end"), null, "outer_end"), field("Step", num("outer_step"), null, "outer_step"))));
    return [...parts, end("Next")];
  }

  function caseTable() {
    const box = h("div", { class: "stack", "data-field": "rows" });
    const trouble = h("p", {class:"problem",role:"alert",hidden:true});
    const report = error => { trouble.hidden = false; trouble.textContent = error.message; };
    const clear = () => { trouble.hidden = true; trouble.textContent = ""; };
    const paste = text => {
      try {
        Object.assign(spec, parseSweepTable(text, spec.columns));
        clear(); keep(); summary(); redraw();
      } catch (error) { report(error); }
    };
    const redraw = () => {
      const grid = h("table", { class: "cases", onpaste: (e) => { const t = e.clipboardData.getData("text"); if (/[\t\r\n,]/.test(t.trim())) { e.preventDefault(); paste(t); } } },
        h("thead", {}, h("tr", {}, h("th", { class: "n" }, "Case"), spec.columns.map((c, i) => h("th", {}, h("input", { value: c, "aria-label": `Parameter ${i + 1} name`, placeholder: "alpha", spellcheck: "false", style: `min-width:${Math.max(9, c.length + 4)}ch`, oninput: (e) => { spec.columns[i] = e.target.value; keep(); } }))), h("th", {}, h("button", { type: "button", onclick: () => { spec.columns.push(""); spec.rows.forEach((r) => r.push("")); keep(); redraw(); box.querySelectorAll("th input")[spec.columns.length - 1].focus(); } }, "Add a parameter")))),
        h("tbody", {}, spec.rows.map((row, r) => h("tr", {}, h("td", { class: "n" }, r), spec.columns.map((c, i) => h("td", {}, h("input", { value: row[i] ?? "", inputmode: "decimal", "aria-label": `Case ${r}, ${c || "parameter " + (i + 1)}`, oninput: (e) => { row[i] = e.target.value; keep(); } }))), h("td", {}, iconButton("bin", `Remove case ${r}`, () => { spec.rows.splice(r, 1); keep(); summary(); redraw(); }, true))))));
      const csv = h("input", { type: "file", accept: ".csv,text/csv", class: "sr", tabindex: "-1", onchange: async () => { try { if(csv.files[0]) paste(await csv.files[0].text()); } catch(error) { report(error); } finally { csv.value = ""; } } });
      box.replaceChildren(h("div", {}, h("h2", {}, "Cases"), h("p", { class: "quiet" }, "One row per case, one column per numeric global parameter. Use its exact .sim name and display units. Paste from a spreadsheet or build ranges.")), h("div", { class: "scroll", style: "max-height:420px;overflow:auto" }, grid), trouble,
        h("div", { class: "row" }, h("button", { type: "button", onclick: () => { if(spec.rows.length >= MAX_CASES) return report(new Error("The limit is 500 cases. Split the sweep into smaller runs.")); clear(); spec.rows.push([...(spec.rows.at(-1) || spec.columns.map(() => ""))]); keep(); summary(); redraw(); box.querySelector("tbody tr:last-child input")?.focus(); } }, "Add a case"), h("button", { class: "link", type: "button", onclick: ranges }, "Build from ranges"), h("button", { class: "link", type: "button", onclick: () => csv.click() }, "Open a CSV file"), csv, spec.columns.length > 1 && h("button", { class: "link", type: "button", onclick: () => { spec.columns.pop(); spec.rows.forEach((r) => r.length = spec.columns.length); keep(); redraw(); } }, "Remove last parameter")));
    };
    async function ranges() {
      const made = await ask("Build cases from ranges", (close) => {
        const area = h("textarea", { rows: 4, placeholder: "alpha = -4 to 20 by 4\nbeta = 0, -7" }), trouble = h("p", { class: "problem", role: "alert" });
        return [h("p", {}, "One parameter per line. You get a case for every combination."), field("Ranges", area, "Write a range as \u201c-4 to 20 by 4\u201d, \u201c20 to 0 by -5\u201d, or list the values with commas."), trouble,
          h("div", { class: "row" }, h("button", { class: "primary", type: "button", onclick: () => { try { close(combine(area.value)); } catch (e) { trouble.textContent = e.message; } } }, "Make the cases"), h("button", { type: "button", onclick: () => close() }, "Cancel"))];
      });
      if (made) { spec.columns = made.columns; spec.rows = made.rows; clear(); keep(); summary(); redraw(); }
    }
    redraw();
    return box;
  }

  function stageTable() {
    const box = h("div", { class: "stack", "data-field": "stages" }), redraw = () => box.replaceChildren(h("div", {}, h("h2", {}, "Stages"), h("p", { class: "quiet" }, "Each stage starts from the previous solution, using the same mesh. Change only parameters that do not require remeshing. Stage values override this parameter's case-table value during solving."),
      field("Staged parameter", text("stage_parameter", {placeholder:"Exact parameter name"}), "Exact global parameter name; enter values in its display units.", "stage_parameter"),
      tick("stage_switch_model", "Set SST Linear / QCR per stage", "Turn off to retain the constitutive model in the .sim. SST K-omega is required when enabled.", true)), h("div", { class: "scroll" }, h("table", { class: "cases", style: "width:auto" }, h("thead", {}, h("tr", {}, ["Stage", "Parameter value", "Iterations", ...(spec.stage_switch_model ? ["QCR"] : []), ""].map((t) => h("th", { style: "padding:8px 12px" }, t)))),
      h("tbody", {}, spec.stages.map((row, r) => h("tr", {}, h("td", { class: "n" }, r + 1), [0, 1].map((i) => h("td", {}, h("input", { type: "number", step: i ? 1 : "any", min: i ? 1 : undefined, value: String(row[i] ?? ""), "aria-label": `Stage ${r + 1} ${i ? "iterations" : "parameter value"}`, oninput: (e) => { row[i] = e.target.value === "" ? null : Number(e.target.value); keep(); summary(); } }))), spec.stage_switch_model && h("td", { style: "padding:0 16px" }, h("input", { type: "checkbox", checked: row[2], "aria-label": `Stage ${r + 1} QCR`, onchange: (e) => { row[2] = e.target.checked; keep(); } })), h("td", {}, spec.stages.length > 1 && iconButton("bin", `Remove stage ${r + 1}`, () => { spec.stages.splice(r, 1); keep(); summary(); redraw(); }, true))))))),
      h("button", { type: "button", onclick: () => { if (spec.stages.length >= 500) return; const last = spec.stages.at(-1); spec.stages.push([last[0], last[1], last[2]]); keep(); summary(); redraw(); } }, "Add a stage"));
    redraw();
    return box;
  }

  // ---------------------------------------------------------------- step 3
  let list, submitButton, trouble;
  function review() {
    list = h("ul", { class: "checks", "aria-live": "polite" }); trouble = h("div", {});
    const again = () => { clearTimeout(checking); checking = setTimeout(check, 500); };
    const queue = (value, title, help) => h("label", { class: "choice" }, h("input", { type: "radio", name: "queue", checked: spec.queue === value, onchange: () => { paid = false; set("queue", value); charge.hidden = value !== "inferno"; agree.checked = false; ready(); again(); } }), h("span", {}, h("b", {}, title), h("small", {}, help)));
    const agree = h("input", { type: "checkbox", onchange: (e) => { paid = e.target.checked; ready(); } });
    const charge = h("label", { class: "choice notice", hidden: spec.queue !== "inferno" }, agree, h("span", {}, h("b", {}, `Yes, charge the team's account (${spec.account})`), h("small", {}, "Ask your team lead first if you're not sure.")));
    submitButton = h("button", { class: "primary" });
    const nameButton = () => { submitButton.textContent = testing() ? "Submit 1 test case" : cases() > 1 ? `Submit all ${cases()} cases` : "Submit to PACE"; };
    nameButton();
    const computer = h("div", {}, h("h2", { style: "margin-bottom:12px" }, "Computer"), h("div", { class: "grid" },
      field("Time limit in hours (walltime)", num("hours", { min: 1, step: 1 }), fileStopping() ? "Recovery uses a STAR autosave if available; otherwise it may restart solving from the pre-solve checkpoint." : "If it needs longer, it continues in a new job.", "hours"),
      field("Computers (nodes)", num("nodes", { min: 1, step: 1 }), null, "nodes"),
      field("Cores (tasks per node)", num("cores", { min: 1, step: 1 }), "On each computer.", "cores"),
      field("Memory per core in MB", num("memory", { min: 256, max: 262144, step: 1 }), "7,500 fits a standard computer with 24 cores.", "memory"),
      table() && field("Cases at once", num("at_once", { min: 1, step: 1 }), "How many cases run side by side.", "at_once")));
    computer.addEventListener("input", () => { summary(); again(); });
    const foldNote = h("small", { class: "fold-note" });
    const noteFold = () => { foldNote.textContent = [cflWords(), `account ${spec.account}`, spec.module].filter(Boolean).join(" \u00b7 "); };
    const expert = h("details", { open: !!saved?.advanced }, h("summary", {}, "More settings", foldNote), h("div", { class: "stack" },
      h("div", { class: "grid" }, field("Account (allocation)", text("account"), "The PACE account that runs it.", "account"), field("STAR-CCM+ version (module)", text("module"), null, "module")),
      CFL_KINDS.includes(spec.kind) && h("div", { class: "grid" }, field("CFL number", h("select", { onchange: (e) => { set("cfl", e.target.value); again(); } }, [["file", "Use what's in the file"], ...(spec.kind === "continuation" ? [] : [["ramp", "Ramp up slowly"]]), ["fixed", "Fixed value"]].map(([v, t]) => h("option", { value: v, selected: spec.cfl === v }, t))), "Ramping up is steadier if a case becomes unstable.", "cfl"), field("CFL value", num("cfl_value"), null, "cfl_value"), spec.kind !== "continuation" && field("Ramp over (iterations)", num("cfl_ramp"), null, "cfl_ramp")),
      ["single", "sweep"].includes(spec.kind) && [tick("save_plots", "Save plot pictures"), h("div", { class: "grid" }, field("Only these plots", h("textarea", { rows: 3, oninput: (e) => set("plots", e.target.value) }, spec.plots), "One name per line. Empty saves them all.", "plots"), field("Only these reports", h("textarea", { rows: 3, oninput: (e) => set("reports", e.target.value) }, spec.reports), "One name per line. Empty saves them all.", "reports")), tick("scene_macro", "Also run my hardcopyPlots.java", "For scene pictures. The file must be in your scratch folder.")],
      h("div", { class: "row" }, h("button", { class: "link", type: "button", onclick: preview }, "Read the files this sends"), h("button", { class: "link", type: "button", onclick: savePreset }, "Save these settings as a team preset"))));
    expert.addEventListener("input", () => { noteFold(); again(); });
    expert.addEventListener("change", noteFold);
    noteFold();
    check();
    return [heading("Check and submit"),
      table() && spec.rows.length > 1 && h("fieldset", {}, h("legend", {}, "How many cases?"), [[true, "Only the first case, as a test", `Best for a new model. If it works, one click runs all ${spec.rows.length}.`], [false, `All ${spec.rows.length} cases`, "For a model you've already run this way."]].map(([v, t, n]) => h("label", { class: "choice" }, h("input", { type: "radio", name: "test", checked: testOnly === v, onchange: () => { testOnly = v; keep(); summary(); nameButton(); again(); } }), h("span", {}, h("b", {}, t), h("small", {}, n))))),
      h("fieldset", {}, h("legend", {}, "Queue (QOS)"), h("div", { class: "choices" }, queue("embers", "Free", "PACE can interrupt the run to make room for paid work. Pace can continue from an available checkpoint."), queue("inferno", "Paid", "PACE doesn't interrupt it. The cost goes to the team's account.")), charge),
      computer, field("Email me at", text("email", { type: "email", onchange: again }), "PACE writes when the run ends.", "email"),
      expert, h("div", {}, h("h2", { style: "margin-bottom:10px" }, "Checks"), list), trouble,
      h("div", { class: "steps-end" }, submitButton, h("button", { type: "button", onclick: () => go(1) }, "Back"))];
  }
  const testing = () => table() && testOnly && spec.rows.length > 1;
  const payload = () => ({ ...spec, rows: testing() ? spec.rows.slice(0, 1) : spec.rows, planned: testing() ? spec.rows : [] });
  function ready() { submitButton.disabled = !checked || checked.some((i) => i.state === "stop") || (spec.queue === "inferno" && !paid); }
  let round = 0;
  async function check() {
    const mine = ++round;
    checked = null; ready(); clearFields(form);
    list.replaceChildren(h("li", {}, icon("wait"), h("span", {}, "Asking PACE. This takes a few seconds.")));
    try {
      const { items } = await api("/check", payload());
      if (mine !== round) return;
      checked = items;
      list.replaceChildren(...items.map((i) => h("li", { class: i.state }, icon(i.state), h("div", {}, h("b", {}, i.title), i.text && h("p", { class: "quiet" }, i.text)))));
    } catch (problem) {
      if (mine !== round || problem.code === "signed_out") return;
      list.replaceChildren(h("li", { class: "stop" }, icon("stop"), h("div", {}, h("b", {}, problem.message), problem.help && h("p", { class: "quiet" }, problem.help), problem.code !== "field" && h("button", { class: "link", type: "button", onclick: check }, "Check again"))));
      if (problem.code === "field") markQuietly(problem);
    }
    ready();
  }
  const markQuietly = (problem) => form.querySelector(`[data-field="${CSS.escape(problem.detail)}"]`)?.setAttribute("aria-invalid", "true");
  async function submit() {
    if (submitButton.disabled) return;
    const result = await working(submitButton, trouble, () => api("/runs", { ...payload(), paid_ok: paid, request_id: id }).catch((p) => { if (!(p.code === "field" && markField(form, p))) throw p; }));
    if (!result) return;
    sessionStorage.removeItem("pace-draft");
    location.hash = `#/runs/${result.run}`;
  }
  async function preview() {
    let files;
    try { ({ files } = await api("/preview", payload())); } catch (problem) { trouble.replaceChildren(problemBox(problem)); return; }
    await ask("Files this run sends", (close) => {
      const body = h("div", { class: "lines", tabindex: "0" }, files[0].text), pick = h("select", { "aria-label": "File", onchange: () => { body.textContent = files[pick.selectedIndex].text; body.scrollTop = 0; } }, files.map((f) => h("option", {}, f.name)));
      return [pick, body, h("button", { type: "button", onclick: () => close() }, "Close")];
    }, { wide: true });
  }
  async function savePreset() {
    const done = await ask("Save as a team preset", (close) => {
      const name = h("input", { maxlength: 60 }), about = h("input", { maxlength: 200 }), where = h("div", {}), button = h("button", { class: "primary" }, "Save the preset");
      const box = h("form", { class: "stack", onsubmit: async (e) => {
        e.preventDefault();
        const post = (replace) => api("/presets", { name: name.value, description: about.value, spec, replace });
        const r = await working(button, where, () => post(false).catch(async (p) => { if (p.code === "field" && markField(box, p)) return undefined; if (p.code === "exists" && await confirm(p.message, "Replacing it changes it for everyone once you share it.", "Replace it")) return post(true); if (p.code !== "exists") throw p; }));
        if (r) close(true);
      } }, h("p", {}, "It keeps the settings and the case table, not your simulation path, run name or email."), field("Preset name", name, null, "preset_name"), field("What it's for", about), where, h("div", { class: "row" }, button, h("button", { type: "button", onclick: () => close() }, "Cancel")));
      return box;
    });
    if (done) trouble.replaceChildren(h("div", { class: "notice calm", role: "status" }, h("h3", {}, "Preset saved"), h("p", {}, "To share it, commit the presets folder to GitHub.")));
  }

  draw();
  claim(id);
  if (landed()) { take(); draw(); }          // it finished while another page was open
  return () => { unhook(); clearTimeout(checking); round++; document.body.classList.remove("on-new"); claim(null); };
}
