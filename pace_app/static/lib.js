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

export const announce = (text) => { document.getElementById("announce").textContent = text; };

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
export function repeat(seconds, action) {
  let stopped = false, timer;
  const tick = async () => {
    if (stopped) return;
    if (!document.hidden) await action().catch(() => {});
    if (!stopped) timer = setTimeout(tick, seconds * 1000);
  };
  const wake = () => { if (!document.hidden && !stopped) { clearTimeout(timer); tick(); } };
  document.addEventListener("visibilitychange", wake);
  timer = setTimeout(tick, seconds * 1000);
  return () => { stopped = true; clearTimeout(timer); document.removeEventListener("visibilitychange", wake); };
}
