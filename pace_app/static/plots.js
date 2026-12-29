import { h, problemBox, s } from "./lib.js";

// The two drawings in the app: the line a run travels along, and the solver plots.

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

// Solver plots drawn to look like Simcenter STAR-CCM+'s own plot window.
// The seven colors of a coupled SST run (Continuity to Z-momentum) are taken from the team's own STAR-CCM+
// export, corrected for the screenshot's color shift. The last line holds stand-ins for equations it didn't show.
// Colors belong to the equation, so a different column order in the log can't change them.
const PALETTE = {"continuity":"#0c7998","energy":"#a38e6f","sdr":"#e8aab8","tke":"#679a62",
  "x-momentum":"#e5c04b","y-momentum":"#db525a","z-momentum":"#606a76",
  "tdr":"#c77f3e","sa_nut":"#c77f3e","intermittency":"#4fb0ae","re_theta":"#7b6fa8"};
const EXTRA_COLORS=["#4fb0ae","#a0785a","#4a5fa5","#b8a200","#b0559b","#7fa8d1"];
const MONITOR_COLOR=PALETTE.continuity;
const styleKey = name => name.trim().toLowerCase().replace(/\s+residual$/, "");
// STAR-CCM+ lists residuals alphabetically.
const orderNames = (series, log) => log ? Object.keys(series).sort((a,b) => a.localeCompare(b,"en",{sensitivity:"base"})) : Object.keys(series);
/** {name: color}; equations without a color of their own take the spare ones in order. */
function curveColors(names, log) {
  let spare=0;
  return Object.fromEntries(names.map(n=>[n, !log?MONITOR_COLOR:PALETTE[styleKey(n)]||EXTRA_COLORS[spare++%EXTRA_COLORS.length]]));
}
const FONT='"Pace Plot","Noto Sans","Open Sans","Segoe UI","DejaVu Sans",Arial,sans-serif';
const ruler=document.createElement("canvas").getContext("2d");
const wordWidth=(word,size)=>{ruler.font=`${size}px ${FONT}`;return ruler.measureText(word).width;};
const TEXT="#3c3c3c", AXIS="#1a1a1a", FRAME="#404040", MAJOR="#dde0de", MINOR="#f2f4f3";
const tidy = v => !Number.isFinite(v) ? "—" : v === 0 ? "0" : Math.abs(v) >= 1e-3 && Math.abs(v) < 1e4 ? String(+v.toPrecision(5)) : v.toExponential(2);
/** 1e-04, the way STAR-CCM+ labels a residual axis. */
const logLabel = (e,m=1) => `${m}e${e<0?"-":"+"}${String(Math.abs(e)).padStart(2,"0")}`;

function niceStep(raw,integer=false) {
  if (!(raw>0) || !Number.isFinite(raw)) return 1;
  const mag=10**Math.floor(Math.log10(raw));
  const step=[1,2,5,10].find(m=>m*mag>=raw*.84)||10;
  return integer ? Math.max(1,Math.round(step*mag)) : step*mag;
}
function stepTicks(lo,hi,step) {
  const first=Math.ceil(lo/step-1e-9),last=Math.floor(hi/step+1e-9),out=[];
  for(let k=first;k<=last&&out.length<500;k++) out.push(+(k*step).toPrecision(12));
  return out;
}
function linearLabel(v,step) {
  if(Math.abs(v)<step*1e-6)return "0";
  const digits=Math.max(0,Math.ceil(-Math.log10(step)-1e-9));
  return (digits>6||Math.abs(v)>=1e7) ? v.toExponential(Math.min(8,Math.max(1,Math.ceil(Math.log10(Math.abs(v)/step))))) : String(+v.toFixed(digits));
}
/** At most four points per pixel column (first, lowest, highest, last): the same picture as every sample, and quick to draw. */
function thinPath(from,end,xAt,yAt,ok) {
  const parts=[]; let col=null,pen="M",count=0,first,low,high,last,only=null;
  const put=p=>{parts.push(pen,p.x.toFixed(1)," ",p.y.toFixed(1));pen="L";};
  const flush=()=>{
    if(col===null)return;
    const seen=new Set([first,low,high,last]);
    [...seen].sort((a,b)=>a.k-b.k).forEach(put);col=null;
  };
  for(let k=from;k<=end;k++){
    if(!ok(k)){flush();pen="M";continue;}
    const p={k,x:xAt(k),y:yAt(k)},c=Math.floor(p.x);count++;only=p;
    if(c!==col){flush();col=c;first=low=high=last=p;}
    else{last=p;if(p.y<low.y)low=p;if(p.y>high.y)high=p;}
  }
  flush();
  return {d:parts.join(""),single:count===1?only:null};
}

// Log residuals share an axis; linear quantities never do.
function plot(title, iterations, series, { log, view, yLabel = log ? "Residual" : "Monitor value" }) {
  const names = orderNames(series,log), colors = curveColors(names,log), values = new Map(), legendItems = new Map();
  if (!log && names.length !== 1) throw Error("A monitor chart must contain exactly one series");
  const box = h("figure", { class: "plot", "aria-label": title + " against iteration" });
  const surface = h("div", { class: "plot-surface" });
  let plotted = null, dragging = false, pending = false, drawnState = "";
  const stateKey = () => JSON.stringify([view.last,view.range??null,[...view.hidden].sort()]);
  const sameArray = (a,b) => a===b || (a.length===b.length && a.every((v,i)=>v===b[i]));
  const full = () => {
    const last = iterations.at(-1) ?? 1, first = iterations[0] ?? 0;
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
  const tools = h("div", {class:"plot-tools"}, btn("Zoom in", () => zoom(.5)), btn("Zoom out", () => zoom(2)), btn("Reset zoom", () => {view.range = null; draw();}), rangeLabel,
    h("span",{class:"small quiet"},"Drag across the plot to zoom"));
  // Readings live outside the drawing: the printed chart remains uncluttered.
  const readingValues=h("div",{class:"chart-readings"},readout,names.map(n=>{
    const value=h("span",{class:"chart-reading-value"});values.set(n,value);
    return h("span",{class:"chart-reading"},h("span",{style:"color:"+colors[n]}, "●")," "+n+": ",value);
  }));
  const details=h("details",{class:"chart-values",open:true},h("summary",{},"Values at the pointer"),readingValues);
  box.append(tools, h("div",{class:"plot-paper"},surface),details);

  function draw() {
    if (dragging) { pending = true; return; }
    // STAR-CCM+ exports 1600 x 900. Draw on the same sheet and scale it to the page, so lettering, lines
    // and legend keep its proportions; narrower pages use a smaller sheet so the text stays readable.
    const measured=Math.max(280,Math.round(surface.clientWidth||1000)), small=measured<560;
    const W=small?measured:Math.min(1600,Math.max(900,Math.round(measured*1.5))), H=Math.round(small?W*.8:W*9/16), font=small?10:12;
    const [x0,x1] = bounds(), shown = names.filter(n => !view.hidden.has(n));
    const valid = v => Number.isFinite(v) && (!log || v > 0);
    // First and last sample in view; one neighbour each side keeps lines continuous at a zoomed edge.
    let a=iterations.findIndex(i=>i>=x0), b=iterations.length-1;
    if(a<0)a=Math.max(0,iterations.length-1);
    while(b>a&&iterations[b]>x1)b--;
    const from=Math.max(0,a-1), end=Math.min(iterations.length-1,b+1);
    let lo = Infinity, hi = -Infinity;
    for (const n of shown) { const s=series[n]; for (let k=a;k<=b;k++) if (valid(s[k])) { if(s[k]<lo)lo=s[k]; if(s[k]>hi)hi=s[k]; } }
    const noData=!Number.isFinite(lo);
    if (noData) [lo,hi] = log ? [-6,0] : [0,1];
    else if (log) { lo=Math.log10(lo);hi=Math.log10(hi); }
    if(log&&hi-lo<.5){const c=(hi+lo)/2;lo=c-.25;hi=c+.25;}
    // The axis runs exactly from the lowest to the highest value, as in STAR-CCM+.
    if(!(hi>lo)){const pad=Math.abs(hi)*.02||.01;lo-=pad;hi+=pad;}

    // Tick labels decide how much room the axis needs.
    const T=small?30:51,B=small?42:55,R=small?14:35,bottom=H-B;
    const marks=[],minors=[];                                    // vertical axis, in plotted units
    if(log) {
      const decade=(bottom-T)/(hi-lo), stride=Math.max(1,Math.ceil((font+4)/decade)), fives=decade*.3>=font+6, all=decade>=44;
      const seen=(p)=>p>=lo-1e-9&&p<=hi+1e-9;
      for(let e=Math.floor(lo);e<=Math.ceil(hi);e++) {
        if(seen(e)&&e%stride===0)marks.push([e,logLabel(e)]);
        if(stride===1&&all)for(let m=2;m<=9;m++){                // 1 and 5 are labelled, the rest are fine lines
          const p=e+Math.log10(m);
          if(seen(p))(m===5&&fives||decade>500?marks:minors).push([p,logLabel(e,m)]);
        }
      }
    } else {
      const step=niceStep((hi-lo)/Math.max(3,Math.floor((bottom-T)/36)));
      for(const v of stepTicks(lo,hi,step))marks.push([v,linearLabel(v,step)]);
      for(const v of stepTicks(lo,hi,step/4))if(Math.abs(v/step-Math.round(v/step))>1e-6)minors.push([v,""]);
    }
    const L=Math.ceil(Math.max(...marks.map(m=>wordWidth(m[1],font)),20))+(small?30:46), right=W-R;
    const X=i=>L+(i-x0)/(x1-x0)*(right-L), YP=p=>T+(hi-p)/(hi-lo)*(bottom-T), Y=v=>YP(log?Math.log10(v):v);

    const svg=s("svg",{viewBox:`0 0 ${W} ${H}`,role:"group","aria-label":title+" chart",xmlns:"http://www.w3.org/2000/svg",style:`font-family:${FONT.replaceAll('"',"'")};font-size:${font}px`});
    const line = (d,stroke,width=1,extra={})=>s("path",{d,stroke,fill:"none","stroke-width":width,...extra});
    const txt=(x,y,word,extra={})=>s("text",{x,y,fill:TEXT,...extra},word);
    const clip="plot-clip-"+(++drawn);
    svg.append(s("rect",{width:W,height:H,fill:"#fff"}),s("defs",{},s("clipPath",{id:clip},s("rect",{x:L,y:T-2,width:right-L+1,height:bottom-T+4}))),
      txt((L+right)/2,T-(small?12:16),title,{"text-anchor":"middle","font-size":Math.min(font+1,(W-24)/Math.max(1,title.length)*1.65)}));
    let minorD="",majorD="",ticks="";const labels=s("g",{"data-axis":"labels"}),px=v=>(Math.round(v)+.5);
    for(const [p] of minors){const y=px(YP(p));minorD+=`M${L} ${y}H${right}`;ticks+=`M${L-3} ${y}H${L}`;}
    let above=Infinity;
    for(const [p,word] of [...marks].sort((m,n)=>m[0]-n[0])){
      const y=px(YP(p));majorD+=`M${L} ${y}H${right}`;ticks+=`M${L-6} ${y}H${L}`;
      if(above-y>=font+2){labels.append(txt(L-9,y+font*.36,word,{"text-anchor":"end"}));above=y;}
    }
    const xStep=niceStep((x1-x0)/Math.max(2,Math.floor((right-L)/Math.max(44,String(Math.round(x1)).length*font*.6+16))),true);
    for(const i of stepTicks(x0,x1,xStep/4)){
      const x=px(X(i)),major=Math.abs(i/xStep-Math.round(i/xStep))<1e-6;
      if(major){majorD+=`M${x} ${T}V${bottom}`;ticks+=`M${x} ${bottom}v6`;labels.append(txt(x,bottom+(small?8:7)+font,String(Math.round(i)),{"text-anchor":"middle"}));}
      else if(xStep>=2){minorD+=`M${x} ${T}V${bottom}`;ticks+=`M${x} ${bottom}v3`;}
    }
    svg.append(line(minorD,MINOR,1,{"data-grid":"minor"}),line(majorD,MAJOR,1,{"data-grid":"major"}),
      labels,txt((L+right)/2,H-(small?8:13),"Iteration",{"text-anchor":"middle"}),
      txt(0,0,yLabel,{transform:`translate(${small?font+2:23} ${(T+bottom)/2}) rotate(-90)`,"text-anchor":"middle","font-size":Math.min(font,(bottom-T)/Math.max(1,yLabel.length)*1.7)}));
    if(noData) svg.append(txt((L+right)/2,(T+bottom)/2,shown.length?"No valid samples in this range":"Select a monitor to display",{"text-anchor":"middle","font-size":13}));
    const curves=s("g",{"clip-path":`url(#${clip})`});
    for (const n of shown) {
      const v=series[n],{d,single}=thinPath(from,end,k=>X(iterations[k]),k=>Y(v[k]),k=>valid(v[k]));
      curves.append(line(d,colors[n],small?1.8:2.7,{"stroke-linejoin":"round","stroke-linecap":"round","data-monitor":n}));
      if(single) curves.append(s("circle",{cx:single.x,cy:single.y,r:2.5,fill:colors[n]}));
    }
    svg.append(curves,line(ticks,AXIS,1),line(`M${L+.5} ${T}V${bottom+.5}H${right}`,AXIS,1.2));
    const rule=line("","#8a8a8a",1,{visibility:"hidden","data-transient":"1"}), band=s("rect",{y:T,height:bottom-T,width:0,fill:"#0e7c9e","fill-opacity":.12,visibility:"hidden","data-transient":"1"});
    svg.append(band,rule);

    // Boxed legend inside the plot. It starts at the upper right and moves only if the curves are under it.
    const row=font+5, legendW=Math.min((right-L)*.6,Math.ceil(Math.max(...names.map(n=>wordWidth(n,font))))+37), legendH=names.length*row+5;
    const side=small?8:(right-L)*.065, gap=small?6:6;
    const spots={ur:[right-legendW-side,T+gap],ul:[L+side,T+gap],ll:[L+side,bottom-legendH-gap],lr:[right-legendW-side,bottom-legendH-gap]};
    const covered=([lx,ly])=>{let hit=0,all=0;const jump=Math.max(1,Math.floor((b-a)/300));
      for(const n of shown)for(let k=a;k<=b;k+=jump){const v=series[n][k];if(!valid(v))continue;all++;const x=X(iterations[k]),y=Y(v);if(x>lx-4&&x<lx+legendW+4&&y>ly-4&&y<ly+legendH+4)hit++;}
      return all?hit/all:0;};
    view.corner??="ur";
    if(covered(spots[view.corner])>.004){
      const [least,best]=Object.keys(spots).map(k=>[covered(spots[k]),k]).sort((p,q)=>p[0]-q[0])[0];
      view.corner=least<covered(spots.ur)/2?best:"ur";           // every corner is busy: stay where people look for it
    }
    const [lx,ly]=spots[view.corner];
    const legend=s("g",{"data-legend":"monitors"},s("rect",{x:lx,y:ly,width:legendW,height:legendH,rx:1,fill:"#fff",stroke:FRAME,"stroke-width":1.1}));
    legendItems.clear();
    names.forEach((n,index)=>{
      const active=!view.hidden.has(n), y=ly+2.5+index*row;
      let word=n;while(word.length>4&&wordWidth(word,font)>legendW-34)word=word.slice(0,-2)+"…";
      const item=s("g",{"data-legend-monitor":n,role:"checkbox",tabindex:"0","aria-label":"Show "+n,"aria-checked":String(active),class:"chart-legend-item",opacity:active?1:.45},
        s("title",{},n+(active?" (click to hide)":" (click to show)")),
        s("rect",{x:lx+2,y,width:legendW-4,height:row,fill:"#fff","fill-opacity":0,stroke:"none","pointer-events":"all"}),
        line(`M${lx+5.5} ${y+row/2}h22`,colors[n],2.7),
        txt(lx+30.5,y+row/2+font*.36,word,{"text-decoration":active?"none":"line-through"}));
      if(!active)item.setAttribute("data-legend-hidden","1");
      const toggle=()=>{active?view.hidden.add(n):view.hidden.delete(n);draw();legendItems.get(n)?.focus?.();};
      item.addEventListener("click",toggle);
      item.addEventListener("keydown",e=>{if(e.key===" "||e.key==="Enter"){e.preventDefault();toggle();}});
      legendItems.set(n,item);legend.append(item);
    });
    svg.append(legend);

    const some=iterations.length>0&&iterations[a]>=x0&&iterations[a]<=x1;
    const read=k=>{
      const at=k??(some?b:undefined);
      for(const n of names)values.get(n).textContent=tidy(series[n][at]);
      readout.textContent=at===undefined?"No data":`Iteration ${iterations[at]}`;
      rule.setAttribute("visibility",k===null?"hidden":"visible");
      if(k!==null){const x=X(iterations[k]);rule.setAttribute("d",`M${x} ${T}V${bottom}`);}
    };
    const spot=e=>{const r=svg.getBoundingClientRect();return [(e.clientX-r.left)/r.width*W,(e.clientY-r.top)/r.height*H];};
    const inPlot=e=>{const [x,y]=spot(e);return y>=T&&y<=bottom&&x>=L&&x<=right&&!(x>=lx&&x<=lx+legendW&&y>=ly&&y<=ly+legendH);};
    const axisX=e=>x0+(spot(e)[0]-L)/(right-L)*(x1-x0);
    let start=null;
    const finish=()=>{start=null;dragging=false;band.setAttribute("visibility","hidden");if(pending){pending=false;draw();}};
    svg.addEventListener("pointerdown",e=>{if(e.button!==0||e.pointerType==="touch"||!inPlot(e))return;start=axisX(e);dragging=true;svg.setPointerCapture(e.pointerId);});
    svg.addEventListener("pointerup",e=>{
      if(start===null)return;
      const [p,q]=[start,Math.min(x1,Math.max(x0,axisX(e)))].sort((m,n)=>m-n);
      if(X(q)-X(p)>6){view.range=[p,q];pending=true;}            // a plain click changes nothing
      finish();
    });
    svg.addEventListener("pointercancel",finish);
    svg.addEventListener("pointermove",e=>{
      if(dragging){const now=Math.min(x1,Math.max(x0,axisX(e))),p=X(Math.min(start,now)),q=X(Math.max(start,now));band.setAttribute("x",p);band.setAttribute("width",q-p);band.setAttribute("visibility","visible");return;}
      if(!some||!inPlot(e)){read(null);return;}
      const x=axisX(e);let p=a,q=b;while(q-p>1){const m=(p+q)>>1;iterations[m]<x?p=m:q=m;}
      read(Math.abs(iterations[p]-x)<=Math.abs(iterations[q]-x)?p:q);
    });
    svg.addEventListener("pointerleave",()=>{if(!dragging)read(null);});
    svg.addEventListener("dblclick",e=>{if(inPlot(e)&&view.range){view.range=null;draw();}});
    svg.addEventListener("wheel",e=>{if(!e.ctrlKey||!inPlot(e))return;e.preventDefault();zoom(e.deltaY>0?1.6:.625,Math.max(x0,Math.min(x1,axisX(e))));},{passive:false});
    surface.replaceChildren(svg);read(null);
    rangeLabel.textContent=`Iterations ${Math.max(Math.ceil(x0),iterations[0]??0).toLocaleString()}–${Math.floor(x1).toLocaleString()}`;
    const indices=[];if(some)for(let k=a;k<=b;k++)indices.push(k);
    plotted={svg,shown,indices,iterations,series,names,axes:{x:[x0,x1],y:[lo,hi],log}};drawnState=stateKey();
  }
  box.update=(its,next)=>{
    if(!next||JSON.stringify(orderNames(next,log))!==JSON.stringify(names))return false;
    if(drawnState===stateKey()&&sameArray(iterations,its)&&names.every(n=>sameArray(series[n],next[n])))return true;
    iterations=its;series=next;draw();return true;
  };
  box.chartData=()=>plotted;
  let wide=0;
  const observer=new ResizeObserver(()=>{if(surface.clientWidth&&surface.clientWidth!==wide){wide=surface.clientWidth;draw();}});
  observer.observe(surface);box.dispose=()=>observer.disconnect();
  draw();
  if(document.fonts&&!document.fonts.check(`12px "Pace Plot"`))document.fonts.load(`12px "Pace Plot"`).then(()=>{if(box.isConnected)draw();}).catch(()=>{});
  return box;
}

function saveBlob(blob,name,extension){
  const url=URL.createObjectURL(blob);h("a",{href:url,download:name.replace(/[<>:"/\\|?*]+/g,"-")+"."+extension}).click();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}
/** Reuse the chart geometry and styles in a compact, self-contained export. */
function pictureSVG(box) {
  const {svg:original}=box.chartData(),svg=original.cloneNode(true);
  const [,,w,tall]=svg.getAttribute("viewBox").split(" ").map(Number);
  svg.querySelectorAll("[data-transient]").forEach(e=>e.remove());
  svg.querySelectorAll("[data-legend-hidden]").forEach(e=>e.remove());
  if(!svg.querySelectorAll("[data-legend-monitor]").length)svg.querySelectorAll("[data-legend]").forEach(e=>e.remove());
  svg.querySelectorAll("[tabindex]").forEach(e=>e.removeAttribute("tabindex"));
  svg.removeAttribute("xmlns"); // XMLSerializer supplies the SVG namespace exactly once
  const scale=1920/w;                                           // the same sharpness from any window size
  svg.setAttribute("width",1920);svg.setAttribute("height",Math.round(tall*scale));
  return svg;
}
async function savePicture(box,name){
  const svg=pictureSVG(box);
  try{                                                           // a picture can't load the page's font, so put it inside
    const bytes=new Uint8Array(await (await fetch("/static/fonts/noto-sans-latin.woff2")).arrayBuffer());
    svg.prepend(s("style",{},`@font-face{font-family:"Pace Plot";src:url(data:font/woff2;base64,${btoa(Array.from(bytes,b=>String.fromCharCode(b)).join(""))}) format("woff2")}`));
  }catch{/* the next font in the list will do */}
  const image=new Image();image.src="data:image/svg+xml;charset=utf-8,"+encodeURIComponent(new XMLSerializer().serializeToString(svg));await image.decode();
  const canvas=h("canvas",{width:image.width,height:image.height});canvas.getContext("2d").drawImage(image,0,0);
  const blob=await new Promise(done=>canvas.toBlob(done,"image/png"));if(!blob)throw Error("Could not export plot");saveBlob(blob,name,"png");
}
function csvText(box){
  const {shown,indices,iterations,series}=box.chartData();
  const cell=v=>'"'+String(v??"").replaceAll('"','""')+'"';
  return [["Iteration",...shown].map(cell).join(","),...indices.map(i=>[iterations[i],...shown.map(n=>series[n][i])].map(cell).join(","))].join("\r\n");
}
function saveCSV(box,name){
  saveBlob(new Blob([csvText(box)],{type:"text/csv;charset=utf-8"}),name,"csv");
}

// ----------------------------------------------------------------------
// Live charts are built from the parsed solver log, not from the running simulation.
// Every non-residual monitor gets its own plot, axis range and export.

const shortName = name => {
  const clean = name.replace(/\s+monitor$/i, "").trim();
  const key = clean.toLowerCase();
  return ({"coefficient of lift":"Lift", "coefficient of drag":"Drag",
    "pitching moment coefficient":"Pitching moment", "rolling moment coefficient":"Rolling moment",
    "yawing moment coefficient":"Yawing moment"})[key] || clean;
};
const monitorName = name => /\smonitor$/i.test(name) ? name : name + " Monitor";
function liveCharts(data) {
  const charts = [];
  if (Object.keys(data?.residuals || {}).length) charts.push({
    key: "residuals", label: "Residuals", title: "Residuals", yLabel: "Residual", log: true,
    series: data.residuals,
  });
  for (const [name, values] of Object.entries(data?.forces || {})) charts.push({
    key: "monitor:" + name, label: shortName(name), title: monitorName(name) + " Plot", yLabel: monitorName(name),
    log: false, series: { [name]: values },
  });
  return charts;
}

export function livePlotPart({runName, caseNumber, view}) {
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
      {log:chart.log, view:currentView, yLabel:chart.yLabel});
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
      figure.update(data.iterations,next.series);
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
    if (!figure || now!==shape || !chart || !figure.update(data.iterations,chart.series)) {
      shape=now;build(charts);
    }
  }};
}

// ----------------------------------------------------------------------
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
