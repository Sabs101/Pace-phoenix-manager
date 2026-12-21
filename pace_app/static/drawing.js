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
  new ResizeObserver(draw).observe(box);
  box.dataset.path = id;
  return box;
}

// Line colors come from --s1 to --s10 in app.css, so they change with light and dark. Saved pictures always use the light ones.
const LIGHT = ["#191919", "#d0301b", "#0b3d91", "#8a857b", "#a8700a", "#2b7a4b", "#9a3f7c", "#00798c", "#5b4bb7", "#6b4a2b"];
const COLORS = LIGHT.map((_, i) => `var(--s${i + 1})`);
const onPaper = (color) => color.replace(/var\(--s(\d+)\)/, (_, n) => LIGHT[n - 1]);
const DASHES = ["", "", "", "7 4", "", "", "", "2 3", "", "9 3 2 3"];
const tidy = (v) => v === null || v === undefined ? "none" : Math.abs(v) >= 1e-3 && Math.abs(v) < 1e4 ? String(+v.toPrecision(4)) : v.toExponential(2);

function ticks(lo, hi, want) {
  const raw = (hi - lo) / want, mag = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].find((m) => raw <= m * mag) * mag, out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step / 1e6; v += step) out.push(Math.abs(v) < step / 1e6 ? 0 : +v.toPrecision(10));
  return out;
}

/** Lines against iteration. Residuals use a log scale; forces don't. `view` keeps choices between refreshes. */
export function plot(title, iterations, series, { log, view, goal }) {
  const names = Object.keys(series);
  const box = h("figure", { class: "plot", "aria-label": `${title} against iteration` });
  const L = 56, R = 10, T = 12, B = 44;
  const values = new Map();

  function draw() {
    const W = Math.max(280, box.clientWidth || 720), H = Math.round(Math.min(330, W * .72));
    const from = view.last ? Math.max(0, iterations.findIndex((i) => i >= iterations.at(-1) - view.last)) : 0;
    const its = iterations.slice(from), shown = names.filter((n) => !view.hidden.has(n));
    const x0 = its[0], x1 = Math.max(view.last ? its.at(-1) : Math.max(goal || 0, its.at(-1)), x0 + 1);
    const usable = shown.flatMap((n) => series[n].slice(from).filter((v) => v !== null && (!log || v > 0)));
    let lo = Math.min(...usable), hi = Math.max(...usable);
    if (!usable.length) [lo, hi] = log ? [1e-6, 1] : [0, 1];
    if (log) { lo = Math.floor(Math.log10(lo)); hi = Math.ceil(Math.log10(hi)); if (hi === lo) hi++; }
    else { const pad = (hi - lo) * .08 || Math.abs(hi) * .05 || .1; lo -= pad; hi += pad; }
    const X = (i) => L + (i - x0) / (x1 - x0) * (W - L - R), Y = (v) => T + (hi - (log ? Math.log10(v) : v)) / (hi - lo) * (H - T - B);
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, "aria-hidden": "true" });
    const marks = log ? Array.from({ length: hi - lo + 1 }, (_, k) => lo + k).filter((_, k, a) => k % Math.ceil(a.length / 9) === 0).map((e) => [10 ** e, `1e${e}`]) : ticks(lo, hi, 6).map((v) => [v, tidy(v)]);
    for (const [v, text] of marks) svg.append(s("path", { class: "grid", d: `M${L} ${Y(v)}H${W - R}` }), s("text", { x: L - 8, y: Y(v) + 4, "text-anchor": "end" }, text));
    for (const i of ticks(x0, x1, W < 480 ? 3 : 6)) if (Number.isInteger(i)) svg.append(s("text", { x: X(i), y: H - B + 18, "text-anchor": i === x1 ? "end" : "middle" }, i.toLocaleString()));
    svg.append(s("text", { x: L, y: H - 5 }, "Iteration"));
    for (const n of shown) {
      let d = "", pen = "M";
      its.forEach((i, k) => { const v = series[n][from + k]; if (v === null || (log && v <= 0)) { pen = "M"; return; } d += `${pen}${X(i).toFixed(1)} ${Y(v).toFixed(1)}`; pen = "L"; });
      const c = names.indexOf(n);
      svg.append(s("path", { d, fill: "none", stroke: COLORS[c % COLORS.length], "stroke-width": 2, "stroke-dasharray": DASHES[c % DASHES.length] || null, "stroke-linejoin": "round" }));
    }
    const rule = s("path", { class: "rule", visibility: "hidden" }), label = s("text", { visibility: "hidden", y: T + 10, style: "font-weight:700;fill:var(--ink)" });
    svg.append(rule, label);
    const read = (k) => {
      const last = k === null ? its.length - 1 : k;
      for (const n of names) values.get(n).textContent = tidy(series[n][from + last]);
      for (const e of [rule, label]) e.setAttribute("visibility", k === null ? "hidden" : "visible");
      if (k === null) return;
      const x = X(its[k]);
      rule.setAttribute("d", `M${x} ${T}V${H - B}`);
      label.setAttribute("x", x > W - 150 ? x - 8 : x + 8);
      label.setAttribute("text-anchor", x > W - 150 ? "end" : "start");
      label.textContent = `Iteration ${its[k].toLocaleString()}`;
    };
    svg.addEventListener("pointermove", (e) => {
      const b = svg.getBoundingClientRect(), i = x0 + ((e.clientX - b.left) / b.width * W - L) / (W - L - R) * (x1 - x0);
      let a = 0, z = its.length - 1;
      while (z - a > 1) { const m = (a + z) >> 1; its[m] < i ? a = m : z = m; }
      read(Math.abs(its[a] - i) < Math.abs(its[z] - i) ? a : z);
    });
    svg.addEventListener("pointerleave", () => read(null));
    box.querySelector("svg")?.remove();
    box.append(svg);
    read(null);
  }

  const legend = h("div", { class: "legend", role: "group", "aria-label": "Lines to show, with their latest values" }, names.map((n, c) => {
    const value = h("b", {}); values.set(n, value);
    return h("label", { style: `--c:${COLORS[c % COLORS.length]}` }, h("input", { type: "checkbox", checked: !view.hidden.has(n), onchange: (e) => { e.target.checked ? view.hidden.delete(n) : view.hidden.add(n); draw(); } }), h("i", {}), h("span", {}, n), value);
  }));
  box.append(legend);
  draw();
  /** New data for the same lines: redraw them and leave everything else, focus included, alone. */
  box.update = (its, next, reach) => {
    if (Object.keys(next).join() !== names.join()) return false;
    iterations = its; series = next; goal = reach;
    draw();
    return true;
  };
  let wide = 0;
  new ResizeObserver(() => { if (box.clientWidth && box.clientWidth !== wide) { wide = box.clientWidth; draw(); } }).observe(box);
  return box;
}

/** Save the plot that is on screen as a PNG. */
export async function savePicture(box, name) {
  const svg = box.querySelector("svg").cloneNode(true), [, , w, tall] = svg.getAttribute("viewBox").split(" ").map(Number);
  const names = [...box.querySelectorAll(".legend label")].filter((l) => l.querySelector("input").checked);
  const per = Math.max(2, Math.floor((w - 56) / 130)), rows = Math.ceil(names.length / per);
  svg.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${tall + rows * 20 + 12}`);
  svg.setAttribute("width", w * 2); svg.setAttribute("height", (tall + rows * 20 + 12) * 2);
  svg.querySelectorAll("text").forEach((t) => t.setAttribute("style", "font:13px Arial,sans-serif;fill:#55524c"));
  svg.querySelectorAll(".grid").forEach((t) => t.setAttribute("stroke", "#e3e1db"));
  svg.querySelectorAll(".rule").forEach((t) => t.remove());
  svg.querySelectorAll("path[stroke^='var(']").forEach((p) => p.setAttribute("stroke", onPaper(p.getAttribute("stroke"))));
  names.forEach((l, i) => {
    const x = 56 + (i % per) * 130, y = tall + 14 + Math.floor(i / per) * 20;
    svg.append(s("path", { d: `M${x} ${y - 4}h18`, stroke: onPaper(l.style.getPropertyValue("--c")), "stroke-width": 3 }), s("text", { x: x + 24, y, style: "font:13px Arial,sans-serif;fill:#191919" }, l.querySelector("span").textContent));
  });
  svg.prepend(s("rect", { width: "100%", height: "100%", fill: "#fff" }));
  const image = new Image();
  image.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(svg));
  await image.decode();
  const canvas = h("canvas", { width: image.width, height: image.height });
  canvas.getContext("2d").drawImage(image, 0, 0);
  const url = URL.createObjectURL(await new Promise((done) => canvas.toBlob(done, "image/png")));
  h("a", { href: url, download: name.replace(/[<>:"/\\|?*]+/g, "-") + ".png" }).click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
