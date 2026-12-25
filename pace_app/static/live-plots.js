// Live charts are built from the parsed solver log, not from the running simulation.
// Every non-residual monitor gets its own plot, axis range and export.
import { h, problemBox } from "./lib.js";
import { plot, savePicture, saveCSV } from "./drawing.js";

const shortName = name => {
  const clean = name.replace(/\s+monitor$/i, "").trim();
  const key = clean.toLowerCase();
  return ({"coefficient of lift":"Lift", "coefficient of drag":"Drag",
    "pitching moment coefficient":"Pitching moment", "rolling moment coefficient":"Rolling moment",
    "yawing moment coefficient":"Yawing moment"})[key] || clean;
};
const monitorName = name => /\smonitor$/i.test(name) ? name : name + " Monitor";
export function liveCharts(data) {
  const charts = [];
  if (Object.keys(data?.residuals || {}).length) charts.push({
    key: "residuals", label: "Residuals", title: "Residuals", yLabel: "Residual", log: true,
    series: data.residuals,
  });
  for (const [name, values] of Object.entries(data?.forces || {})) charts.push({
    key: "monitor:" + name, label: shortName(name), title: monitorName(name), yLabel: monitorName(name),
    log: false, series: { [name]: values },
  });
  return charts;
}

export function livePlotPart({runName, caseNumber, view, getGoal}) {
  const el = h("div", {});
  let figure = null, shape = "", data = null;
  const chartViews = view.charts ??= new Map();
  const sampleNote = h("span", {class:"small quiet"}), attemptNote=h("p",{class:"quiet small",role:"status"});
  const note = () => {
    sampleNote.textContent = data?.sampled ? "Older history sampled; CSV contains displayed points." : "";
    attemptNote.textContent = data?.previous_attempt ? "Previous attempt shown — waiting for the new solver to log iterations." : "";
    attemptNote.hidden = !data?.previous_attempt;
  };
  function build(charts) {
    figure?.dispose();
    if (!charts.length) {
      figure = null;
      el.replaceChildren(h("h2", {class:"block-head"}, "Residuals"),
        h("p", {class:"quiet"}, "The plot starts with the first iteration."));
      return;
    }
    if (!charts.some(c => c.key === view.tab)) view.tab = charts[0].key;
    const chart = charts.find(c => c.key === view.tab);
    if (!chartViews.has(chart.key)) chartViews.set(chart.key, {hidden:new Set(), last:0, range:null});
    const currentView = chartViews.get(chart.key);
    figure = plot(chart.title, data.iterations, chart.series,
      {log:chart.log, view:currentView, goal:getGoal(), yLabel:chart.yLabel});
    // Individual tabs for the usual small set of monitors; one picker if there are many.
    const residual = charts.find(c => c.log);
    const monitors = charts.filter(c => !c.log);
    const compact = monitors.length > 6;
    const tabs = compact ? [residual, {key:monitors.some(c=>c.key===chart.key)?chart.key:monitors[0].key, label:"Monitors"}].filter(Boolean) : charts;
    const open = key => {
      view.tab = key; build(liveCharts(data));
      el.querySelector("[aria-selected=true]")?.focus();
    };
    const tabId = key => "live-tab-" + charts.findIndex(c => c.key === key);
    const picker = compact && !chart.log && h("select", {"aria-label":"Monitor to show", onchange:e=>{
      view.tab=e.target.value;build(liveCharts(data));el.querySelector('[aria-label="Monitor to show"]')?.focus();
    }}, monitors.map(c=>h("option",{value:c.key, selected:c.key===chart.key}, c.label)));
    const span = h("select", {"aria-label":"Iterations to show", onchange:e=>{
      currentView.last=Number(e.target.value);currentView.range=null;
      const next=liveCharts(data).find(c=>c.key===chart.key);
      figure.update(data.iterations,next.series,getGoal());
    }}, [[0,"All iterations"],[500,"Last 500"],[100,"Last 100"]].map(([v,t])=>
      h("option",{value:String(v), selected:currentView.last===v},t)));
    const name = `${runName} case ${caseNumber} ${chart.title}`, trouble=h("div",{});
    el.replaceChildren(h("div",{class:"block-head live-chart-head"},
      h("div",{class:"tabs live-chart-tabs",role:"tablist","aria-label":"Live plots",onkeydown:e=>{
        const k=tabs.findIndex(c=>c.key===view.tab);
        if (["ArrowLeft","ArrowRight","Home","End"].includes(e.key) && tabs.length>1) {
          e.preventDefault();
          open(tabs[e.key==="Home"?0:e.key==="End"?tabs.length-1:(k+(e.key==="ArrowRight"?1:tabs.length-1))%tabs.length].key);
        }
      }}, tabs.map(c=>h("button",{type:"button",role:"tab",id:tabId(c.key),"aria-controls":"live-plot-panel",
        "aria-selected":String(c.key===chart.key),tabindex:c.key===chart.key?"0":"-1",onclick:()=>open(c.key)},c.label))),
      h("div",{class:"plot-selects"},picker,span)),
      attemptNote, h("div",{id:"live-plot-panel",role:"tabpanel","aria-labelledby":tabId(chart.key)},figure),
      h("div",{class:"row plot-actions"},
        h("button",{type:"button",onclick:()=>savePicture(figure,name).catch(p=>trouble.replaceChildren(problemBox({title:"Couldn't export plot",help:p.message})))}, "Export PNG"),
        h("button",{type:"button",onclick:()=>saveCSV(figure,name)},"Export displayed CSV"),sampleNote),trouble);
  }
  return {el, dispose(){figure?.dispose();}, update(next) {
    if (next === data && figure) return;
    data=next;note();
    const charts=liveCharts(data);
    const now=JSON.stringify(charts.map(c=>[c.key,Object.keys(c.series)]));
    const chart=charts.find(c=>c.key===view.tab);
    if (!figure || now!==shape || !chart || !figure.update(data.iterations,chart.series,getGoal())) {
      shape=now;build(charts);
    }
  }};
}
