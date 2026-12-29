// Small helpers shared by every screen.

/** Build an element: h("p", {class: "quiet"}, "text", child). Text is always escaped. */
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key in el && typeof value !== "string" && key !== "list") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

export function s(tag, props = {}, ...children) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(props)) if (value !== undefined && value !== null) el.setAttribute(key, value);
  el.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined));
  return el;
}

const SHAPES = {
  ok: "M4 12.5l5.2 5.2L20 7",
  warn: "M12 3.5L22 20.5H2zM12 10v5M12 17.6v.4",
  stop: "M5 5l14 14M19 5L5 19",
  wait: "M12 3a9 9 0 1 0 9 9M12 7v5l3.5 2",
  copy: "M9 9h11v11H9zM15 9V4H4v11h5",
  pen: "M4 20l1-4.5L16.5 4l3.5 3.5L8.5 19zM14 6.5l3.5 3.5",
  bin: "M4 6.5h16M9 6.5V4h6v2.5M6 6.5L7 20h10l1-13.5M10 10.5v6M14 10.5v6",
  save: "M12 4v11M7 10.5l5 5l5-5M4 20h16",
  moon: "M20 14.6A8.2 8.2 0 1 1 9.4 4a6.6 6.6 0 0 0 10.6 10.6z",
  sun: "M12 7.6a4.4 4.4 0 1 0 0 8.8a4.4 4.4 0 1 0 0-8.8M12 1.8v2.6M12 19.6v2.6M1.8 12h2.6M19.6 12h2.6M4.8 4.8l1.8 1.8M17.4 17.4l1.8 1.8M4.8 19.2l1.8-1.8M17.4 6.6l1.8-1.8",
};
export const icon = (name) => s("svg", { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 2.4, "aria-hidden": "true" }, s("path", { d: SHAPES[name] }));

/** A problem reported by the app, already in plain words. */
export class Problem extends Error {
  constructor(data) { super(data.title); Object.assign(this, { help: "", code: "error", detail: "" }, data); }
}

export const signedOut = new EventTarget();

export async function api(path, body, options = {}) {
  let response;
  try {
    response = await fetch("/api" + path, body === undefined ? { signal: options.signal } : {
      method: "POST", headers: { "Content-Type": "application/json", "X-Pace": "1" }, body: JSON.stringify(body), signal: options.signal,
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Problem({ title: "This app has stopped running", help: "Your runs on PACE keep going. Start the app again from its Start Pace shortcut. It opens in a new tab, so you can close this one.", code: "not_running" });
  }
  const data = await response.json().catch(() => ({ title: "The app sent an unexpected answer", help: "Refresh the page." }));
  if (!response.ok) {
    const problem = new Problem(data);
    if (problem.code === "signed_out") signedOut.dispatchEvent(new CustomEvent("out", { detail: problem }));
    throw problem;
  }
  return data;
}

/** Show the last answer at once, then the current one when PACE replies. For lists that are slow to fetch. */
const answers = new Map();
export const forgetAnswers = () => answers.clear();
export async function quickly(path, show) {
  const before = answers.get(path);
  await null;                                                    // let the page finish building first
  if (before) show(JSON.parse(before));
  let data;
  try { data = await api(path); } catch (problem) { answers.delete(path); throw problem; }
  const now = JSON.stringify(data);
  answers.delete(path); answers.set(path, now);
  if (answers.size > 60) answers.delete(answers.keys().next().value);
  if (now !== before) show(data);
}

export const announce = (text) => { document.getElementById("announce").textContent = text; };

/** "system" follows the computer's light or dark setting; "light" and "dark" stay put. Kept in the app's settings. */
export const themeChoice = () => document.documentElement.dataset.theme || "system";
export const isDark = () => themeChoice() === "system" ? matchMedia("(prefers-color-scheme: dark)").matches : themeChoice() === "dark";
export function setTheme(choice) {
  if (choice === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = choice;
  document.dispatchEvent(new Event("pace-theme"));
  api("/settings", { theme: choice }).catch(() => {});
}

/** A button that copies text, then says so for a moment. what names it for screen readers. */
/** A small button that shows only an icon. The words appear on hover and are read by screen readers. */
export const iconButton = (name, what, onclick, danger = false) => h("button", { class: "tool" + (danger ? " danger" : ""), type: "button", title: what, "aria-label": what, onclick }, icon(name));

export function copyButton(text, what) {
  const button = iconButton("copy", `Copy ${what}`, async () => {
    try { await navigator.clipboard.writeText(text); } catch {
      const area = h("textarea", { style: "position:fixed;opacity:0" }, text);
      document.body.append(area); area.select(); document.execCommand("copy"); area.remove();
    }
    button.replaceChildren(icon("ok")); button.title = "Copied"; announce(`Copied ${what}`);
    clearTimeout(button.reset); button.reset = setTimeout(() => { button.replaceChildren(icon("copy")); button.title = `Copy ${what}`; }, 1600);
  });
  return button;
}

export function size(bytes) {
  for (const [unit, scale] of [["GB", 1e9], ["MB", 1e6], ["KB", 1e3]]) if (bytes >= scale) return (bytes / scale).toFixed(bytes / scale < 100 ? 1 : 0) + " " + unit;
  return bytes + " bytes";
}

export function duration(minutes) {
  if (minutes === null || minutes === undefined) return "";
  if (minutes < 1) return "less than a minute";
  if (minutes < 60) return `${Math.round(minutes)} min`;
  const hours = Math.floor(minutes / 60), rest = Math.round((minutes % 60) / 5) * 5;
  if (hours >= 48) return `${Math.round(hours / 24)} days`;
  return rest && hours < 10 ? (rest === 60 ? `${hours + 1} h` : `${hours} h ${rest} min`) : `${hours} h`;
}

export const when = (seconds) => new Date(seconds * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
export const count = (n, one, many = one + "s") => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** Show a problem inside the page. */
export function problemBox(problem, ...actions) {
  return h("div", { class: "notice bad", role: "alert" }, h("h2", {}, problem.message || problem.title), problem.help && h("p", {}, problem.help),
    problem.detail && problem.code !== "field" && h("pre", {}, problem.detail), actions.length > 0 && h("div", { class: "row" }, actions));
}

/** Open a dialog. build(close) returns its contents. Resolves with whatever close() was given. */
export function ask(title, build, options = {}) {
  return new Promise((resolve) => {
    const before = document.activeElement;
    const box = h("dialog", { class: options.wide ? "wide" : "", "aria-label": title });
    const close = (value) => { box.close(); box.remove(); before?.focus?.(); resolve(value); };
    box.addEventListener("cancel", (e) => { e.preventDefault(); close(undefined); });
    box.append(h("h2", {}, title), ...[build(close)].flat());
    document.body.append(box);
    box.showModal();
  });
}

/** Ask before something that can't be undone. The buttons name the action. */
export const confirm = (title, text, yes, no = "Cancel") => ask(title, (close) => [h("p", {}, text),
  h("div", { class: "row" }, h("button", { class: "primary", type: "button", onclick: () => close(true) }, yes), h("button", { type: "button", onclick: () => close(false) }, no))]);

/** Run a button's action once, showing that it is working. Problems land in `where`. */
export async function working(button, where, action) {
  where?.replaceChildren();
  button.disabled = true;
  button.classList.add("busy");
  try {
    return await action();
  } catch (problem) {
    if (problem.code !== "signed_out") (where || document.body).append(problemBox(problem));
    return undefined;
  } finally {
    button.disabled = false;
    button.classList.remove("busy");
  }
}

let fieldId = 0;
/** A labelled input with help text and room for its own error. */
export function field(label, input, help, name) {
  const id = "f" + ++fieldId;
  input.id = id;
  if (name) input.dataset.field = name;
  const note = help && h("small", { id: id + "h" }, help);
  if (note) input.setAttribute("aria-describedby", id + "h");
  return h("div", { class: "field" }, h("label", { for: id }, label), input, note);
}

/** Put a field's error next to the field. Returns false if the field isn't on this screen. */
export function markField(root, problem) {
  clearFields(root);
  const input = root.querySelector(`[data-field="${CSS.escape(problem.detail || "")}"]`);
  if (!input) return false;
  for (let d = input.closest("details"); d; d = d.parentElement.closest("details")) d.open = true;
  input.setAttribute("aria-invalid", "true");
  const note = h("div", { class: "problem", role: "alert" }, problem.message + (problem.help ? ". " + problem.help : ""));
  (input.closest(".field") || input).append?.(note);
  (input.matches("input,select,textarea,button") ? input : input.querySelector("input,select,textarea,button"))?.focus();
  return true;
}
export function clearFields(root) {
  root.querySelectorAll(".problem").forEach((e) => e.remove());
  root.querySelectorAll("[aria-invalid]").forEach((e) => e.removeAttribute("aria-invalid"));
}

/** Call again and again while the page is visible. Returns a function that stops it. */
export function repeat(seconds, action, immediate = false) {
  let stopped = false, running = false, timer;
  const tick = async () => {
    if (stopped || running) return;
    clearTimeout(timer);
    timer = undefined;
    running = true;
    try {
      if (!document.hidden) await action();
    } catch { /* the next poll can recover */ }
    finally {
      running = false;
      if (!stopped) timer = setTimeout(tick, seconds * 1000);
    }
  };
  // A visibility change while a request is running must not start a second
  // polling chain. The original request schedules the next poll on completion.
  const wake = () => { if (!document.hidden && !stopped && !running) { clearTimeout(timer); tick(); } };
  document.addEventListener("visibilitychange", wake);
  if (immediate) tick(); else timer = setTimeout(tick, seconds * 1000);
  return () => { stopped = true; clearTimeout(timer); document.removeEventListener("visibilitychange", wake); };
}
