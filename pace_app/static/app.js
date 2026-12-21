// Chooses which screen to show. Addresses look like #/runs/<run>/<case>.
import { api, h, icon, isDark, problemBox, setTheme, signedOut } from "./lib.js";
import { connectView } from "./connect.js";
import { runsView } from "./runs.js";
import { newRunView } from "./new.js";
import { filesView, presetsView, settingsView } from "./pages.js";
import { setOnline } from "./saves.js";

const main = document.getElementById("main"), top = document.getElementById("top");
const VIEWS = { runs: runsView, new: newRunView, files: filesView, presets: presetsView, settings: settingsView };
export const app = { state: null, message: null, refresh: start };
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
