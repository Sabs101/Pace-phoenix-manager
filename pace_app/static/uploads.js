// One upload at a time, kept going while the person moves around the app.
import { announce, confirm, size } from "./lib.js";

/** {owner, name, size, done, state: "sending" | "checking" | "done" | "exists" | "failed", result, problem, left} or null.
 *  owner is the draft run that started it. Only that draft may take the file. */
export let upload = null;
/** The draft open on the New run page, which shows its own upload. */
export let claimed = null;
export function claim(owner) { claimed = owner; tell(); }
const watchers = new Set();
const tell = () => watchers.forEach((w) => w(upload));
/** Hear about every change. Returns a function that stops it. */
export function onUpload(watcher) { watchers.add(watcher); return () => watchers.delete(watcher); }

export function startUpload(file, owner, replace = false) {
  stopUpload();
  const request = new XMLHttpRequest(), began = performance.now();
  const mine = { owner, file, name: file.name, size: file.size, done: 0, state: "sending", left: null, request };
  upload = mine;
  const finish = (state, extra) => { if (upload !== mine) return; Object.assign(mine, { state }, extra); if (state !== "done") announce(`Uploading ${file.name} stopped. ${mine.problem.title}`); tell(); };
  request.upload.onprogress = (e) => {
    if (upload !== mine) return;
    mine.done = Math.min(e.loaded, file.size);
    const seconds = (performance.now() - began) / 1000;
    mine.left = mine.done > 5e6 && seconds > 3 ? (file.size - mine.done) / (mine.done / seconds) : null;
    mine.state = mine.done >= file.size ? "checking" : "sending";
    tell();
  };
  request.onload = () => {
    let data;
    try { data = JSON.parse(request.responseText); } catch { data = { title: "The upload didn't finish", help: "Try again." }; }
    if (request.status === 200) { finish("done", { result: data, done: file.size }); announce(`${file.name} is on PACE`); }
    else finish(data.code === "exists" ? "exists" : "failed", { problem: data });
  };
  request.onerror = () => finish("failed", { problem: { title: "The upload stopped", help: "Check the VPN and your Wi-Fi, then try again.", code: "dropped" } });
  request.open("POST", `/api/upload?name=${encodeURIComponent(file.name)}${replace ? "&replace=1" : ""}`);
  request.setRequestHeader("X-Pace", "1");
  request.setRequestHeader("Content-Type", "application/octet-stream");
  request.send(file);
  tell();
}

export function stopUpload() {
  const old = upload;
  upload = null;
  if (old && ["sending", "checking"].includes(old.state)) old.request.abort();
  if (old) tell();
}

/** Ask before throwing away an upload that is still going. True means go ahead. */
export async function mayStopUpload(yes = "Stop the upload", no = "Keep uploading") {
  return !uploading() || !!await confirm(`Stop uploading ${upload.name}?`, "You'd have to start the upload again from the beginning.", yes, no);
}

let others = 0;
/** Uploads from the PACE files page. They have no bar of their own, but leaving still asks first. */
export async function guarded(work) { others++; try { return await work(); } finally { others--; } }
/** Ask before signing out or quitting while anything is uploading. */
export async function mayLeave(yes) {
  if (others && !await confirm("Files are still uploading", "This stops them. You'd have to upload them again.", yes, "Keep uploading")) return false;
  return mayStopUpload(yes);
}

export const uploading = () => !!upload && ["sending", "checking"].includes(upload.state);

export function uploadText(u) {
  if (u.state === "checking") return "Checking the file on PACE";
  const left = u.left > 5 ? `, about ${u.left < 90 ? Math.round(u.left) + " seconds" : Math.round(u.left / 60) + " minutes"} left` : "";
  return `${size(u.done)} of ${size(u.size)}${left}`;
}

// Closing the tab is the one thing that does stop it, so ask first.
addEventListener("beforeunload", (event) => { if (uploading() || others) event.preventDefault(); });
