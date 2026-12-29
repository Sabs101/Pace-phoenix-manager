import { api, clearFields, field, h, icon, isDark, markField, forgetAnswers, problemBox, repeat, setTheme, signedOut } from "./lib.js";
import { newRunView } from "./new.js";
import { filesView, presetsView, settingsView } from "./pages.js";
import { pathLine } from "./plots.js";
import { runsView } from "./runs.js";
import { setOnline } from "./saves.js";

// Signing in: is the VPN on, and who are you. PACE asks for the GT password alone; the VPN already did Duo.

function connectView(main, app) {
  const { state } = app;
  const vpn = h("div", { class: "vpn", role: "status" });
  const username = h("input", { autocomplete: "username", value: state.username, placeholder: "gburdell3", autocapitalize: "none", spellcheck: "false" });
  const password = h("input", { type: "password", autocomplete: "current-password" });
  const PASSWORD_HELP = "Used once to sign in to PACE. It isn't saved.";
  const OLD_APP_SUFFIX = /,\s*(\d{1,2}|\d{6,}|push|phone|sms)\s*$/i;   // the old app told people to type "password,1"
  const trouble = h("div", {});
  const button = h("button", { class: "primary" }, "Sign in");
  const waiting = h("p", { class: "quiet", role: "status" });
  let reachable = false, said = "", attempt = null;
  const cancel = h("button", { type: "button", hidden: true, onclick: () => attempt?.abort() }, "Cancel");

  async function look() {
    if (reachable) return;
    try {
      await api("/reachable", {});
      reachable = true;
      vpn.replaceChildren(icon("ok"), h("div", {}, h("b", {}, "PACE is reachable"), h("p", { class: "quiet small" }, "Your VPN or campus network is working.")));
    } catch (problem) {
      if (said === problem.message) return;                    // already on screen: leave it, and the keyboard focus, alone
      said = problem.message;
      vpn.replaceChildren(icon("warn"), h("div", {}, h("b", {}, problem.message), h("p", { class: "small" }, problem.help), problem.code === "unreachable" && h("p", { class: "small" }, "Don't have the VPN yet? ", h("a", { href: "https://vpn.gatech.edu", target: "_blank", rel: "noreferrer" }, "Get it from vpn.gatech.edu"), "."), h("button", { class: "link", type: "button", onclick: look }, "Check again")));
    }
  }

  async function submit(event, extra = {}) {
    event?.preventDefault();
    clearFields(form);
    trouble.replaceChildren();
    button.disabled = true;
    button.classList.add("busy");
    waiting.textContent = "Signing in.";
    attempt = new AbortController();
    cancel.hidden = false;
    try {
      await api("/connect", { username: username.value, password: password.value, ...extra }, { signal: attempt.signal });
      password.value = "";
      forgetAnswers();
      app.message = null;
      await app.refresh();
    } catch (problem) {
      if (problem.name === "AbortError") return;
      const trust = problem.code === "host_changed" && h("button", { type: "button", onclick: () => submit(null, { trust_new_identity: true }) }, "Trust the new identity");
      if (!(problem.code === "field" && markField(form, problem))) trouble.replaceChildren(problemBox(problem, ...[trust].filter(Boolean)));
      if (problem.code === "auth") password.select();
      if (problem.code === "unreachable") { reachable = false; said = ""; look(); }
    } finally {
      button.disabled = false;
      button.classList.remove("busy");
      waiting.textContent = "";
      cancel.hidden = true;
    }
  }

  const passwordField = field("GT password", password, PASSWORD_HELP, "password");
  const passwordNote = passwordField.querySelector("small");
  passwordNote.setAttribute("aria-live", "polite");
  password.addEventListener("input", () => {
    const old = OLD_APP_SUFFIX.test(password.value);
    passwordNote.textContent = old ? "Type only your password, with no “,1” or Duo code on the end. PACE doesn't ask for Duo." : PASSWORD_HELP;
    passwordNote.classList.toggle("caution", old);
  });

  const form = h("form", { class: "stack", onsubmit: submit },
    vpn,
    app.message && h("div", { class: "notice calm" }, h("h3", {}, app.message.message), h("p", {}, app.message.help)),
    field("GT username", username, null, "username"),
    passwordField,
    trouble, button, waiting, cancel);

  vpn.append(icon("wait"), h("b", {}, "Looking for PACE"));
  main.replaceChildren(h("div", { class: "door" },
    h("div", { class: "intro" }, h("h1", {}, "Run your simulation on PACE"),
      h("p", {}, "Bring a STAR-CCM+ file. This app sends it to Georgia Tech's supercomputer, shows you how it's going, and brings the solved file back."),
      pathLine([{ label: "Connect", share: 1 }, { label: "New run", share: 1 }, { label: "Watch it solve", share: 1 }, { label: "Save the result", share: 1 }], 0.5)),
    form));
  (username.value ? password : username).focus();
  return repeat(6, look, true);
}

// ----------------------------------------------------------------------
// Chooses which screen to show. Addresses look like #/runs/<run>/<case>.

const main = document.getElementById("main"), top = document.getElementById("top");
const VIEWS = { runs: runsView, new: newRunView, files: filesView, presets: presetsView, settings: settingsView };
const app = { state: null, message: null, refresh: start };
let leave = null, shown = "";

async function start() {
  try {
    app.state = await api("/state");
  } catch (problem) {
    main.replaceChildren(h("div", { class: "page" }, problemBox(problem)));
    return;
  }
  document.getElementById("practice").hidden = !app.state.practice;
  setOnline(app.state.connected);
  show();
}

function show() {
  if (!app.state) return;
  const parts = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent).filter(Boolean);
  const name = VIEWS[parts[0]] ? parts[0] : "runs";
  leave?.();
  leave = null;
  top.hidden = !app.state.connected;
  if (!app.state.connected) {
    shown = "connect";
    document.title = "Connect to PACE";
    leave = connectView(main, app) || null;
    return;
  }
  for (const link of top.querySelectorAll("nav a")) link.toggleAttribute("aria-current", link.hash === "#/" + name);
  top.querySelectorAll("[aria-current]").forEach((a) => a.setAttribute("aria-current", "page"));
  document.title = { runs: "Runs", new: "New run", files: "PACE files", presets: "Team presets", settings: "Settings" }[name] + " | Pace";
  main.replaceChildren();
  leave = VIEWS[name](main, parts.slice(1), app) || null;
  if (shown && shown !== name) { window.scrollTo(0, 0); main.focus({ preventScroll: true }); }
  shown = name;
}

signedOut.addEventListener("out", (event) => {
  if (!app.state?.connected) return;
  app.state.connected = false;
  setOnline(false);
  app.message = event.detail;
  show();
});
window.addEventListener("hashchange", show);
const themeButton = document.getElementById("theme");
const paintTheme = () => {
  themeButton.replaceChildren(icon(isDark() ? "sun" : "moon"));
  themeButton.setAttribute("aria-pressed", String(isDark()));
  themeButton.title = isDark() ? "Switch to light" : "Switch to dark";
};
themeButton.addEventListener("click", () => setTheme(isDark() ? "light" : "dark"));
document.addEventListener("pace-theme", paintTheme);
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", paintTheme);
paintTheme();
document.querySelector(".skip").addEventListener("click", (event) => { event.preventDefault(); main.focus(); });
// A tab left open in the background keeps the app running, so it is still there when the person comes back.
setInterval(() => fetch("/api/transfers").catch(() => {}), 600000);
start();
