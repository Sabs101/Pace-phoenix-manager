import { announce, api, ask, confirm, copyButton, field, h, icon, iconButton, markField, Problem, problemBox, quickly, setTheme, size, themeChoice, when, working } from "./lib.js";
import { renamedOnPace, useDraft } from "./new.js";
import { guarded, mayLeave, stopUpload } from "./saves.js";

// The smaller pages: files on PACE, team presets and settings.

export function filesView(main, parts) {
  const path = parts.join("/"), page = h("div", { class: "page" }), body = h("div", {}), trouble = h("div", {});
  const to = (p) => "#/files" + (p ? "/" + p.split("/").map(encodeURIComponent).join("/") : "");
  const input = h("input", { type: "file", class: "sr", tabindex: "-1", multiple: true });
  const add = h("button", { type: "button", onclick: () => input.click() }, "Upload files here");
  input.onchange = () => working(add, trouble, () => guarded(async () => {
    for (const f of input.files) {
      add.textContent = `Uploading ${f.name}`;
      const send = (replace) => fetch(`/api/upload?name=${encodeURIComponent(f.name)}&folder=${encodeURIComponent(path)}${replace ? "&replace=1" : ""}`, { method: "POST", headers: { "X-Pace": "1" }, body: f })
        .catch(() => { throw Object.assign(new Error(`Uploading ${f.name} stopped`), { help: "Check the VPN and your Wi-Fi, then try again." }); });
      let r = await send(false), d = await r.json();
      if (d.code === "exists" && await confirm(d.title, "The copy on PACE is replaced for good.", "Replace it", "Keep the old one")) { r = await send(true); d = await r.json(); }
      if (!r.ok && d.code !== "exists") throw Object.assign(new Error(d.title), d);
    }
    await load();
  })).finally(() => { add.textContent = "Upload files here"; input.value = ""; });

  let turn = 0;
  async function load() {
    const mine = ++turn;
    try { await quickly(`/files?path=${encodeURIComponent(path)}`, (data) => { if (mine === turn) draw(data); }); } catch (problem) { if (mine === turn) body.replaceChildren(problemBox(problem, h("a", { class: "button", href: "#/files" }, "Back to the scratch folder"))); }
  }
  function draw(data) {
    copyPath.replaceChildren(copyButton(data.full_path, "this folder's full path on PACE"));
    const cases = data.items.some((i) => i.folder && /^case_\d+$/.test(i.name)) && path && !path.startsWith("pace_runs");
    body.replaceChildren(...[cases && h("div", { class: "notice calm" }, h("h3", {}, "This looks like a results folder"), h("p", {}, "Add it to your runs to see its plots, logs and results."), h("div", { class: "row" }, h("button", { type: "button", onclick: (e) => working(e.currentTarget, trouble, async () => { location.hash = "#/runs/" + (await api("/adopt", { folder: path })).run; }) }, "Add to my runs"))),
      data.items.length ? h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Name"), h("th", { class: "num" }, "Size"), h("th", {}, "Changed"), h("th", {}, h("span", { class: "sr" }, "Actions")))),
        h("tbody", {}, data.items.map((i) => { const full = (path ? path + "/" : "") + i.name; return h("tr", {}, h("td", { style: "overflow-wrap:anywhere" }, i.folder || i.opens ? [h("a", { href: to(full) }, i.name + "/"), i.link && " (link)"] : i.name + (i.broken ? " (link to something that's gone)" : i.link ? " (link)" : "")), h("td", { class: "num" }, i.folder || i.opens || i.broken ? "" : size(i.size)), h("td", {}, when(i.changed)),
          h("td", {}, h("div", { class: "tools" }, !i.folder && !i.link && /\.sim$/i.test(i.name) && h("button", { class: "link", type: "button", onclick: () => { useDraft({ sim: full }); location.hash = "#/new"; } }, "Use in a new run"),
            !i.folder && !i.link && h("a", { class: "tool", href: `/api/download?path=${encodeURIComponent(full)}`, download: i.name, title: `Download ${i.name}`, "aria-label": `Download ${i.name}` }, icon("save")),
            copyButton(i.name, `the name ${i.name}`), !data.in_run && (i.protected ? h("span", { class: "tool" }) : iconButton("pen", `Rename ${i.name}`, () => rename(full, i))),
            i.protected ? h("span", { class: "tool" }) : iconButton("bin", `Delete ${i.name}`, (e) => remove(full, i, e.currentTarget), true)))); })))) : h("p", { class: "quiet" }, "This folder is empty.")].filter(Boolean));
  }
  async function rename(full, item) {
    const name = await ask(`Rename ${item.name}`, (close) => {
      const input = h("input", { value: item.name, spellcheck: "false", autocapitalize: "none", autocomplete: "off", maxlength: 200 }), trouble = h("div", {});
      const go = h("button", { class: "primary" }, "Rename");
      const end = item.folder || item.opens ? item.name.length : item.name.lastIndexOf(".") > 0 ? item.name.lastIndexOf(".") : item.name.length;
      setTimeout(() => { input.focus(); input.setSelectionRange(0, end); });
      return h("form", { class: "stack", onsubmit: async (e) => {
        e.preventDefault();
        const wanted = input.value.trim();
        if (wanted === item.name) return close();
        const done = await working(go, trouble, () => api("/files/rename", { path: full, kind: item.folder ? "folder" : item.link ? "link" : "file", name: wanted }));
        if (done) close(done.name);
      } }, field("New name", input), item.folder && h("p", { class: "quiet small" }, "Runs inside it stay in Your runs."), trouble, h("div", { class: "row" }, go, h("button", { type: "button", onclick: () => close() }, "Cancel")));
    });
    if (!name) return;
    renamedOnPace(full, (path ? path + "/" : "") + name);
    announce(`Renamed to ${name}`);
    await load();
  }
  async function remove(full, item, button) {
    const kind = item.folder ? "folder" : item.link ? "link" : "file";
    const warning = item.folder
      ? `This permanently deletes “${full}” and ALL files and subfolders inside it, including simulations, meshes, autosaves and results. This cannot be undone. Save anything you need first.`
      : item.link ? `This removes the shortcut “${full}”, not the folder it points to.`
      : `This permanently deletes ${size(item.size)} from PACE. It can't be undone.`;
    if (!await confirm(`Delete ${item.name}?`, warning, item.folder ? "Delete folder and contents" : `Delete the ${kind}`, "Keep it")) return;
    await working(button, trouble, async () => {
      await api("/files/delete", { path: full, kind, ...(item.folder ? {confirmed_path: full} : {}) });
      announce(`${item.name} deleted`);
      await load();
    });
  }
  const copyPath = h("span", {});
  const crumbs = h("nav", { class: "path-crumbs", "aria-label": "Folder" }, h("a", { href: "#/files" }, "Scratch folder"), parts.map((p, i) => [h("span", { "aria-hidden": "true" }, "/"), i === parts.length - 1 ? h("b", { "aria-current": "page" }, p) : h("a", { href: to(parts.slice(0, i + 1).join("/")) }, p)]));
  page.append(h("h1", {}, "PACE files"), h("p", {}, "Everything in your scratch folder on PACE. To bring a whole run home, use Save to my laptop on the run."), h("div", { class: "row", style: "justify-content:space-between" }, h("div", { class: "row" }, crumbs, copyPath), add, input), trouble, body);
  body.append(h("p", { class: "quiet" }, "Loading files."));
  main.append(page);
  load();
}

export function presetsView(main) {
  const body = h("div", {}, h("p", { class: "quiet" }, "Loading presets."));
  const trouble = h("div", {}), status = h("p", { role: "status", class: "quiet" });
  const add = h("button", { type: "button", onclick: () => addPreset() }, "Add preset");
  const macroButton = h("button", { type: "button", onclick: () => createMacroPreset() }, "Create custom macro");
  const zip = h("input", { type: "file", accept: ".zip,.java,.sh,.sbatch,.slurm,.py,.json,.csv,.txt", multiple: true, class: "sr", tabindex: "-1" });
  const folder = h("input", { type: "file", webkitdirectory: true, multiple: true, class: "sr", tabindex: "-1" });
  const zipButton = h("button", { type: "button", class: "primary", onclick: () => zip.click() }, "Import a preset");
  const folderButton = h("button", { type: "button", onclick: () => folder.click() }, "Import a folder");
  let presets = [], left = false, loading = false;
  const page = h("div", { class: "page" }, h("h1", {}, "Team presets"),
    h("div", { class: "row" }, zipButton, folderButton, add, macroButton, zip, folder),
    h("p", { class: "quiet" }, "Import a ZIP, a folder or loose scripts, or drop them on this page. Pace saves them and runs them exactly as written."),
    trouble, status, body);
  main.append(page);
  page.addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes("Files")) e.preventDefault(); });
  page.addEventListener("drop", (e) => { if (e.dataTransfer.files.length) { e.preventDefault(); bringIn(zipButton, [...e.dataTransfer.files]); } });

  async function load() {
    try {
      const data = await api("/presets");
      if (left) return;
      presets = data.presets;
      body.replaceChildren(h("div", { class: "scroll" }, h("table", { class: "presets" }, h("thead", {}, h("tr", {}, h("th", {}, "Preset"), h("th", {}, "What it does"), h("th", {}, h("span", { class: "sr" }, "Actions")))),
        h("tbody", {}, presets.map((p) => h("tr", {}, h("td", {}, h("b", {}, p.name), p.protected && h("small", { class: "quiet", style: "display:block" }, "Built-in"),
          p.spec.custom_macros?.length > 0 && h("small", { class: "quiet", style: "display:block" }, `${p.spec.custom_macros.length} custom macro(s)`),
          p.spec.kind === "scripts" && h("small", { class: "quiet", style: "display:block" }, "Runs as written"),
          p.spec.kind !== "scripts" && !p.spec.custom_macros?.length && Object.keys(p.spec.custom_scripts || {}).length > 0 && h("small", { class: "quiet", style: "display:block" }, `${Object.keys(p.spec.custom_scripts).length} attached script file(s)`)),
          h("td", {}, p.description), h("td", {}, h("div", { class: "preset-actions" },
            !p.protected && iconButton("bin", `Remove ${p.name}`, (e) => remove(p, e.currentTarget), true),
            h("button", { type: "button", "aria-label": `Use ${p.name}`, onclick: () => { useDraft(p.spec, p.name); location.hash = "#/new"; } }, "Use")))))))));
    } catch (problem) { if (!left) body.replaceChildren(problemBox(problem)); }
  }

  async function remove(p, button) {
    if (!await confirm(`Remove ${p.name}?`, "This removes only the saved preset. Your existing runs and simulation files are not affected.", "Remove preset")) return;
    await working(button, trouble, async () => {
      await api("/presets/delete", { id: p.id });
      status.textContent = `${p.name} removed.`;
      await load();
    });
  }
  async function save(name, description, spec) {
    const send = (replace) => api("/presets", { name, description, spec, replace });
    try { return await send(false); }
    catch (p) {
      if (p.code !== "exists") throw p;
      if (await confirm(p.message, "Replace its settings? Existing runs are unchanged.", "Replace preset")) return send(true);
    }
  }
  function summary(c) {
    const s = c.spec, rows = s.rows || [], columns = s.columns || [], table = (headers, data) => h("div", { class: "scroll" }, h("table", {},
      h("thead", {}, h("tr", {}, headers.map(t => h("th", {}, t)))),
      h("tbody", {}, data.map(row => h("tr", {}, row.map(v => h("td", {}, String(v))))))));
    return h("div", { class: "stack" },
      h("p", {}, c.description),
      c.changed?.length > 0 && h("p", {}, h("b", {}, "Edited by your team: "), c.changed.join(", "), ". These versions are the ones that will run."),
      c.notes?.length > 0 && h("div", { class: "notice" }, h("h3", {}, "Check before you save"), h("ul", {}, c.notes.map(n => h("li", {}, n)))),
      c.found?.length > 0 && h("details", { open: true }, h("summary", {}, "Settings found in the scripts"), table(["File", "Setting", "Value"], c.found.map(f => [f.file, f.name, f.value]))),
      h("p", {}, `${s.nodes} node(s) · ${s.cores} cores/node · ${s.memory} MB/core · ${s.hours} h · ${s.queue === "inferno" ? "Paid (inferno)" : "Free (embers)"} · ${s.at_once} cases at once`),
      h("p", { class: "quiet small" }, `${s.module} · Account: ${s.account}${s.kind === "scripts" || c.unclear ? "" : " · Mesh first · CFL from the simulation"}`),
      s.queue === "inferno" && h("p", { class: "notice" }, "This package requests the paid queue. You can change it in the new run before submitting."),
      s.stages?.length > 0 && h("div", {}, h("h3", {}, `Stages: ${s.stage_parameter}`),
        table(["Value", "Iterations", "SST model"], s.stages.map(([value, iters, qcr]) => [value, iters, qcr ? "QCR" : "Linear"]))),
      rows.length > 0 && h("details", { open: rows.length <= 6 }, h("summary", {}, `Case table (${rows.length})`), table(["Case", ...columns], rows.map((r,i) => [i,...r]))));
  }
  async function review(result) {
    return ask("Import team preset", close => {
      let chosen = result.candidates.length === 1 ? result.candidates[0] : null;
      let selectedMacros = new Set(chosen?.spec?.custom_macros || []);
      const name = h("input", { maxlength: 60, required: true, value: chosen?.name || "" });
      const description = h("input", { maxlength: 200, value: chosen?.description || "" });
      const starts = h("div", {}), preview = h("div", {}), macros = h("div", {}), where = h("div", {}), button = h("button", { class: "primary", disabled: !chosen || chosen.unclear }, "Save preset");
      // Which file starts the rest. Usually found by itself; when it isn't clear, the person decides before saving.
      const startPicker = () => {
        if (!chosen?.options?.length || (chosen.options.length < 2 && !chosen.unclear)) return starts.replaceChildren();
        const pick = h("select", { onchange: async () => {
          const at = result.candidates.indexOf(chosen), asked = pick.value;
          const next = await working(button, where, () => api("/presets/reread", { files: chosen.spec.custom_scripts, folder: chosen.folder, entry: asked }));
          if (!next) return;
          if (description.value === chosen.description) description.value = next.description;
          next.answered = true; chosen = result.candidates[at] = next; selectedMacros = new Set(next.spec.custom_macros); paint();
          starts.querySelector("select")?.focus();
        } }, chosen.unclear && h("option", { value: "?", disabled: true, selected: true }, "Choose one"),
          chosen.options.map(f => h("option", { value: f, selected: !chosen.unclear && f === chosen.entry }, f)),
          h("option", { value: "", selected: !chosen.unclear && !chosen.entry }, "None: run a normal simulation with the ticked macros"));
        starts.replaceChildren(h("div", { class: chosen.unclear ? "notice" : "" },
          field(chosen.unclear ? "Which file starts everything?" : "Starts with", pick, chosen.unclear ? "Pick the one your teammate runs by hand. It starts the others." : "Change this if your team starts it from a different file.")));
      };
      const paint = () => {
        startPicker();
        preview.replaceChildren(chosen ? summary(chosen) : h("p", { class: "quiet" }, "Choose the folder containing the intended case table and scripts."));
        const options = chosen?.macro_candidates || [];
        if (options.length && !chosen.unclear) {
          macros.replaceChildren(h("h3", {}, chosen.entry ? "Also run first" : "Run before solving"),
            h("p", { class: "quiet small" }, chosen.entry ? `Nothing in the package starts these. Tick the ones to run before ${chosen.entry}, in this order.` : "Ticked macros run after meshing and before the solver. Read them first: a macro that fails stops its case."),
            h("div", { class: "choices" }, options.map(file => h("label", { class: "choice" },
              h("input", { type: "checkbox", checked: selectedMacros.has(file), onchange: e => {
                if (e.target.checked) selectedMacros.add(file); else selectedMacros.delete(file);
              } }), h("span", {}, h("b", {}, file)))),
            ...options.map(file => {
              const source = chosen.spec.custom_scripts[file] || "";
              const truncated = source.length > 60000;
              return h("details", {}, h("summary", {}, `View ${file}`),
                truncated && h("p", { class: "quiet small" }, "Preview limited to the first 60,000 characters."),
                h("pre", { class: "lines" }, truncated ? source.slice(0, 60000) : source));
            })));
        } else if (chosen && !chosen.unclear && !chosen.entry && chosen.spec?.kind !== "rbv" && Object.keys(chosen.spec?.custom_scripts || {}).length) {
          macros.replaceChildren(h("p", { class: "quiet small" }, "No runnable Java macro was detected. The imported files will be kept with the preset."));
        } else macros.replaceChildren();
        button.disabled = !chosen || chosen.unclear;
      };
      paint();
      const choices = result.candidates.map((c,i) => h("label", { class: "choice" },
        h("input", { type: "radio", name: "script-set", checked: c === chosen, onchange: () => {
          chosen = c; selectedMacros = new Set(c.spec?.custom_macros || []); name.value = c.name; description.value = c.description; paint();
        } }),
        h("span", {}, h("b", {}, c.job_name || c.name), h("small", {}, `${c.folder === "." ? "Your files" : c.folder} · ${Math.max(1, (c.spec.rows || []).length)} case(s) · ${c.spec.hours} h · ${c.spec.queue}`))));
      return h("form", { class: "stack", onsubmit: async e => {
        e.preventDefault();
        if (!chosen) return;
        const spec = { ...chosen.spec, custom_macros: [...selectedMacros] };
        const saved = await working(button, where, () => save(name.value, description.value, spec));
        if (saved) close(name.value.trim());
      } },
        h("p", {}, "Pace runs the package's own macros without changing them, and handles the queue, recovery and results around them. Nothing is submitted until you start a run."),
        result.rejected.length > 0 && h("details", { open: !result.candidates.length }, h("summary", {}, `Couldn't translate ${result.rejected.length} script set(s)`),
          result.rejected.map(r => h("div", { class: "notice" }, h("b", {}, r.folder), h("p", {}, r.title), r.help && h("p", {}, r.help), r.detail && h("p", {}, r.detail)))),
        result.candidates.length > 0 && h("div", { class: "choices" }, choices),
        result.candidates.length > 0 && starts, result.candidates.length > 0 && preview, result.candidates.length > 0 && macros,
        result.candidates.length > 0 && field("Preset name", name, null, "preset_name"),
        result.candidates.length > 0 && field("Description", description),
        where, h("div", { class: "row" }, result.candidates.length > 0 && button, h("button", { type: "button", onclick: () => close() }, "Cancel")));
    }, { wide: true });
  }
  async function importFrom(button, read) {
    if (loading) return;
    loading = true; zipButton.disabled = folderButton.disabled = add.disabled = macroButton.disabled = true;
    status.textContent = "Reading the script package…";
    try {
      await working(button, trouble, async () => {
        const result = await read();
        if (left) return;
        status.textContent = "";
        const saved = await review(result);
        if (saved && !left) { status.textContent = `${saved} saved.`; await load(); }
      });
    } finally {
      loading = false; zipButton.disabled = folderButton.disabled = add.disabled = macroButton.disabled = false;
      if (status.textContent === "Reading the script package…") status.textContent = "";
    }
  }
  const readFile = async (f, path) => f.size > 1024 * 1024 ? { path, skipped: "too large" } : { path, text: await f.text() };
  /** Anything the person hands over: one ZIP, or any mix of files. */
  function bringIn(button, files) {
    const archive = files.find(f => /\.zip$/i.test(f.name));
    importFrom(button, async () => {
      if (!archive) return api("/presets/import-folder", { files: await Promise.all(files.filter(f => !/\.sim$/i.test(f.name)).map(f => readFile(f, f.webkitRelativePath || f.name))) });
      if (files.length > 1) throw new Problem({ title: "Import one ZIP at a time", help: "Or choose the files themselves." });
      if (archive.size > 256 * 1024 * 1024) throw new Problem({ title: "This ZIP is larger than 256 MB", help: "Leave the .sim files out of it, or import the script folder instead." });
      const response = await fetch("/api/presets/import-package", { method: "POST", headers: { "X-Pace": "1" }, body: archive });
      const data = await response.json();
      if (!response.ok) throw new Problem(data);
      return data;
    });
  }
  for (const [input, button] of [[zip, zipButton], [folder, folderButton]]) input.onchange = () => {
    const files = [...input.files]; input.value = "";
    if (files.length) bringIn(button, files);
  };

  async function addPreset() {
    if (!presets.length) return;
    const saved = await ask("Add preset", close => {
      const base = h("select", {}, presets.map(p => h("option", { value: p.id }, p.name)));
      const name = h("input", { required: true, maxlength: 60 }), description = h("input", { maxlength: 200 });
      const where = h("div", {}), button = h("button", { class: "primary" }, "Create preset");
      return h("form", { class: "stack", onsubmit: async e => {
        e.preventDefault();
        const source = presets.find(p => p.id === base.value);
        if (!source) return;
        const saved = await working(button, where, () => save(name.value, description.value || source.description, source.spec));
        if (saved) close(name.value.trim());
      } }, field("Start with", base), field("Preset name", name), field("Description", description),
        h("p", { class: "quiet" }, "Use your new preset to adjust the run settings, then save those settings under the same name."),
        where, h("div", { class: "row" }, button, h("button", { type: "button", onclick: () => close() }, "Cancel")));
    });
    if (saved && !left) { status.textContent = `${saved} saved.`; await load(); }
  }

  async function createMacroPreset() {
    const bases = presets.filter(p => p.protected);
    if (!bases.length) return;
    const saved = await ask("Create custom macro", close => {
      const base = h("select", {}, bases.map(p => h("option", { value: p.id }, p.name)));
      const name = h("input", { required: true, maxlength: 60 });
      const description = h("input", { maxlength: 200, value: "Custom solver settings" });
      const filename = h("input", { required: true, maxlength: 80, value: "CustomSolverSettings.java", spellcheck: "false" });
      const source = h("textarea", { rows: 14, spellcheck: "false" });
      source.value = `package macro;\n\nimport star.common.*;\n\npublic class CustomSolverSettings extends StarMacro {\n  public void execute() {\n    Simulation sim = getActiveSimulation();\n\n    // Add your solver or model settings here.\n    sim.println("Custom solver settings applied.");\n  }\n}`;
      const where = h("div", {}), button = h("button", { class: "primary" }, "Create preset");
      return h("form", { class: "stack", onsubmit: async e => {
        e.preventDefault();
        const selected = bases.find(p => p.id === base.value);
        if (!selected) return;
        const file = filename.value.trim();
        if (!/^[A-Za-z][A-Za-z0-9_]*\.java$/.test(file)) {
          where.replaceChildren(h("p", { class: "problem", role: "alert" }, "Use a Java filename such as CustomSolverSettings.java.")); return;
        }
        const stem = file.slice(0, -5);
        if (!new RegExp(`\\bclass\\s+${stem}\\s+extends\\s+StarMacro\\b`).test(source.value)) {
          where.replaceChildren(h("p", { class: "problem", role: "alert" }, `The source must declare a class named ${stem} that extends StarMacro.`)); return;
        }
        const spec = { ...selected.spec,
          custom_scripts: { ...(selected.spec.custom_scripts || {}), [file]: source.value },
          custom_macros: [...(selected.spec.custom_macros || []), file] };
        const result = await working(button, where, () => save(name.value, description.value, spec));
        if (result) close(name.value.trim());
      } },
        h("p", {}, "Start from one of the two built-in presets. The macro runs after meshing and before solving."),
        field("Start with", base), field("Preset name", name), field("Description", description),
        field("Java filename (class name must match)", filename), field("Macro source", source), where,
        h("div", { class: "row" }, button, h("button", { type: "button", onclick: () => close() }, "Cancel")));
    });
    if (saved && !left) { status.textContent = `${saved} saved.`; await load(); }
  }

  load();
  return () => { left = true; };
}

export function settingsView(main, _, app) {
  const { state } = app, email = h("input", { type: "email", value: state.email }), host = h("input", { value: state.host, spellcheck: "false" }), trouble = h("div", {}), save = h("button", { class: "primary" }, "Save settings");
  const form = h("form", { class: "stack", onsubmit: async (e) => {
    e.preventDefault();
    const ok = await working(save, trouble, () => api("/settings", { email: email.value, host: host.value }).catch((p) => { if (!(p.code === "field" && markField(form, p))) throw p; }));
    if (ok) { state.email = email.value; state.host = host.value; trouble.replaceChildren(h("p", { role: "status" }, "Saved.")); }
  } }, field("Email when a run finishes", email, null, "email"), h("details", {}, h("summary", {}, "PACE server"), field("Server name", host, "Change this only if PACE tells you to. It's used the next time you sign in.", "host")), trouble, save);
  const leave = async (action, anyway) => {
    const words = action === "/quit" ? "Quit anyway" : "Sign out anyway";
    if (!await mayLeave(words)) return;
    stopUpload();
    try { await api(action, { anyway }); } catch (p) {
      if (p.code === "busy") { if (await confirm(p.message, p.help, words, "Keep saving")) leave(action, true); return; }
      trouble.replaceChildren(problemBox(p)); return;
    }
    if (action === "/quit") { document.body.replaceChildren(h("main", { class: "page" }, h("h1", {}, "The app has closed"), h("p", {}, "Your runs on PACE keep going. You can close this tab."))); return; }
    app.refresh();
  };
  const look = (value, title, help) => h("label", { class: "choice" }, h("input", { type: "radio", name: "theme", checked: themeChoice() === value, onchange: () => setTheme(value) }), h("span", {}, h("b", {}, title), h("small", {}, help)));
  const appearance = h("fieldset", { style: "max-width:640px" }, h("legend", {}, "Light or dark"), h("div", { class: "choices" },
    look("system", "Match this computer", "Follows the light or dark setting on your laptop."), look("light", "Light", "Always light."), look("dark", "Dark", "Always dark.")));
  main.append(h("div", { class: "page" }, h("h1", {}, "Settings"), h("p", {}, `Signed in to PACE as ${state.username}.`), form, appearance,
    h("div", {}, h("h2", { style: "margin-bottom:12px" }, "Finished for now?"), h("div", { class: "row" }, h("button", { type: "button", onclick: () => leave("/disconnect") }, "Sign out"), h("button", { type: "button", onclick: () => leave("/quit") }, "Quit the app")), h("p", { class: "quiet", style: "margin-top:12px" }, "Runs on PACE keep going either way."))));
}
