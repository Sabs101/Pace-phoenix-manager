// The smaller pages: files on PACE, team presets and settings.
import { announce, api, confirm, copyButton, field, h, markField, problemBox, setTheme, size, themeChoice, when, working } from "./lib.js";
import { useDraft } from "./new.js";
import { guarded, mayLeave, stopUpload } from "./uploads.js";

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

  async function load() {
    let data;
    try { data = await api(`/files?path=${encodeURIComponent(path)}`); } catch (problem) { body.replaceChildren(problemBox(problem, h("a", { class: "button", href: "#/files" }, "Back to the scratch folder"))); return; }
    copyPath.replaceChildren(copyButton(data.full_path, "this folder's full path on PACE", "Copy this folder's path"));
    const cases = data.items.some((i) => i.folder && /^case_\d+$/.test(i.name)) && path && !path.startsWith("pace_runs");
    body.replaceChildren(...[cases && h("div", { class: "notice calm" }, h("h3", {}, "This looks like a results folder"), h("p", {}, "Add it to your runs to see its plots, logs and results."), h("div", { class: "row" }, h("button", { type: "button", onclick: (e) => working(e.currentTarget, trouble, async () => { location.hash = "#/runs/" + (await api("/adopt", { folder: path })).run; }) }, "Add to my runs"))),
      data.items.length ? h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Name"), h("th", { class: "num" }, "Size"), h("th", {}, "Changed"), h("th", {}, h("span", { class: "sr" }, "Actions")))),
        h("tbody", {}, data.items.map((i) => { const full = (path ? path + "/" : "") + i.name; return h("tr", {}, h("td", { style: "overflow-wrap:anywhere" }, i.folder ? h("a", { href: to(full) }, i.name + "/") : i.name + (i.link ? " (link)" : "")), h("td", { class: "num" }, i.folder ? "" : size(i.size)), h("td", {}, when(i.changed)),
          h("td", {}, h("div", { class: "row", style: "justify-content:flex-end;flex-wrap:nowrap" }, copyButton(i.name, `the name ${i.name}`, "Copy name"), !i.folder && !i.link && /\.sim$/i.test(i.name) && h("button", { class: "link", type: "button", onclick: () => { useDraft({ sim: full }); location.hash = "#/new"; } }, "Use in a new run"),
            !i.folder && !i.link && h("a", { href: `/api/download?path=${encodeURIComponent(full)}`, download: i.name, style: "font-size:15px" }, "Download"), !i.protected && h("button", { class: "link danger", type: "button", "aria-label": `Delete ${i.name}`, onclick: (e) => remove(full, i, e.currentTarget) }, i.folder ? "Delete folder" : i.link ? "Delete link" : "Delete")))); })))) : h("p", { class: "quiet" }, "This folder is empty.")].filter(Boolean));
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
  main.append(h("div", { class: "page" }, h("h1", {}, "Team presets"), h("p", {}, "Ready-made settings for common runs. Pick one, add your file, and change whatever you need."), body,
    h("p", { class: "quiet" }, "To add one, set up a new run and open More settings on the last step, and choose Save these settings as a team preset. Everyone gets it once the presets folder is on GitHub.")));
  const load = () => api("/presets").then(({ presets }) => body.replaceChildren(presets.length ? h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Preset"), h("th", {}, "What it does"), h("th", {}, h("span", { class: "sr" }, "Use")))),
    h("tbody", {}, presets.map((p) => h("tr", {}, h("td", {}, h("b", {}, p.name)), h("td", {}, p.description), h("td", { class: "num" }, h("button", { type: "button", "aria-label": `Use ${p.name}`, onclick: () => { useDraft(p.spec, p.name); location.hash = "#/new"; } }, "Use")))))))
    : h("p", {}, "No presets yet."))).catch((problem) => body.replaceChildren(problemBox(problem)));
  load();
}

export function settingsView(main, _, app) {
  const { state } = app, email = h("input", { type: "email", value: state.email }), host = h("input", { value: state.host, spellcheck: "false" }), trouble = h("div", {}), save = h("button", { class: "primary" }, "Save settings");
  const form = h("form", { class: "stack", onsubmit: async (e) => {
    e.preventDefault();
    const ok = await working(save, trouble, () => api("/settings", { email: email.value, host: host.value }).catch((p) => { if (!(p.code === "field" && markField(form, p))) throw p; }));
    if (ok) { state.email = email.value; state.host = host.value; trouble.replaceChildren(h("p", { role: "status" }, "Saved.")); }
  } }, field("Email for run updates", email, null, "email"), h("details", {}, h("summary", {}, "PACE server"), field("Server name", host, "Change this only if PACE tells you to. It's used the next time you sign in.", "host")), trouble, save);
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
