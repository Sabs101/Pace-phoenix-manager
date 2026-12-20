// Signing in: is the VPN on, and who are you. PACE asks for the GT password alone; the VPN already did Duo.
import { api, clearFields, field, h, icon, markField, problemBox, repeat } from "./lib.js";
import { pathLine } from "./drawing.js";

export function connectView(main, app) {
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
  look();
  (username.value ? password : username).focus();
  return repeat(6, look);
}
