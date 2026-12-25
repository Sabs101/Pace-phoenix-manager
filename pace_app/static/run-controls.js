// Pure job-control helpers shared by the run dashboard and regression tests.
export const ACTIVE = ["queued", "starting", "meshing", "solving", "saving", "restarting"];
// A case view must never silently turn a case stop into a whole-run stop.
export function stopTarget(run, caseView) {
  if (caseView && run.cases.length > 1) return ACTIVE.includes(caseView.state) ? { case: caseView.case } : undefined;
  return run.cases.some(c => ACTIVE.includes(c.state)) ? { case: null } : undefined;
}
export function canRestart(run, c) {
  return ["failed","stopped"].includes(c.state) ||
    (c.state === "incomplete" && c.checkpoint && ["single","mesh","sweep","rbv"].includes(run.kind));
}
export function recoveryText(cases) {
  const available = cases.filter(c => c.checkpoint).length;
  if(cases.some(c=>c.state==="incomplete")) {
    return "The selected incomplete result is missing. Pace will verify its checkpoint and idle status before reopening the case; it will not overwrite an existing finished result. " +
      (available===cases.length ? "It will try to resume from the saved state." : "Other selected cases without a checkpoint start from the original simulation.");
  }
  if (!available) return "No usable save point was found. Starting again will begin from the original simulation.";
  if (available === cases.length) return "A saved simulation was found for each selected case. The launcher will try to resume from it; if it cannot be read, recovery may fail.";
  return `${available} of ${cases.length} selected cases have a saved simulation. Cases without one start from the beginning.`;
}
