import { announce, api, ask, confirm, count, duration, field, h, markField, problemBox, size, working } from "./lib.js";
import { draftId, useDraft } from "./new.js";

// One upload at a time, kept going while the person moves around the app.

/** {owner, name, size, done, state: "sending" | "checking" | "done" | "exists" | "failed", result, problem, left} or null.
 *  owner is the draft run that started it. Only that draft may take the file. */
export let upload = null;
/** The draft open on the New run page, which shows its own upload. */
let claimed = null;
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

// ----------------------------------------------------------------------
// Bringing results home: the save window, and the bar that shows copies in progress.

const bar = document.getElementById("saves"), list = h("div", {}), sending = h("div", {});
bar.append(sending, list);
const showBar = () => { bar.hidden = !list.children.length && !sending.children.length; };
/** An upload that carries on while something else is open. The draft that started it shows it on its own page. */
function showUpload() {
  const waiting = upload && draftId() === upload.owner;           // its draft is still there to go back to
  const back = () => waiting ? h("a", { href: "#/new" }, "Back to the new run") : upload.state === "done" && h("button", { class: "link", type: "button", onclick: () => { useDraft({ sim: upload.result.path }); stopUpload(); location.hash = "#/new"; dispatchEvent(new HashChangeEvent("hashchange")); } }, "Use in a new run");
  const dismiss = () => h("button", { class: "link", type: "button", onclick: stopUpload }, "Dismiss"), words = (title, text) => h("div", {}, h("b", {}, title), h("p", { class: "quiet small" }, text));
  if (!upload || claimed === upload.owner) sending.replaceChildren();
  else if (!uploading()) sending.replaceChildren(h("article", {}, upload.state === "done" ? words(`${upload.name} is on PACE`, waiting ? "Ready for the next step." : "Choose it whenever you need it.") : words(`${upload.name} needs your attention`, upload.problem.title), h("span", {}), h("div", { class: "row" }, back(), dismiss())));
  else {
    if (!sending.querySelector(".meter") || sending.dataset.waiting !== String(waiting)) sending.replaceChildren(h("article", {}, words(`Uploading ${upload.name}`, ""), h("div", { class: "meter out", role: "progressbar", "aria-label": "Upload", "aria-valuemin": 0, "aria-valuemax": 100 }, h("i", {})), h("div", { class: "row" }, back(), h("button", { class: "link danger", type: "button", onclick: async () => { if (await mayStopUpload()) stopUpload(); } }, "Stop"))));
    sending.dataset.waiting = waiting;
    const share = upload.done / upload.size * 100;
    sending.querySelector("i").style.width = share + "%";
    sending.querySelector(".meter").setAttribute("aria-valuenow", Math.round(share));
    sending.querySelector("p").textContent = uploadText(upload);
  }
  showBar();
}
onUpload(showUpload);
const PARTS = [["solved", "Solved simulation", "Opens in STAR-CCM+"], ["plots", "Plot pictures", "Original PNGs organized by case and sweep condition"], ["numbers", "Result numbers", "Forces and settings as text"], ["logs", "Logs", "Useful if you need help"]];
let timer = null;
const states = new Map();

export async function saveDialog(run, cases) {
  const started = await ask("Save to my laptop", (close) => {
    const body = h("div", { class: "stack" }, h("p", { class: "quiet" }, "Checking what's ready."));
    api(`/runs/${run.id}/save?cases=${cases.join(",")}`).then((info) => {
      if (!Object.values(info.parts).some((p) => p.files)) {
        body.replaceChildren(h("p", {}, "There's nothing to save yet. The solved file appears when the case finishes."), h("div", { class: "row" }, h("button", { type: "button", onclick: () => close() }, "Close")));
        return;
      }
      const boxes = {}, total = h("b", {}), folder = h("input", { value: info.folder, placeholder: "Choose a folder" }), trouble = h("div", {}), go = h("button", { class: "home" }, "Save");
      const sum = () => { const n = PARTS.reduce((t, [k]) => t + (boxes[k]?.checked ? info.parts[k].size : 0), 0); total.textContent = size(n); go.disabled = !PARTS.some(([k]) => boxes[k]?.checked); };
      const choose = h("button", { type: "button", onclick: () => working(choose, trouble, async () => { const r = await api("/choose-folder", {}); if (r.folder) folder.value = r.folder; }) }, "Choose folder");
      const form = h("form", { class: "stack", onsubmit: async (event) => {
        event.preventDefault();
        const result = await working(go, trouble, () => api(`/runs/${run.id}/save`, { cases, include: PARTS.map(([k]) => k).filter((k) => boxes[k]?.checked), folder: folder.value })
          .catch((p) => { if (!(p.code === "field" && markField(form, p))) throw p; }));
        if (result) close(result);
      } },
      h("div", { class: "choices" }, PARTS.map(([k, name, help]) => {
        const part = info.parts[k];
        const defaultPart = ["plots","solved","numbers","logs"].find(p=>info.parts[p].files>0);
        boxes[k] = h("input", { type: "checkbox", checked: k === defaultPart, disabled: !part.files, onchange: sum });
        return h("label", { class: "choice" }, boxes[k], h("span", {}, h("b", {}, name), h("small", {}, part.files ? `${help}. ${count(part.files, "file")}, ${size(part.size)}` : "Not ready yet")));
      })),
      h("div", { class: "field", style: "max-width:none" }, h("label", { for: "save-folder" }, "Folder on this laptop"), h("div", { class: "row", style: "flex-wrap:nowrap" }, folder, choose), h("small", {}, `The files go in a folder named for \u201c${run.name}\u201d inside it. If that name is already in use, Pace adds a suffix to protect the existing files. Pictures are grouped under case folders, with no recovery JSON files. Select the simulation, result numbers or logs only if you also want them.`)),
      trouble, h("div", { class: "row" }, go, h("button", { type: "button", onclick: () => close() }, "Cancel"), h("span", {}, "Total ", total)));
      folder.id = "save-folder";
      folder.dataset.field = "folder";
      sum();
      body.replaceChildren(form);
    }).catch((problem) => body.replaceChildren(problemBox(problem), h("button", { type: "button", onclick: () => close() }, "Close")));
    return body;
  });
  if (started) watchSaves();
}

let online = true, inFlight = false, refresh = false;
const active = t => ["copying","stopping"].includes(t.state);
const problems = new Map();
/** Reconnect only resumes saves interrupted by a dropped connection, not user stops. */
export async function setOnline(now) {
  const back = now && !online;
  online = now;
  delete list.dataset.key;
  if (back) {
    const { transfers } = await api("/transfers").catch(() => ({transfers:[]}));
    for (const t of transfers) if (t.state === "failed" && t.dropped) {
      try { await api(`/transfers/${t.id}`,{action:"resume"}); }
      catch(p){ problems.set(t.id,p.title||p.message); }
    }
  }
  watchSaves();
}

async function watchSaves() {
  clearTimeout(timer);
  if(inFlight){refresh=true;return;}
  inFlight=true;
  try {
    const transfers=(await api("/transfers")).transfers;
    for(const t of transfers){
      if(["copying","stopping"].includes(states.get(t.id))&&!active(t)) announce(t.state==="finished"?`${t.title} is saved on your laptop`:`Saving ${t.title} stopped`);
      states.set(t.id,t.state);
    }
    document.dispatchEvent(new CustomEvent("pace-saves",{detail:transfers}));
    const key=transfers.map(t=>[t.id,t.state,online].join()).join("|");
    if(list.dataset.key!==key){
      list.dataset.key=key;
      const expanded=list.querySelector(".completed-saves")?.open || false;
      const rows=transfers.map(t=>{
        const act=(action,label)=>h("button",{class:"link",type:"button",onclick:async e=>{
          const button=e.currentTarget;button.disabled=true;problems.delete(t.id);
          if(action==="cancel")button.textContent="Stopping…";
          try {await api(`/transfers/${t.id}`,{action});}
          catch(p){problems.set(t.id,p.title||p.message);button.textContent=label;button.disabled=false;}
          finally {watchSaves();}
        }},label);
        return h("article",{id:"save-"+t.id},
          h("div",{},h("b",{},({copying:"Saving ",stopping:"Stopping ",finished:"Saved ",failed:"Couldn't finish saving ",cancelled:"Paused "})[t.state]+t.title),h("p",{class:"quiet small"}),h("span",{class:"small transfer-error",role:"alert"})),
          t.state==="finished"?h("span",{}):h("div",{class:"meter",role:"progressbar","aria-label":`Saving ${t.title}`,"aria-valuemin":0,"aria-valuemax":100},h("i",{})),
          h("div",{class:"row"},t.state==="copying"&&act("cancel","Stop"),t.state==="stopping"&&h("button",{type:"button",class:"link",disabled:true},"Stopping…"),
            t.state==="finished"&&act("open","Open folder"),
            ["failed","cancelled"].includes(t.state)&&(online?act("resume","Resume"):h("button",{class:"link",type:"button",onclick:()=>document.querySelector("input[type=password]")?.focus()},"Sign in to resume")),
            !active(t)&&act("clear","Dismiss")));
      });
      const completed=rows.filter((row,i)=>transfers[i].state==="finished");
      const current=rows.filter((row,i)=>transfers[i].state!=="finished");
      list.replaceChildren(...current, completed.length ? h("details",{class:"completed-saves",open:expanded},
        h("summary",{},`Completed downloads (${completed.length})`), ...completed) : "");
    }
    showBar();
    for(const t of transfers){
      const row=document.getElementById("save-"+t.id),share=t.total?Math.min(1,t.done/t.total):1;
      const left=t.seconds_left==null?"":t.seconds_left<60?", less than a minute left":`, about ${duration(t.seconds_left/60)} left`;
      const speed=t.state==="copying"&&t.speed>0?` · ${size(t.speed)}/s`:"";
      const suffix=t.state==="cancelled"?" · partial files kept":t.state==="stopping"?" · closing transfer channel":t.state==="copying"&&t.speed===0?" · preparing or waiting for data":"";
      row.querySelector("p").textContent=t.state==="finished"?`${count(t.files,"file")}, ${size(t.total)}, in ${t.folder.split(/[\\/]/).slice(-2).join(" / ")}`:
        (t.error?t.error+" ":"")+`${size(t.done)} of ${size(t.total)} · ${Math.floor(share*100)}%${speed}${left}${suffix}`+(t.file?` · ${t.file}`:"");
      row.querySelector(".transfer-error").textContent=problems.get(t.id)||"";
      const fill=row.querySelector(".meter i");
      if(fill){fill.style.width=share*100+"%";fill.parentElement.setAttribute("aria-valuenow",Math.round(share*100));}
    }
    if(transfers.some(active))timer=setTimeout(watchSaves,1000);
  } catch(p){
    if(list.children.length)timer=setTimeout(watchSaves,3000);
  } finally {
    inFlight=false;if(refresh){refresh=false;watchSaves();}
  }
}
