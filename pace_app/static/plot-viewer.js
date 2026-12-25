import { h } from "./lib.js";

/** Native plot exports and a separate log-based live view. Only load the selected PNG. */
export function plotViewer({runId, caseNumber, createLive}) {
  const el = h("div", {class:"plot-viewer"}), controls = h("div", {class:"row plot-source"}), panel = h("div", {});
  el.append(controls,panel);
  let data=null, exports=[], active=false, chosen=null, group="residuals", selected=null, condition=null;
  let sourceKey="", nativeKey="", live=null;
  const groups = [["residuals","Residuals"],["forces","Forces"],["other","Other plots"]];
  const conditionId = p => JSON.stringify(p.condition || []);
  const conditionLabel = p => (p.condition || []).map(c=>c.parameter==="beta" ? `β = ${c.value}` : c.parameter==="alpha" ? `α = ${c.value}` : `Outer = ${c.value}`).join(" · ") || "Untagged";
  const url = p => `/api/runs/${encodeURIComponent(runId)}/cases/${caseNumber}/plot?name=${encodeURIComponent(p.name)}&v=${p.modified}-${p.size}`;
  function render() {
    const hasNative=exports.length>0, hasLive=!!data, mode=(chosen==="native"&&hasNative||chosen==="live"&&hasLive)?chosen:hasNative&&(!active||!hasLive)?"native":"live";
    const key=JSON.stringify([mode,hasNative,hasLive,active]);
    if (key!==sourceKey) {
      sourceKey=key;
      controls.replaceChildren(...[
        hasNative&&hasLive&&h("div",{class:"plot-selects",role:"group","aria-label":"Plot source"},
          h("button",{type:"button",class:mode==="native"?"selected-source":"","aria-pressed":String(mode==="native"),onclick:()=>{chosen="native";render();}},"STAR-CCM+ exports"),
          h("button",{type:"button",class:mode==="live"?"selected-source":"","aria-pressed":String(mode==="live"),onclick:()=>{chosen="live";render();}},"Live log plots")),
        h("span",{class:"quiet small"},mode==="native"?(active?"Original PNG snapshots from STAR-CCM+ · not live":"Original plot exports from STAR-CCM+"):(active?"Live solver-log preview":"Solver-log preview")),
        mode==="live"&&!hasNative&&h("span",{class:"quiet small"},"No exported plot pictures found on PACE.")].filter(Boolean));
    }
    if (mode==="live") {
      nativeKey="";
      if (!live) {live=createLive();panel.replaceChildren(live.el);}
      live.update(data);
      return;
    }
    if (live) { live.dispose(); live=null; }
    const conditionRecords=[...new Map(exports.map(p=>[conditionId(p),p])).values()];
    // Prefer the most recently exported condition; never switch away from a user's selection.
    if (!conditionRecords.some(p=>conditionId(p)===condition)) condition=conditionId(exports[0]);
    const matching=exports.filter(p=>conditionId(p)===condition);
    const available=groups.filter(([k])=>matching.some(p=>p.group===k));
    if (!available.some(([k])=>k===group)) group=available[0][0];
    const plots=matching.filter(p=>p.group===group);
    const current=plots.find(p=>p.name===selected)||plots[0];
    selected=current.name;
    const signature=JSON.stringify([condition,group,selected,exports]);
    if (signature===nativeKey) return;
    nativeKey=signature;
    const src=url(current);
    const error=h("p",{class:"quiet small",hidden:true},"Could not load this picture. It may still be writing. ");
    const img=h("img",{src,alt:`${current.label} — ${conditionLabel(current)}`,onerror:()=>{error.hidden=false;},onload:()=>{error.hidden=true;}});
    error.append(h("button",{class:"link",type:"button",onclick:()=>{img.src=src+"&retry="+Date.now();}},"Retry"));
    const openGroup=k=>{group=k;selected=null;render();panel.querySelector("[aria-selected=true]")?.focus();};
    panel.replaceChildren(
      h("div",{class:"block-head"},h("div",{class:"tabs",role:"tablist","aria-label":"Exported plots",onkeydown:e=>{if(/^Arrow(Left|Right)$/.test(e.key)&&available.length>1){e.preventDefault();const at=available.findIndex(([k])=>k===group);openGroup(available[(at+(e.key==="ArrowRight"?1:available.length-1))%available.length][0]);}}},
        available.map(([k,label])=>h("button",{type:"button",role:"tab",id:"native-tab-"+k,"aria-selected":String(k===group),"aria-controls":"native-panel",tabindex:k===group?"0":"-1",onclick:()=>openGroup(k)},label))),
        h("div",{class:"plot-selects"},conditionRecords.length>1&&h("select",{"aria-label":"Sweep condition",onchange:e=>{condition=e.target.value;selected=null;render();panel.querySelector('[aria-label="Sweep condition"]')?.focus();}}, conditionRecords.map(p=>h("option",{value:conditionId(p),selected:conditionId(p)===condition},conditionLabel(p)))),
          plots.length>1&&h("select",{"aria-label":"Exported monitor",onchange:e=>{selected=e.target.value;render();panel.querySelector('[aria-label="Exported monitor"]')?.focus();}},plots.map(p=>h("option",{value:p.name,selected:p.name===selected},plots.filter(q=>q.label===p.label).length>1?p.name:p.label))))),
      h("div",{id:"native-panel",role:"tabpanel","aria-labelledby":"native-tab-"+group},h("figure",{class:"native-plot"},h("a",{href:src,target:"_blank",rel:"noopener",title:"Open at full resolution"},img),error),
        h("div",{class:"row plot-actions"},h("a",{href:src,download:current.short},"Download original PNG"),h("a",{href:src,target:"_blank",rel:"noopener"},"Open full size"),h("span",{class:"quiet small"},conditionLabel(current)))));
  }
  return {el,dispose(){live?.dispose();},update(next,images,running){data=next;exports=images;active=running;render();}};
}

