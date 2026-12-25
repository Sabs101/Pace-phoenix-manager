// The two drawings in the app: the line a run travels along, and the solver plots.
import { h, s } from "./lib.js";

let drawn = 0;
/**
 * One continuous line through the stages. `stages` is [{label, note, share}], `at` is how far
 * along the line is (stage number plus a fraction), and `end` is "live", "halt", "fail" or "home".
 * "home" means PACE's part is over: the last stage is the trip back, drawn in blue, `home` from 0 to 1.
 */
export function pathLine(stages, at, end = "live", labels, home = 0) {
  const total = stages.reduce((n, x) => n + x.share, 0), tall = 84, id = ++drawn;
  const svg = s("svg", { role: "img", "aria-label": `${stages[Math.min(stages.length - 1, Math.floor(at))].label}${end === "fail" ? ", failed here" : ""}` });
  const list = h("ol", { style: `grid-template-columns: ${stages.map((x) => `minmax(0, ${x.share}fr)`).join(" ")}` },
    stages.map((x, i) => h("li", { class: i > at ? "later" : "", "aria-current": i === Math.floor(at) ? "step" : undefined }, labels?.[i] ?? x.label, x.note && h("small", {}, x.note))));
  const box = h("div", { class: "path" }, svg, list);

  const draw = () => {
    const w = Math.max(240, box.clientWidth), low = tall - 20, high = 20, r = 22, edges = [0];
    for (const x of stages) edges.push(edges.at(-1) + (x.share / total) * w);
    let d = `M0 ${low}`, y = low;
    for (let i = 1; i < stages.length; i++) {
      const x = edges[i], next = y === low ? high : low, way = next < y ? -1 : 1;
      d += `H${x - r}Q${x} ${y} ${x} ${y + way * r}V${next - way * r}Q${x} ${next} ${x + r} ${next}`;
      y = next;
    }
    d += `H${w}`;
    const i = Math.min(stages.length - 1, Math.floor(at));
    const bend = edges[stages.length - 1] - r;                  // where the last stage starts to turn
    const target = end === "home" ? bend : Math.min(w - 14, Math.max(14, edges[i] + r * (i ? 1.4 : 0) + (at - i) * (edges[i + 1] - edges[i] - r * 1.4)));
    const gone = s("path", { class: "gone", d, fill: "none", "stroke-width": 14 });
    svg.setAttribute("viewBox", `0 0 ${w} ${tall}`);
    svg.replaceChildren(s("path", { class: "ahead", d, fill: "none", "stroke-width": 14 }), gone);
    const length = gone.getTotalLength();
    const along = (x) => {                                      // distance along the line at which it reaches x
      let lo = 0, hi = length;
      for (let k = 0; k < 24; k++) { const mid = (lo + hi) / 2; gone.getPointAtLength(mid).x < x ? lo = mid : hi = mid; }
      return hi;
    };
    const reached = along(target), point = gone.getPointAtLength(reached);
    gone.setAttribute("stroke-dasharray", `${reached} ${length}`);
    if (end === "home") {
      const back = home >= 1 ? length : along(bend + home * (w - 14 - bend)), here = gone.getPointAtLength(back);
      svg.append(s("path", { d, fill: "none", stroke: "var(--blue)", "stroke-width": 14, "stroke-dasharray": `0 ${reached} ${back - reached} ${length}` }));
      if (home < 1) svg.append(s("circle", { cx: here.x, cy: here.y, r: 14, fill: "var(--paper)", stroke: "var(--blue)", "stroke-width": 8 }));
    }
    if (end === "live") svg.append(s("circle", { cx: point.x, cy: point.y, r: 14, fill: "var(--paper)", stroke: "var(--red)", "stroke-width": 8 }));
    if (end === "halt") svg.append(s("circle", { cx: point.x, cy: point.y, r: 17, fill: "var(--ink)" }), s("path", { d: `M${point.x - 4} ${point.y - 7}v14M${point.x + 4} ${point.y - 7}v14`, stroke: "#fff", "stroke-width": 4 }));
    if (end === "fail") svg.append(s("circle", { cx: point.x, cy: point.y, r: 17, fill: "var(--ink)" }), s("path", { d: `M${point.x - 6} ${point.y - 6}l12 12M${point.x + 6} ${point.y - 6}l-12 12`, stroke: "#fff", "stroke-width": 4 }));
  };
  const observer = new ResizeObserver(draw);
  observer.observe(box);
  box.dispose = () => observer.disconnect();
  box.dataset.path = id;
  return box;
}

// Independent scientific charts. Native solver exports remain a separate image view.
// Muted, stable engineering colors; do not assign colors by log column order.
const PALETTE = {"continuity":"#347b94","energy":"#9c9074","sdr":"#ce9eaf",
  "tke":"#74966f","x-momentum":"#cbb052","y-momentum":"#bd6365","z-momentum":"#59636b"};
const RESIDUAL_ORDER = Object.keys(PALETTE);
const EXTRA_COLORS=["#80649a","#b37b45","#437c99","#477c62"];
const styleKey = name => name.trim().toLowerCase().replace(/\s+residual$/, "");
const orderNames = (series, log) => Object.keys(series).sort((a,b) => {
  if (!log) return 0;
  const rank=n=>{ const i=RESIDUAL_ORDER.indexOf(styleKey(n)); return i<0?RESIDUAL_ORDER.length:i; };
  return rank(a)-rank(b)||a.localeCompare(b);
});
const curveStyle = (name,index,log) => {
  if (!log) return {color:"#197991",dash:""};
  const color=PALETTE[styleKey(name)];
  return {color:color||EXTRA_COLORS[index%EXTRA_COLORS.length],dash:!color&&index>=11?"5 3":""};
};
const tidy = v => !Number.isFinite(v) ? "—" : v === 0 ? "0" : Math.abs(v) >= 1e-3 && Math.abs(v) < 1e4 ? String(+v.toPrecision(5)) : v.toExponential(2);
const logLabel = (e,m=1) => m+"e"+(e<0?"-":"+")+String(Math.abs(e)).padStart(2,"0");

function niceStep(raw,integer=false) {
  if (!(raw>0) || !Number.isFinite(raw)) return 1;
  const mag=10**Math.floor(Math.log10(raw));
  const choices=[1,2,5,10];
  const step=choices.find(m=>m*mag>=raw*.84)||10;
  return integer ? Math.max(1,Math.ceil(step*mag)) : step*mag;
}
function stepTicks(lo,hi,step) {
  const first=Math.ceil(lo/step-1e-9),last=Math.floor(hi/step+1e-9),out=[];
  for(let k=first;k<=last&&out.length<500;k++) out.push(+(k*step).toPrecision(12));
  return out;
}
function linearLabel(v,step) {
  if(v===0)return "0";
  const digits=Math.max(0,Math.ceil(-Math.log10(step)-1e-9)+(String(+(step/10**Math.floor(Math.log10(step))).toFixed(8)).includes(".")?1:0));
  return (digits>6||Math.abs(v)>=1e7) ? v.toExponential(Math.min(8,Math.max(1,Math.ceil(Math.log10(Math.abs(v)/step))+1))) : String(+v.toFixed(digits));
}
function minorTicks(major,lo,hi,step,integer=false) {
  const divisions=integer&&step%4===0?4:5;
  const majorIndices=new Set(major.map(v=>Math.round(v/step*divisions)));
  const small=step/divisions;
  return integer&&(!Number.isInteger(small)||small<1)?[]:stepTicks(lo,hi,small).filter(v=>!majorIndices.has(Math.round(v/small)));
}

// Log residuals share an axis; linear quantities never do.
export function plot(title, iterations, series, { log, view, goal, yLabel = log ? "Residual" : "Monitor value" }) {
  const names = orderNames(series,log), values = new Map(), legendItems = new Map();
  if (!log && names.length !== 1) throw Error("A monitor chart must contain exactly one series");
  const box = h("figure", { class: "plot", "aria-label": title + " against iteration" });
  const surface = h("div", { class: "plot-surface" });
  let plotted = null, dragging = false, pending = false, drawnState = "";
  const stateKey = () => JSON.stringify([view.last,view.range??null,[...view.hidden].sort()]);
  const sameArray = (a,b) => a===b || (a.length===b.length && a.every((v,i)=>v===b[i]));
  const full = () => {
    const last = iterations.at(-1) ?? 1, actualFirst = iterations[0] ?? 0, first = actualFirst === 1 ? 0 : actualFirst;
    return [view.last ? Math.max(first, last - view.last + 1) : first, Math.max(last, first + 1)];
  };
  function bounds() {
    const [a,b] = full();
    if (!view.range) return [a,b];
    const width = Math.min(b-a, Math.max(1, view.range[1]-view.range[0]));
    const left = Math.min(b-width, Math.max(a, view.range[0]));
    return [left, left+width];
  }
  function zoom(factor, center) {
    const [a,b] = bounds(), [min,max] = full(), w = Math.min(max-min, Math.max(1,(b-a)*factor));
    center ??= (a+b)/2;
    const left = Math.min(max-w, Math.max(min, center - (center-a)/(b-a)*w));
    view.range = w >= max-min ? null : [left,left+w];
    draw();
  }
  const btn = (label, fn) => h("button", { type: "button", class: "plot-button", onclick: fn }, label);
  const rangeLabel = h("span", {class:"small quiet"});
  const readout=h("span",{class:"small quiet chart-iteration"});
  const tools = h("div", {class:"plot-tools"}, btn("Zoom in", () => zoom(.5)), btn("Zoom out", () => zoom(2)), btn("Reset zoom", () => {view.range = null; draw();}), rangeLabel);
  // Readings live outside the drawing: the printed chart remains uncluttered.
  const readingValues=h("div",{class:"chart-readings"},readout,names.map(n=>{
    const value=h("span",{class:"chart-reading-value"});values.set(n,value);
    return h("span",{class:"chart-reading"},h("span",{style:"color:"+curveStyle(n,names.indexOf(n),log).color}, "●")," "+n+": ",value);
  }));
  const details=h("details",{class:"chart-values"},h("summary",{},"Monitor values"),readingValues);
  box.append(tools, h("div",{class:"plot-paper"},surface),details);

  function draw() {
    if (dragging) { pending = true; return; }
    // Preserve the scientific sheet at wide sizes, but scale text and gutters
    // inversely with the SVG's CSS scale so labels stay readable on laptops.
    const measured=Math.max(280,surface.clientWidth||780), desktop=measured>=640;
    const W=desktop?1600:measured, q=desktop?Math.max(1,W/measured):1;
    const baseH=desktop?Math.max(900,410*q):420;
    const font=desktop?Math.max(12,11*q):11;
    const L=desktop?Math.max(76,66*q):59, R=desktop?24*q:12, T=desktop?48*q:34, B=desktop?48*q:43;
    const bottom=baseH-B,right=W-R;
    const legendRow=desktop?17*q:18, legendWidth=Math.min(desktop?Math.min(330*q,W-24):W-24,
      Math.max(desktop?132*q:120,Math.ceil(Math.max(...names.map(n=>n.length),1)*font*.57+42*q)));
    // Use an inset only when the readable legend can physically fit. The
    // occupancy check below still moves it outside if it would obscure a line.
    const legendInset=desktop&&names.length<=12&&legendWidth<(right-L)*.48&&
      names.length*legendRow+12*q<(bottom-T)*.55;
    const legendCols=legendInset?1:Math.max(1,Math.floor((W-20)/legendWidth));
    const legendRows=Math.ceil(names.length/legendCols), legendHeight=legendRows*legendRow+12*q;
    let H=baseH+(legendInset?0:legendHeight+6*q);
    const [x0,x1] = bounds(), shown = names.filter(n => !view.hidden.has(n));
    const indices = iterations.map((_,k)=>k).filter(k => iterations[k] >= x0 && iterations[k] <= x1);
    // Include neighbouring points for continuous lines at the viewport edges.
    let from = Math.max(0, iterations.findIndex(i => i >= x0)-1);
    if (x0 > (iterations.at(-1) ?? 0)) from = Math.max(0,iterations.length-1);
    let end = iterations.findIndex(i => i > x1);
    if (end < 0) end = iterations.length-1;
    const valid = v => Number.isFinite(v) && (!log || v > 0);
    let lo = Infinity, hi = -Infinity;
    // Neighbouring points make the line continuous at a zoom edge, but they
    // must not inflate the visible y-scale when the outside sample is a spike.
    const yFrom=indices.length?indices[0]:from, yEnd=indices.length?indices.at(-1):end;
    for (const n of shown) for (let k=yFrom; k<=yEnd; k++) {
      const v=series[n][k]; if (valid(v)) { const p=log?Math.log10(v):v; lo=Math.min(lo,p); hi=Math.max(hi,p); }
    }
    const noData=!Number.isFinite(lo);
    if (noData) [lo,hi] = log ? [-6,0] : [0,1];
    let yStep=1;
    if (log) {
      // Tight limits retain real restart spikes and decade/half-decade labels.
      if(hi-lo<.5){const center=(hi+lo)/2;lo=center-.25;hi=center+.25;}
      const pad=(hi-lo)*.004;lo-=pad;hi+=pad;
    } else {
      // Do not round outward to entire major ticks or force the axis through zero.
      const pad=(hi-lo)*.008 || Math.abs(hi)*.02 || .01;
      lo-=pad;hi+=pad;
      yStep=niceStep((hi-lo)/Math.max(4,Math.floor((bottom-T)/(desktop?39*q:35))));
      if(hi===lo)hi=lo+yStep;
    }
    const X=i=>L+(i-x0)/(x1-x0)*(right-L), YP=p=>T+(hi-p)/(hi-lo)*(bottom-T), Y=v=>YP(log?Math.log10(v):v);
    const svg=s("svg",{viewBox:`0 0 ${W} ${H}`,role:"group","aria-label":title+" chart",xmlns:"http://www.w3.org/2000/svg",style:`font-family:Arial,sans-serif;font-size:${font}px;fill:#333a3e`});
    const line = (d,stroke="#cbd0d2",extra={})=>s("path",{d,stroke,fill:"none","stroke-width":1,...extra});
    const txt=(x,y,word,extra={})=>s("text",{x,y,fill:"#333a3e",...extra},word);
    const clip="plot-clip-"+(++drawn);
    const paper=s("rect",{width:W,height:H,fill:"#fff"});
    svg.append(paper,s("defs",{},s("clipPath",{id:clip},s("rect",{x:L,y:T,width:right-L,height:bottom-T}))));
    svg.append(txt(W/2,desktop?30*q:19,title,{"text-anchor":"middle","font-size":Math.max(10,Math.min(desktop?14*q:12,(W-24)/Math.max(1,title.length)*1.65))}));

    // A neutral fine grid with darker major divisions. Batch paths to keep redraws cheap.
    const minor=s("g",{"data-grid":"minor"}),major=s("g",{"data-grid":"major"}),labels=s("g",{"data-axis":"labels"});
    let minorD="",majorD="",tickMinor="",tickMajor="";
    const hGrid=(p,heavy)=> {
      if(p<lo-1e-9||p>hi+1e-9)return;
      const y=YP(p).toFixed(2);
      if(heavy){majorD+=`M${L} ${y}H${right}`;tickMajor+=`M${L-5} ${y}H${L}`;}
      else{minorD+=`M${L} ${y}H${right}`;tickMinor+=`M${L-3} ${y}H${L}`;}
    };
    if(log) {
      const span=hi-lo, decadeHeight=(bottom-T)/span;
      const stride=Math.max(1,Math.ceil(span/60));
      const first=Math.floor(lo),last=Math.ceil(hi);
      let prevY=Infinity;
      for(let e=first;e<=last;e+=stride) {
        if(e>=lo-1e-9&&e<=hi+1e-9){
          hGrid(e,true);
          if(prevY-YP(e)>=font+3){labels.append(txt(L-8*q,YP(e)+font*.32,logLabel(e),{"text-anchor":"end","font-size":font}));prevY=YP(e);}
        }
        if(stride===1&&e<last){
          for(let m=2;m<=9;m++){
            const p=e+Math.log10(m);
            if(p<lo-1e-9||p>hi+1e-9)continue;
            const half=m===5&&decadeHeight*.301>=font+3;
            if(span<=16||m===2||m===5)hGrid(p,half);
            if((half||span<1.4)&&prevY-YP(p)>=font+3&&YP(p)-YP(e+1)>=font+3){
              labels.append(txt(L-8*q,YP(p)+font*.32,logLabel(e,m),{"text-anchor":"end","font-size":font}));prevY=YP(p);
            }
          }
        }
      }
    } else {
      const yMarks=stepTicks(lo,hi,yStep);
      for(const v of minorTicks(yMarks,lo,hi,yStep))hGrid(v,false);
      for(const v of yMarks){hGrid(v,true);labels.append(txt(L-8*q,Y(v)+font*.32,linearLabel(v,yStep),{"text-anchor":"end","font-size":font}));}
    }
    const xStep=niceStep((x1-x0)/Math.max(3,Math.floor((right-L)/(desktop?46*q:46))),true);
    const xMarks=stepTicks(x0,x1,xStep);
    for(const i of minorTicks(xMarks,x0,x1,xStep,true)){
      const x=X(i).toFixed(2);minorD+=`M${x} ${T}V${bottom}`;tickMinor+=`M${x} ${bottom}v3`;
    }
    for(const i of xMarks){
      const x=X(i).toFixed(2);majorD+=`M${x} ${T}V${bottom}`;tickMajor+=`M${x} ${bottom}v5`;
      labels.append(txt(x,bottom+17*q,String(i),{"text-anchor":"middle","font-size":font}));
    }
    minor.append(line(minorD,"#e9ebeb",{"stroke-width":.65}));
    major.append(line(majorD,"#d5d8d9",{"stroke-width":.9}));
    labels.append(line(tickMinor,"#4b5358",{"stroke-width":.75}),line(tickMajor,"#343c40"));
    svg.append(minor,major);
    svg.append(line(`M${L} ${T}H${right}V${bottom}`,"#d9dddf",{"stroke-width":.8}),
      line(`M${L} ${T}V${bottom}H${right}`,"#343c40",{"stroke-width":1.3}),labels,
      txt((L+right)/2,baseH-13*q,"Iteration",{"text-anchor":"middle","font-size":font}),
      txt(0,0,yLabel,{transform:`translate(${desktop?18*q:12} ${(T+bottom)/2}) rotate(-90)`,"text-anchor":"middle","font-size":Math.min(font,(bottom-T-12)/Math.max(1,yLabel.length)*1.7)}));
    if(noData) svg.append(txt((L+right)/2,(T+bottom)/2,shown.length?"No valid samples in this range":"Select a monitor to display",{"text-anchor":"middle","font-size":13}));
    const curves=s("g",{"clip-path":`url(#${clip})`});
    for (const n of shown) {
      let d="", pen="M", points=0, lastPoint=null;
      for(let k=from;k<=end;k++){
        const v=series[n][k]; if(!valid(v)){pen="M";continue;}
        lastPoint=[X(iterations[k]),Y(v)]; d+=`${pen}${lastPoint[0].toFixed(2)} ${lastPoint[1].toFixed(2)}`;pen="L";points++;
      }
      const {color,dash}=curveStyle(n,names.indexOf(n),log);
      curves.append(s("path",{d,fill:"none",stroke:color,"stroke-width":desktop?Math.max(2.6,1.65*q):1.65,"stroke-dasharray":dash,"stroke-linejoin":"round","data-monitor":n}));
      if(points===1) curves.append(s("circle",{cx:lastPoint[0],cy:lastPoint[1],r:2.5,fill:color}));
    }
    svg.append(curves);
    const rule=line("","#89959b",{"stroke-width":.8,visibility:"hidden","data-transient":"1"});
    svg.append(rule);
    const legend=s("g",{"data-legend":"monitors"});
    legendItems.clear();
    const legendW=legendInset?legendWidth:legendCols*legendWidth;
    let lx=(W-legendW)/2,ly=baseH+3*q;
    if(legendInset){
      // The preferred upper-right legend must not cover convergence data.
      // Pick the least occupied corner, favoring the upper right on ties.
      const inset=16*q,candidates=[[right-legendW-inset,T+inset],[L+inset,T+inset],
        [right-legendW-inset,bottom-legendHeight-inset],[L+inset,bottom-legendHeight-inset]];
      const occupancy=([x,y])=>{
        let hits=0;
        for(const n of shown)for(let k=from;k<=end;k++){
          const v=series[n][k];if(!valid(v))continue;
          const px=X(iterations[k]),py=Y(v);
          if(px>=x-4&&px<=x+legendW+4&&py>=y-4&&py<=y+legendHeight+4) hits++;
          if(k>from&&valid(series[n][k-1])){
            const ax=X(iterations[k-1]),ay=Y(series[n][k-1]);
            if(Math.min(ax,px)<=x+legendW&&Math.max(ax,px)>=x&&Math.min(ay,py)<=y+legendHeight&&Math.max(ay,py)>=y)hits++;
          }
        }
        return hits;
      };
      const scores=candidates.map(occupancy),best=scores.indexOf(Math.min(...scores));
      if(scores[best]===0) [lx,ly]=candidates[best];
      else { // Keep all curve segments visible when every corner is occupied.
        H=baseH+legendHeight+6*q;
        svg.setAttribute("viewBox",`0 0 ${W} ${H}`);
        paper.setAttribute("height",H);
      }
    }
    legend.append(s("rect",{x:lx,y:ly,width:legendW,height:legendHeight,rx:2,fill:"#fff",stroke:"#7a8588","stroke-width":.9}));
    names.forEach((n,index)=>{
      const active=!view.hidden.has(n), {color,dash}=curveStyle(n,index,log);
      const col=legendInset?0:index%legendCols,row=legendInset?index:Math.floor(index/legendCols);
      const x=lx+col*legendWidth+4*q,y=ly+6*q+row*legendRow;
      const cap=Math.max(5,Math.floor((legendWidth-34*q)/(font*.57))), text=n.length>cap?n.slice(0,cap-1)+"…":n;
      const item=s("g",{"data-legend-monitor":n,role:"checkbox",tabindex:"0","aria-label":"Show "+n,"aria-checked":String(active),class:"chart-legend-item",opacity:active?1:.48},
        s("title",{},n+" — toggle curve"),
        s("rect",{x,y,width:legendWidth-8*q,height:legendRow,fill:"#fff","fill-opacity":0,stroke:"none","pointer-events":"all"}),
        line(`M${x+4*q} ${y+legendRow/2}h${20*q}`,color,{"stroke-width":desktop?Math.max(2.8,2*q):2,"stroke-dasharray":dash}),
        txt(x+29*q,y+legendRow*.72,text,{"font-size":font,"text-decoration":active?"none":"line-through"}));
      if(!active)item.setAttribute("data-legend-hidden","1");
      const toggle=()=>{active?view.hidden.add(n):view.hidden.delete(n);draw();legendItems.get(n)?.focus?.();};
      item.addEventListener("click",toggle);
      item.addEventListener("keydown",e=>{if(e.key===" "||e.key==="Enter"){e.preventDefault();toggle();}});
      legendItems.set(n,item);legend.append(item);
    });
    svg.append(legend);
    const read=k=>{
      const at=k??indices.at(-1);
      for(const n of names)values.get(n).textContent=tidy(series[n][at]);
      readout.textContent=at===undefined?"No data":`Iteration ${iterations[at]}`;
      rule.setAttribute("visibility",k===null?"hidden":"visible");
      if(k!==null){const x=X(iterations[k]);rule.setAttribute("d",`M${x} ${T}V${bottom}`);}
    };
    const inPlot=e=>{
      const b=svg.getBoundingClientRect(),y=(e.clientY-b.top)/b.height*H,x=(e.clientX-b.left)/b.width*W;
      return y>=T&&y<=bottom&&x>=L&&x<=right&&!(x>=lx&&x<=lx+legendW&&y>=ly&&y<=ly+legendHeight);
    };
    const axisX=e=>{const b=svg.getBoundingClientRect();return x0+((e.clientX-b.left)/b.width*W-L)/(W-L-R)*(x1-x0);};
    let start=null;
    svg.addEventListener("pointerdown",e=>{if(e.button!==0 || !view.range || !inPlot(e))return;start=axisX(e);dragging=true;svg.setPointerCapture(e.pointerId);});
    svg.addEventListener("pointerup",e=>{if(start===null)return;const delta=start-axisX(e);start=null;dragging=false;view.range=[x0+delta,x1+delta];pending=false;draw();});
    svg.addEventListener("pointercancel",()=>{start=null;dragging=false;if(pending){pending=false;draw();}});
    svg.addEventListener("pointermove",e=>{if(dragging||!indices.length)return;if(!inPlot(e)){read(null);return;}const x=axisX(e);let a=0,b=indices.length-1;while(b-a>1){const m=(a+b)>>1;iterations[indices[m]]<x?a=m:b=m;}read(Math.abs(iterations[indices[a]]-x)<=Math.abs(iterations[indices[b]]-x)?indices[a]:indices[b]);});
    svg.addEventListener("pointerleave",()=>read(null));
    svg.addEventListener("wheel",e=>{if(!e.ctrlKey||!inPlot(e))return;e.preventDefault();zoom(e.deltaY>0?1.6:.625,Math.max(x0,Math.min(x1,axisX(e))));},{passive:false});
    surface.replaceChildren(svg);read(null);
    rangeLabel.textContent=`Iterations ${Math.max(Math.ceil(x0),iterations[0]??0).toLocaleString()}–${Math.floor(x1).toLocaleString()}`;
    plotted={svg,shown,indices,iterations,series,names,axes:{x:[x0,x1],y:[lo,hi],log}};drawnState=stateKey();
  }
  box.update=(its,next,reach)=>{
    if(!next||JSON.stringify(orderNames(next,log))!==JSON.stringify(names))return false;
    if(drawnState===stateKey()&&sameArray(iterations,its)&&names.every(n=>sameArray(series[n],next[n])))return true;
    iterations=its;series=next;goal=reach;draw();return true;
  };
  box.chartData=()=>plotted;
  let wide=0;
  const observer=new ResizeObserver(()=>{if(surface.clientWidth&&surface.clientWidth!==wide){wide=surface.clientWidth;draw();}});
  observer.observe(surface);box.dispose=()=>observer.disconnect();
  draw();return box;
}

function saveBlob(blob,name,extension){
  const url=URL.createObjectURL(blob);h("a",{href:url,download:name.replace(/[<>:"/\\|?*]+/g,"-")+"."+extension}).click();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}
/** Reuse the chart geometry and styles in a compact, self-contained export. */
export function pictureSVG(box) {
  const {svg:original}=box.chartData(),svg=original.cloneNode(true);
  const [,,w,tall]=svg.getAttribute("viewBox").split(" ").map(Number);
  svg.querySelectorAll("[data-transient]").forEach(e=>e.remove());
  svg.querySelectorAll("[data-legend-hidden]").forEach(e=>e.remove());
  if(!svg.querySelectorAll("[data-legend-monitor]").length)svg.querySelectorAll("[data-legend]").forEach(e=>e.remove());
  svg.querySelectorAll("[tabindex]").forEach(e=>e.removeAttribute("tabindex"));
  svg.removeAttribute("xmlns"); // XMLSerializer supplies the SVG namespace exactly once
  svg.setAttribute("width",w*2);svg.setAttribute("height",tall*2);
  return svg;
}
export async function savePicture(box,name){
  const svg=pictureSVG(box);
  const image=new Image();image.src="data:image/svg+xml;charset=utf-8,"+encodeURIComponent(new XMLSerializer().serializeToString(svg));await image.decode();
  const canvas=h("canvas",{width:image.width,height:image.height});canvas.getContext("2d").drawImage(image,0,0);
  const blob=await new Promise(done=>canvas.toBlob(done,"image/png"));if(!blob)throw Error("Could not export plot");saveBlob(blob,name,"png");
}
export function csvText(box){
  const {shown,indices,iterations,series}=box.chartData();
  const cell=v=>'"'+String(v??"").replaceAll('"','""')+'"';
  return [["Iteration",...shown].map(cell).join(","),...indices.map(i=>[iterations[i],...shown.map(n=>series[n][i])].map(cell).join(","))].join("\r\n");
}
export function saveCSV(box,name){
  saveBlob(new Blob([csvText(box)],{type:"text/csv;charset=utf-8"}),name,"csv");
}
