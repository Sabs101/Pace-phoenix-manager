"""The PACE engine: job scripts, STAR-CCM+ macros and log parsing.

Moved out of app.py unchanged, so the new app and the original one build the same
scripts. The only edit is where the bundled RBV scripts are found (rbv_file).
"""
import math
import re
from functools import lru_cache
from pathlib import Path

import pandas as pd

RBV_DIR = Path(__file__).resolve().parent.parent / "rbv_scripts"

MESH_JAVA = r"""package macro;

import star.common.*;
import star.meshing.*;

public class mesh extends StarMacro {

  public void execute() {
    Simulation simulation_0 = getActiveSimulation();
    MeshPipelineController meshPipelineController_0 =
      simulation_0.get(MeshPipelineController.class);
    meshPipelineController_0.generateVolumeMesh();
  }
}
"""


SOLVER_CONTROLS_JAVA = r"""package macro;

import star.common.*;
import star.coupledflow.*;

public class SolverControls extends StarMacro {
  private static final double CFL = @@CFL@@;
  private static final boolean RAMP = @@RAMP@@;
  private static final int RAMP_ITERATIONS = @@RAMP_ITERS@@;

  public void execute() {
    Simulation sim = getActiveSimulation();
    try {
      CoupledImplicitSolver solver =
        (CoupledImplicitSolver) sim.getSolverManager().getSolver(CoupledImplicitSolver.class);
      CourantNumberController controller = solver.getCourantNumberController();

      if (RAMP) {
        controller.getCourantNumberControlOption().setSelected(
          CourantNumberControlOption.Type.LINEAR_RAMP_CFL);
        LinearRampCourantNumberControl control =
          (LinearRampCourantNumberControl) controller.getCourantNumberControl();
        control.setInitialRampValue(1.0);
        control.setStartIteration(1);
        control.setEndIteration(RAMP_ITERATIONS);
        control.getCFLQuantity().setValue(CFL);
        sim.println("SolverControls: LINEAR_RAMP_CFL selected; ramp 1.0 -> " + CFL
          + " over iterations 1-" + RAMP_ITERATIONS);
        sim.println("SolverControls: CFL target reads " + control.getCFLQuantity().getValue());
      } else {
        controller.getCourantNumberControlOption().setSelected(
          CourantNumberControlOption.Type.CONSTANT_CFL);
        ConstantCourantNumberControl control =
          (ConstantCourantNumberControl) controller.getCourantNumberControl();
        control.getCFLQuantity().setValue(CFL);
        sim.println("SolverControls: CONSTANT_CFL selected; CFL reads "
          + control.getCFLQuantity().getValue());
      }
    } catch (Throwable t) {
      sim.println("SolverControls: ERROR setting CFL control: " + t);
      throw new RuntimeException("SolverControls failed; stopping before solve.", t);
    }
  }
}"""


SAVE_PLOTS_JAVA = r"""package macro;

import java.util.*;
import java.io.File;
import star.common.*;

public class SavePlots extends StarMacro {

  // Plot names to save. "*" means: save every plot in the simulation.
  private static final String[] WANTED = { @@NAMES@@ };
  private static final int WIDTH = @@W@@;
  private static final int HEIGHT = @@H@@;

  public void execute() {
    Simulation simulation_0 = getActiveSimulation();

    List<StarPlot> plots = new ArrayList<StarPlot>();
    for (Object o : simulation_0.getPlotManager().getObjects()) {
      plots.add((StarPlot) o);
    }

    boolean all = false;
    for (String w : WANTED) {
      if (w.equals("*")) {
        all = true;
      }
    }

    Set<String> saved = new LinkedHashSet<String>();

    if (all) {
      for (StarPlot p : plots) {
        savePlot(simulation_0, p, saved);
      }
    } else {
      for (String want : WANTED) {
        boolean found = false;

        // 1) exact name (case-insensitive)
        for (StarPlot p : plots) {
          if (p.getPresentationName().equals(want)) {
            savePlot(simulation_0, p, saved);
            found = true;
          }
        }
        if (!found) {
          simulation_0.println("WARNING: no plot matching '" + want + "'. Plots in this simulation:");
          for (StarPlot p : plots) {
            simulation_0.println("    " + p.getPresentationName());
          }
        }
      }
    }

    simulation_0.println("SavePlots: saved " + saved.size() + " image(s) to " + System.getProperty("user.dir"));
  }

  private void savePlot(Simulation simulation_0, StarPlot p, Set<String> saved) {
    String name = p.getPresentationName();
    if (saved.contains(name)) {
      return;
    }
    String file = name.replaceAll("[^A-Za-z0-9_-]+", "_") + ".png";
    String path = new File(System.getProperty("user.dir"), file).getAbsolutePath();
    try {
      try {
        p.open();
      } catch (Exception ex) {
        // opening is optional in batch mode
      }
      p.encode(path, "png", WIDTH, HEIGHT);
      saved.add(name);
      simulation_0.println("Saved plot '" + name + "' -> " + path);

    } catch (Exception ex) {
      simulation_0.println("WARNING: could not save plot '" + name + "': " + ex);
    }
  }
}
"""


EXPORT_JAVA = r"""package macro;

import java.util.*;
import java.io.File;
import java.io.PrintWriter;

import star.common.*;
import star.base.neo.*;
import star.base.report.*;

public class ExportReportsParams extends StarMacro {

  public void execute() {
    export_reports();
    export_params();
  }

  private String outPath(String name) {
    return new File(System.getProperty("user.dir"), name).getAbsolutePath();
  }

  private void export_reports() {
    Simulation simulation_0 = getActiveSimulation();
    ReportManager report_manager = simulation_0.getReportManager();
    Vector<Report> report_vector = report_manager.getObjectsOf(Report.class);

    String path = outPath("reports.out");
    simulation_0.println("\nExporting report data to " + path + "\n");

    try (PrintWriter writer = new PrintWriter(path, "UTF-8")) {
      Set<String> wanted = new LinkedHashSet<String>(Arrays.asList(new String[] {@@REPORT_NAMES@@}));
      Set<String> found = new LinkedHashSet<String>();
      for (Report _report : report_vector) {
        String _name = _report.getPresentationName();
        if (!wanted.isEmpty() && !wanted.contains(_name)) continue;
        found.add(_name);
        try {
          double _value = _report.getReportMonitorValue();
          String _units = _report.getUnits().getPresentationName();
          writer.println(_name + ", " + String.valueOf(_value) + ", " + _units);
        } catch (Exception ex) {
          simulation_0.println("WARNING: could not export report '" + _name + "': " + ex);
          writer.println(_name + ", NaN, ERROR");
        }
      }
      for (String name : wanted) if (!found.contains(name)) {
        simulation_0.println("WARNING: no report named " + name);
        writer.println(name + ", NaN, MISSING");
      }
    } catch (Exception ex) {
      simulation_0.println("ERROR writing reports.out: " + ex);
    }
  }

  private void export_params() {
    Simulation simulation_0 = getActiveSimulation();
    Vector<ScalarGlobalParameter> scalar_param_vector =
      simulation_0.get(GlobalParameterManager.class).getObjectsOf(ScalarGlobalParameter.class);

    String path = outPath("params.out");
    simulation_0.println("\nExporting simulation parameters to " + path + "\n");

    try (PrintWriter writer = new PrintWriter(path, "UTF-8")) {
      for (ScalarGlobalParameter param : scalar_param_vector) {
        String _name = param.getPresentationName();
        try {
          double _value = param.getQuantity().getRawValue();
          String _units = param.getQuantity().getUnits().getPresentationName();
          writer.println(_name + ", " + String.valueOf(_value) + ", " + _units);
        } catch (Exception ex) {
          simulation_0.println("WARNING: could not evaluate parameter '" + _name + "': " + ex);
          writer.println(_name + ", NaN, ERROR");
        }
      }
    } catch (Exception ex) {
      simulation_0.println("ERROR writing params.out: " + ex);
    }
  }
}
"""


BETA_CONT_JAVA = r"""package macro;

import java.util.*;
import java.io.*;
import star.common.*;
import star.base.neo.*;
import star.base.report.*;

public class BetaContinuation extends StarMacro {

  private static final String   BETA_PARAM   = "@@BETA_PARAM@@";
  private static final double   BETA_END     = @@BETA_END@@;
  private static final double   D_BETA       = @@D_BETA@@;
  private static final int      CHUNK        = @@CHUNK@@;
  private static final int      WINDOW       = @@WINDOW@@;
  private static final int      MIN_ITERS    = @@MIN_ITERS@@;
  private static final int      MAX_ITERS    = @@MAX_ITERS@@;
  private static final double   REL_TOL      = @@REL_TOL@@;
  private static final double   ABS_TOL      = @@ABS_TOL@@;
  private static final boolean  STOP_ON_FAIL = @@STOP_ON_FAIL@@;
  private static final boolean  SAVE_CKPT    = @@SAVE_CKPT@@;
  private static final boolean  SAVE_EACH    = @@SAVE_EACH@@;
  private static final String   PREFIX       = "@@PREFIX@@";
  private static final String[] MONITORS     = { @@MONITORS@@ };
  private static final boolean FIXED = @@FIXED@@;
  private static final String[] PLOTS        = { @@PLOTS@@ };
  private static final int      IMG_W        = @@W@@;
  private static final int      IMG_H        = @@H@@;

  public void execute() {
    Simulation sim = getActiveSimulation();

    if (sim.getRegionManager().getObjects().isEmpty()) {
      throw new RuntimeException("BetaContinuation: sim has no regions (empty or wrong file). Aborting.");
    }

    ScalarGlobalParameter beta = (ScalarGlobalParameter)
      sim.get(GlobalParameterManager.class).getObject(BETA_PARAM);

    List<Report> mons = new ArrayList<Report>();
    List<String> names = new ArrayList<String>();
    Vector<Report> allReports = sim.getReportManager().getObjectsOf(Report.class);
    sim.println("BetaContinuation: reports found in this sim:");
    for (Report r : allReports) {
      sim.println("    " + r.getPresentationName());
    }
    if (MONITORS.length == 0) {
      for (Monitor m : sim.getMonitorManager().getObjects()) {
        if (m instanceof ReportMonitor) {
          Report r = ((ReportMonitor)m).getReport();
          if (r != null && !names.contains(r.getPresentationName())) {
            mons.add(r); names.add(r.getPresentationName());
            sim.println("BetaContinuation: auto-monitoring " + r.getPresentationName());
          }
        }
      }
    }
    for (String n : MONITORS) {
      Report match = null;
      for (Report r : allReports) {
        if (r.getPresentationName().equals(n)) { match = r; break; }
      }
      if (match != null && !names.contains(match.getPresentationName())) {
        mons.add(match);
        names.add(match.getPresentationName());
        sim.println("BetaContinuation: using report " + match.getPresentationName() + " for " + n);
      } else if (match == null) {
        throw new RuntimeException("BetaContinuation: WARNING no report named " + n);
      }
    }
    if (!FIXED && mons.isEmpty()) {
      throw new RuntimeException("BetaContinuation: no report monitors found. Create report monitors or select Fixed iterations.");
    }

    // value in the parameter display units (degrees), not the raw radians
    double beta0 = beta.getQuantity().getValue();
    int nSteps = (int) Math.round((BETA_END - beta0) / D_BETA);
    sim.println("BetaContinuation: start beta = " + beta0 + ", end = " + BETA_END
      + ", increment = " + D_BETA + " -> " + nSteps + " step(s)");
    if (nSteps <= 0) {
      sim.println("BetaContinuation: nothing to do (already at or past the final beta).");
      return;
    }

    File csv = new File(System.getProperty("user.dir"), "beta_results.csv");
    if (!csv.exists()) {
      writeRow(csv, names, beta0, "baseline", 0, values(mons));
    }

    for (int i = 1; i <= nSteps; i++) {
      double target = Math.round((beta0 + i * D_BETA) * 1e6) / 1e6;
      sim.println("BetaContinuation: ===== beta -> " + target + " (no re-initialization) =====");
      beta.getQuantity().setValue(target);

      List<double[]> hist = new ArrayList<double[]>();
      int used = 0;
      boolean converged = false, diverged = false;

      while (used < MAX_ITERS) {
        int batch = Math.min(CHUNK, MAX_ITERS-used);
        sim.getSimulationIterator().step(batch);
        used += batch;
        double[] v = values(mons);
        boolean bad = false;
        for (double x : v) {
          if (Double.isNaN(x) || Double.isInfinite(x)) bad = true;
        }
        if (bad) { diverged = true; break; }
        hist.add(v);
        if (!FIXED && used >= MIN_ITERS && hist.size() >= WINDOW && settled(hist, mons.size())) {
          converged = true;
          break;
        }
      }

      if (FIXED && !diverged && used >= MAX_ITERS) converged = true;
      String status = diverged ? "diverged" : (FIXED ? "fixed_iterations" : (converged ? "converged" : "not_converged"));
      writeRow(csv, names, target, status, used, values(mons));
      sim.println("BetaContinuation: beta " + target + " -> " + status + " after " + used + " iterations");

      if (diverged) {
        sim.println("BetaContinuation: DIVERGED. Stopping; last good checkpoint is untouched.");
        throw new RuntimeException("Sweep diverged");
      }

      String tag = String.format(Locale.US, "beta_%.2f", target);
      savePlots(sim, tag);

      if (converged) {
        if (SAVE_EACH) {
          sim.saveState(new File(System.getProperty("user.dir"), PREFIX + "_" + tag + ".sim").getAbsolutePath());
        }
        if (SAVE_CKPT) {
          checkpoint(sim);
        }
      } else if (STOP_ON_FAIL) {
        sim.println("BetaContinuation: not converged within " + MAX_ITERS + " iterations. Stopping.");
        throw new RuntimeException("Sweep did not converge");
      }
    }
    sim.println("BetaContinuation: finished.");
  }

  // ignore case, spaces and underscores so "Cl roll" matches "Cl_roll"
  private String norm(String s) {
    return s.toLowerCase().replaceAll("[^a-z0-9]", "");
  }

  private double[] values(List<Report> mons) {
    double[] v = new double[mons.size()];
    for (int j = 0; j < v.length; j++) {
      v[j] = mons.get(j).getReportMonitorValue();
    }
    return v;
  }

  // converged = every monitor has max-min over the last WINDOW checks within tolerance
  private boolean settled(List<double[]> hist, int nMon) {
    int n = hist.size();
    for (int j = 0; j < nMon; j++) {
      double mn = Double.MAX_VALUE, mx = -Double.MAX_VALUE, sum = 0;
      for (int k = n - WINDOW; k < n; k++) {
        double x = hist.get(k)[j];
        mn = Math.min(mn, x);
        mx = Math.max(mx, x);
        sum += x;
      }
      double mean = sum / WINDOW;
      if ((mx - mn) > Math.max(REL_TOL * Math.abs(mean), ABS_TOL)) return false;
    }
    return true;
  }

  private void writeRow(File csv, List<String> names, double beta, String status, int iters, double[] v) {
    boolean header = !csv.exists();
    try (PrintWriter w = new PrintWriter(new FileWriter(csv, true))) {
      if (header) {
        StringBuilder h = new StringBuilder("beta,status,iterations");
        for (String n : names) h.append(",").append(n);
        w.println(h.toString());
      }
      StringBuilder r = new StringBuilder();
      r.append(beta).append(",").append(status).append(",").append(iters);
      for (double x : v) r.append(",").append(x);
      w.println(r.toString());
    } catch (Exception ex) {
      getActiveSimulation().println("BetaContinuation: could not write beta_results.csv: " + ex);
    }
  }

  // save to a temp file, then rename over the checkpoint (atomic on the same filesystem),
  // so a killed job can never leave a 0-byte checkpoint
  private void checkpoint(Simulation sim) {
    File dir = new File(System.getProperty("user.dir"));
    File tmp = new File(dir, PREFIX + "_beta_tmp.sim");
    File fin = new File(dir, PREFIX + "_beta.sim");
    sim.saveState(tmp.getAbsolutePath());
    if (tmp.length() > 0 && tmp.renameTo(fin)) {
      sim.println("BetaContinuation: checkpoint saved -> " + fin.getAbsolutePath());
    } else {
      sim.println("BetaContinuation: WARNING checkpoint rename failed; temp file kept at " + tmp.getAbsolutePath());
    }
  }

  private void savePlots(Simulation sim, String tag) {
    List<StarPlot> plots = new ArrayList<StarPlot>();
    for (Object o : sim.getPlotManager().getObjects()) {
      plots.add((StarPlot) o);
    }
    Set<String> done = new LinkedHashSet<String>();
    for (String want : PLOTS) {
      if (want.equals("*")) {
        for (StarPlot p : plots) writePlot(sim, p, tag, done);
        continue;
      }
      boolean found = false;
      for (StarPlot p : plots) {
        if (p.getPresentationName().equals(want)) {
          writePlot(sim, p, tag, done);
          found = true;
        }
      }
      if (!found) {
        sim.println("BetaContinuation: WARNING no plot matching " + want + ". Plots in this sim:");
        for (StarPlot p : plots) {
          sim.println("    " + p.getPresentationName());
        }
      }
    }
    sim.println("BetaContinuation: saved " + done.size() + " plot image(s) for " + tag);
  }

  private void writePlot(Simulation sim, StarPlot p, String tag, Set<String> done) {
    String name = p.getPresentationName();
    if (done.contains(name)) return;
    String file = tag + "_" + name.replaceAll("[^A-Za-z0-9_-]+", "_") + ".png";
    String path = new File(System.getProperty("user.dir"), file).getAbsolutePath();
    try {
      try { p.open(); } catch (Exception ex) { }
      p.encode(path, "png", IMG_W, IMG_H);
      done.add(name);
    } catch (Exception ex) {
      sim.println("BetaContinuation: WARNING could not save plot " + name + ": " + ex);
    }
  }
}
"""


BETA_SBATCH_TEMPLATE = r"""#!/bin/bash
#SBATCH --job-name=@@JOB@@
#SBATCH --account=@@ACCOUNT@@
#SBATCH --nodes=@@NODES@@
#SBATCH --ntasks-per-node=@@NTASKS@@
#SBATCH --mem-per-cpu=12000M
#SBATCH --time=@@WALLTIME@@
#SBATCH --qos=@@QOS@@
#SBATCH --requeue
#SBATCH --signal=B:USR1@120
#SBATCH --mail-type=BEGIN,END,FAIL
#SBATCH --mail-user=@@EMAIL@@

# PACE_ATTEMPT_V1
echo "PACE_ATTEMPT job=${SLURM_JOB_ID:-unknown} restart=${SLURM_RESTART_COUNT:-0}"

ROOT=${SLURM_SUBMIT_DIR}
CASEDIR=${ROOT}/@@RESULTS@@/case_0
SIMFILE=@@PREFIX@@_beta.sim
BASESIMSRC="${ROOT}/@@BASESIM@@"
MACROFILE=${ROOT}/BetaContinuation.java

echo "Running on host $(hostname)"
echo "Nodes: ${SLURM_JOB_NODELIST}"
mkdir -p "${CASEDIR}" || exit 1
exec 9>"${CASEDIR}/.continuation.lock"
flock -n 9 || { echo "Case already locked"; exit 1; }
RC=${SLURM_RESTART_COUNT:-0}
MAX_RESTARTS=10
TASK_ID=${SLURM_JOB_ID}
if [ -n "${SLURM_ARRAY_JOB_ID:-}" ]; then
  TASK_ID=${SLURM_ARRAY_JOB_ID}_${SLURM_ARRAY_TASK_ID}
fi
RUN_MARKER="$(dirname "${MACROFILE}")/submitted.flag"
stopped() {
  [ -e "${ROOT}/.pace_stop_${TASK_ID}" ] ||
  [ -e "${ROOT}/.pace_stop_${SLURM_JOB_ID}" ] ||
  { [ -n "${SLURM_ARRAY_JOB_ID:-}" ] && [ -e "${ROOT}/.pace_stop_${SLURM_ARRAY_JOB_ID}" ]; } ||
  { [ -e "${ROOT}/.pace_stop_all" ] && [ "${ROOT}/.pace_stop_all" -nt "${RUN_MARKER}" ]; }
}
request_requeue() {
  trap '' USR1 TERM
  if stopped; then echo "Cancellation requested; not requeuing"; exit 1; fi
  if [ "${RC}" -ge "${MAX_RESTARTS}" ]; then echo "Restart limit reached"; exit 1; fi
  echo "Requesting SLURM requeue of ${TASK_ID} from last checkpoint"
  if scontrol requeue "${TASK_ID}"; then exit 0; fi
  echo "ERROR: SLURM rejected requeue"; exit 1
}
if stopped; then exit 1; fi
if [ "${RC}" -gt "${MAX_RESTARTS}" ]; then exit 1; fi
if [ "${RC}" -gt 0 ] && [ -f "${CASEDIR}/sweep_finished.flag" ]; then exit 0; fi
trap request_requeue USR1 TERM

# Resume from the checkpoint if one exists, otherwise start from the converged base sim
if [ -s "${CASEDIR}/${SIMFILE}" ] && { [ "@@FORCE@@" != "1" ] || [ "${RC}" -gt 0 ]; }; then
  echo "RESUMING from existing checkpoint ${CASEDIR}/${SIMFILE}"
else
  if [ ! -s "${BASESIMSRC}" ]; then
    echo "CRITICAL ERROR: base sim ${BASESIMSRC} missing or empty!"; exit 1
  fi
  BASE_BYTES=$(stat -c%s "${BASESIMSRC}")
  if [ "${BASE_BYTES}" -lt 10000000 ]; then
    echo "CRITICAL ERROR: base sim is only ${BASE_BYTES} bytes - it has no mesh/solution. Aborting."; exit 1
  fi
  echo "Copying base simulation -> ${CASEDIR}/${SIMFILE}"
  rm -f "${CASEDIR}/sweep_finished.flag"
  cp "${BASESIMSRC}" "${CASEDIR}/${SIMFILE}.copying" && mv -f "${CASEDIR}/${SIMFILE}.copying" "${CASEDIR}/${SIMFILE}" || { echo "Could not copy base sim"; exit 1; }
fi

module load @@MODULE@@

cd "${CASEDIR}"
echo "Working directory: $(pwd)"

# ------------- Run with automatic recovery from node / MPI crashes ------------- #
# The macro only saves a checkpoint after a beta has converged, so a crash costs at most the beta
# that was running. Each retry reloads the checkpoint and carries on from the last converged beta.
EXPECT_NP=$(( @@NODES@@ * @@NTASKS@@ ))
MAX_TRIES=3
TRY=1
FINISHED=0
CRASHED=0

# PACE_SHARED_MACHINEFILE_V1
# Keep the hostname list on shared scratch, not a compute node's local /tmp.
pace_make_machinefile() {
  # PACE_SLURM_MEMORY_V1
  # CPU jobs request --mem-per-cpu. A nested sbatch can inherit a watcher's
  # per-node memory variable; keep the allocated CPU setting, not the stale one.
  # If Slurm supplied only a per-node allocation, retain it. Never change SBATCH
  # requests or the actual allocation.
  if [ -n "${SLURM_MEM_PER_CPU:-}" ]; then
    unset SLURM_MEM_PER_NODE SLURM_MEM_PER_GPU
  else
    unset SLURM_MEM_PER_CPU SLURM_MEM_PER_GPU
  fi
  local expected="${SLURM_NTASKS:-}" 
  if ! [[ "$expected" =~ ^[1-9][0-9]*$ ]]; then
    echo "ERROR: invalid SLURM_NTASKS; cannot build machinefile" >&2
    return 1
  fi
  MACHINEFILE=$(mktemp "$(pwd -P)/.pace_machinefile.${SLURM_JOB_ID}.${SLURM_RESTART_COUNT:-0}.XXXXXX") || {
    echo "ERROR: cannot create shared machinefile in the case directory" >&2; return 1;
  }
  if ! (set -o pipefail; timeout 120 srun --ntasks="$expected" -l /bin/hostname |
       LC_ALL=C sort -n | awk -v expected="$expected" '
         NF != 2 || $1 != (NR-1) ":" || $2 !~ /^[A-Za-z0-9_.-]+$/ { bad=1 }
         { print $2 }
         END { if (bad || NR != expected) exit 1 }
       ' > "$MACHINEFILE"); then
    echo "ERROR: machinefile generation failed; expected $expected Slurm ranks" >&2
    rm -f -- "$MACHINEFILE"
    return 1
  fi
  NP=$(wc -l < "$MACHINEFILE")
  echo "Shared machinefile: $MACHINEFILE ($NP ranks)"
}
pace_cleanup_machinefile() { [ -z "${MACHINEFILE:-}" ] || rm -f -- "$MACHINEFILE"; }
trap pace_cleanup_machinefile EXIT

while [ "${TRY}" -le "${MAX_TRIES}" ]; do
  echo "=== STAR-CCM+ attempt ${TRY} of ${MAX_TRIES} (restart ${RC}) at $(date) ==="

  if ! pace_make_machinefile; then
    CRASHED=1
    break
  fi
  if [ "${NP}" -ne "${EXPECT_NP}" ]; then
    echo "Only ${NP} of ${EXPECT_NP} cores answered - a node may be down."
    CRASHED=1
    pace_cleanup_machinefile
    break
  fi

  # a half-written temp checkpoint from a killed run is never used, remove it
  rm -f "${CASEDIR}/@@PREFIX@@_beta_tmp.sim"

  LOG=starccm_${SLURM_JOB_ID}_r${RC}_try${TRY}.log
  starccm+ -licpath 27100@ugslic2.ecs.gatech.edu -machinefile "${MACHINEFILE}" -np "${NP}" -batch "${MACROFILE}" "${CASEDIR}/${SIMFILE}" > "${LOG}" 2>&1 &
  SOLVER_PID=$!
  wait "${SOLVER_PID}"
  pace_cleanup_machinefile

  if grep -q "BetaContinuation: finished\|BetaContinuation: nothing to do" ${LOG}; then
    FINISHED=1
    touch sweep_finished.flag
    break
  fi

  if grep -q "Server process exited with code : [1-9]\|lost communication\|Connection reset" ${LOG}; then
    echo "Run crashed (node or MPI failure). Reloading the last checkpoint in 60 s."
    CRASHED=1
    TRY=$((TRY + 1))
    sleep 60
  else
    echo "Macro stopped without finishing and without an MPI crash - see ${LOG}. Not retrying."
    CRASHED=0
    break
  fi
done

if [ "${FINISHED}" -ne 1 ] && [ "${CRASHED}" -eq 1 ]; then
  echo "Giving this allocation up and asking SLURM for a fresh set of nodes (requeue)."
  request_requeue
fi
[ "${FINISHED}" -eq 1 ]
"""


RBV_MACROS = ["mainScript.java", "run.java", "mesh.java", "UpdateParamsaoasweep.java",
              "ExportReportsParams.java", "hardcopyPlots.java"]


def clean_folder_name(s):
    """Safe single folder name: letters, digits, _ . - only."""
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", (s or "").strip()).strip(".")
    return s or "Results"


def rbv_file(name):
    return (RBV_DIR / name).read_text(encoding="utf-8")


def rbv_default_stages():
    """(alpha, iterations, qcr) per stage, read from the bundled run.java."""
    src = rbv_file("run.java")
    def arr(name):
        return [x.strip() for x in re.search(name + r"\s*=\s*\{([^}]*)\}", src).group(1).split(",")]
    return list(zip([float(a) for a in arr("STAGE_ALPHA")], [int(i) for i in arr("STAGE_ITERS")],
                    [q == "true" for q in arr("STAGE_QCR")]))


def build_rbv_run(stages, parameter="alpha", switch_model=True):
    """run.java with the stage schedule replaced by the one chosen in the app."""
    src = rbv_file("run.java")
    src = src.replace('ALPHA_PARAM = "alpha";', 'ALPHA_PARAM = "' + java_str(parameter) + '";', 1)
    src = src.replace("SWITCH_MODEL = true;", "SWITCH_MODEL = " + ("true" if switch_model else "false") + ";", 1)
    vals = {"STAGE_ALPHA": ", ".join(repr(float(a)) for a, _, _ in stages),
            "STAGE_ITERS": ", ".join(str(int(i)) for _, i, _ in stages),
            "STAGE_QCR": ", ".join("true" if q else "false" for _, _, q in stages)}
    for name, v in vals.items():
        src, n = re.subn(r"(" + name + r"\s*=\s*\{)[^}]*(\})", lambda m: m.group(1) + v + m.group(2), src, count=1)
        if n != 1:
            raise ValueError(f"run.java: could not find {name}")
    return src


def build_rbv_main(solver_controls=False):
    """Akash's mainScript.java. With solver_controls, it plays SolverControls.java (the CFL chosen
    in the app) once, after meshing and before the staged run. A resumed case skips it: the
    autosave already holds the setting."""
    src = rbv_file("mainScript.java")
    if not solver_controls:
        return src
    old = '      play("mesh.java");\n    }\n'
    if src.count(old) != 1:
        raise ValueError("mainScript.java: could not find where the mesh is built")
    return src.replace(old, '      play("mesh.java");\n      play("SolverControls.java");   // the CFL chosen in the Pace app\n    }\n')


def build_rbv_sbatch(job, account, nodes, ntasks, mem, walltime, qos, array, email, module):
    """Akash's SLURM script with the sidebar settings, and cases directly in <folder>/case_N."""
    sets = {"job-name": job, "account": account, "nodes": nodes, "ntasks-per-node": ntasks,
            "mem-per-cpu": f"{int(mem)}M", "time": walltime, "qos": qos, "array": array,
            "output": "case_%a/slurm-%A_%a.out", "mail-user": email}
    out = re.sub(r"^#SBATCH --([a-z-]+)=.*$",
                 lambda m: f"#SBATCH --{m.group(1)}={sets[m.group(1)]}" if m.group(1) in sets else m.group(0),
                 rbv_file("slurmSubmitJob_aoasweep.sh"), flags=re.M)
    out = out.replace("${SLURM_SUBMIT_DIR}/Results/case_", "${SLURM_SUBMIT_DIR}/case_")
    out = re.sub(r"^module load starccmplus/\S+", "module load " + module, out, flags=re.M)
    out = out.replace("\r\n", "\n")
    # Native requeue is preferred; a separate dependent recovery job handles
    # terminal PREEMPTED/TIMEOUT states even if the solver shell was killed.
    out = re.sub(r"^#SBATCH --mail-type=.*$", "#SBATCH --mail-type=BEGIN,END,FAIL,ARRAY_TASKS", out, flags=re.M)
    return out


CLEAN_SUBMIT_ENV = """# PACE_CLEAN_SUBMIT_V1
# A dependent watcher has its own memory allocation. Never export it into
# another allocation. Respect the next job's own SBATCH directives.
unset SLURM_MEM_PER_CPU SLURM_MEM_PER_GPU SLURM_MEM_PER_NODE
unset SBATCH_MEM SBATCH_MEM_PER_CPU SBATCH_MEM_PER_GPU SBATCH_MEM_PER_NODE"""


def build_rbv_recovery_script():
    return r'''#!/bin/bash
set -eu
cd "$SLURM_SUBMIT_DIR"
parent=$1
case_id=$2
case_dir="case_$case_id"
exec 9>"$case_dir/.pace_recovery.lock"
flock -n 9 || exit 0
for attempt in $(seq 1 12); do
  state=$(sacct -X -n -P -j "$parent" -o JobID,State | awk -F'|' -v id="$parent" '$1==id {print $2; exit}')
  state=${state%% *}; state=${state%+}
  case "$state" in PREEMPTED|TIMEOUT|NODE_FAIL|COMPLETED|FAILED|CANCELLED|OUT_OF_MEMORY) break;; esac
  sleep 10
done
case "$state" in PREEMPTED|TIMEOUT|NODE_FAIL) ;; *) echo "No recovery for $parent: $state"; exit 0;; esac
[ ! -f "$case_dir/case_finished.flag" ] || exit 0
for d in "$PWD" "$(dirname "$PWD")"; do
  for id in "$parent" "${parent%%_*}"; do
    [ ! -e "$d/.pace_stop_$id" ] || exit 0
  done
  if [ -e "$d/.pace_stop_all" ] && [ "$d/.pace_stop_all" -nt "$case_dir/.pace_recovery_start" ]; then exit 0; fi
done
n=$(cat "$case_dir/resubmit_count" 2>/dev/null || echo 0)
[[ "$n" =~ ^[0-9]+$ ]] || exit 1
[ "$n" -lt 10 ] || { echo "Retry limit reached"; exit 0; }
# Require a nonempty autosave rather than silently remeshing.
find "$case_dir" -maxdepth 1 -name '*@*.sim' -type f -size +0c -print -quit | grep -q . || { echo "No usable autosave; manual recovery required"; exit 0; }
# Refuse to submit if a solver task for this case is already active.
queue=$(squeue -h -r -u "$USER" -o '%i|%Z|%j') || exit 1
if printf '%s\n' "$queue" | awk -F'|' -v d="$PWD" -v c="$case_id" '$2==d && $3!="pace-rbv-recovery" && $1 ~ ("_" c "$") {found=1} END {exit !found}'; then exit 0; fi
@@CLEAN_SUBMIT_ENV@@
new=$(sbatch --parsable --array="$case_id" rbv_run.sbatch)
new=${new%%;*}
printf '%s\n' "$((n+1))" > "$case_dir/resubmit_count"
echo "Recovery $((n+1))/10: $parent -> ${new}_$case_id"
# Register next independent watcher before leaving this allocation.
sbatch --dependency="afterany:${new}_$case_id" --array="$case_id" rbv_recovery.sbatch "${new}_$case_id" "$case_id"
'''.replace("@@CLEAN_SUBMIT_ENV@@", CLEAN_SUBMIT_ENV)


def parse_array_range(spec):
    """'0-53%4' / '0,3,5-7' -> sorted list of case indices."""
    core = spec.split("%")[0].strip()
    idx = set()
    for part in core.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            a, b = int(a), int(b)
            if b < a:
                raise ValueError("range end is smaller than start")
            idx.update(range(a, b + 1))
        else:
            idx.add(int(part))
    if not idx:
        raise ValueError("empty array range")
    return sorted(idx)


def patch_hardcopy(src):
    """Fix hardcopyPlots.java: images go to the case folder + duplicate variable compile error."""
    src = src.replace("\r\n", "\n")
    notes = []

    # 1) write images into the working (case) directory instead of the macro's folder
    src, n = re.subn(r'resolvePath\("\./([^"]+)"\)', r'outPath("\1")', src)
    notes.append(f"{n} image path(s) redirected to the case folder")

    # 2) 'variable currentView_2 is already defined' -> rename the 2nd declaration and later uses
    marker = "CurrentView currentView_2"
    first = src.find(marker)
    second = src.find(marker, first + 1) if first != -1 else -1
    if second != -1:
        src = src[:second] + src[second:].replace("currentView_2", "currentView_3")
        notes.append("duplicate variable currentView_2 renamed to currentView_3")

    # 3) helper method
    if "String outPath(" not in src:
        helper = ('\n  private String outPath(String name) {\n'
                  '    return new java.io.File(System.getProperty("user.dir"), name).getAbsolutePath();\n'
                  '  }\n')
        src, k = re.subn(r'(public class hardcopyPlots extends StarMacro \{)',
                         lambda m: m.group(1) + helper, src, count=1)
        if k:
            notes.append("outPath() helper added")
    return src, notes


def parse_names(raw):
    return list(dict.fromkeys(x.strip() for x in raw.splitlines() if x.strip()))


def build_export_reports(names):
    return EXPORT_JAVA.replace("@@REPORT_NAMES@@", ", ".join('"' + java_str(n) + '"' for n in names))


def java_str(s):
    """Escape a Python string for use inside a Java string literal."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def build_solver_controls(cfl, ramp=True, ramp_iters=200):
    return (SOLVER_CONTROLS_JAVA.replace("@@CFL@@", repr(float(cfl)))
            .replace("@@RAMP@@", "true" if ramp else "false")
            .replace("@@RAMP_ITERS@@", str(int(ramp_iters))))


def build_save_plots(names, width, height):
    quoted = ", ".join(f'"{java_str(n)}"' for n in names)
    return (SAVE_PLOTS_JAVA.replace("@@NAMES@@", quoted)
            .replace("@@W@@", str(int(width)))
            .replace("@@H@@", str(int(height))))


def build_beta_continuation(param, beta_end, d_beta, monitors, chunk, window, min_iters, max_iters,
                            rel_tol, abs_tol, stop_on_fail, save_ckpt, save_each, plots, w, h, prefix, outer=None, fixed=False, start=None, cfl_mode="Simulation settings", cfl_limit=100.0):
    q = lambda names: ", ".join(f'"{java_str(n)}"' for n in names)
    jb = lambda b: "true" if b else "false"
    vals = {
        "BETA_PARAM": java_str(param), "BETA_END": repr(float(beta_end)), "D_BETA": repr(float(d_beta)),
        "CHUNK": int(chunk), "WINDOW": int(window), "MIN_ITERS": int(min_iters), "MAX_ITERS": int(max_iters),
        "REL_TOL": repr(float(rel_tol)), "ABS_TOL": repr(float(abs_tol)),
        "STOP_ON_FAIL": jb(stop_on_fail), "SAVE_CKPT": jb(save_ckpt), "SAVE_EACH": jb(save_each),
        "PREFIX": java_str(prefix), "FIXED": jb(fixed), "MONITORS": q(monitors), "PLOTS": q(plots),
        "W": int(w), "H": int(h),
    }
    out = BETA_CONT_JAVA
    for k, v in vals.items():
        out = out.replace(f"@@{k}@@", str(v))
    if outer is not None:
        name, a0, a1, da, b0 = outer
        def axis(lo, hi, step):
            if not all(math.isfinite(x) for x in (lo, hi, step)) or step <= 0 or hi < lo:
                raise ValueError("Sweep ranges must be increasing with positive increments.")
            n = round((hi-lo)/step)
            if n > 1000 or not math.isclose(lo+n*step, hi, abs_tol=1e-7):
                raise ValueError("Sweep range must contain at most 1001 evenly spaced points.")
            return [round(lo+i*step, 8) for i in range(n+1)]
        if not name.strip() or name == param:
            raise ValueError("Choose two distinct global parameters.")
        aa, bb = axis(a0,a1,da), axis(b0,beta_end,d_beta)
        if len(aa)*len(bb)>10000:
            raise ValueError("Maximum 10000 operating points.")
        rows = ",".join(str(a) for a in aa)
        start = out.index("    // value in the parameter display units")
        end = out.index("      List<double[]> hist", start)
        out = out[:start] + r'''    ScalarGlobalParameter outer = (ScalarGlobalParameter)
      sim.get(GlobalParameterManager.class).getObject("@@OUTER@@");
    double[] outerValues = { @@VALUES@@ };
    int task = Integer.parseInt(System.getenv("SLURM_ARRAY_TASK_ID"));
    double alpha = outerValues[task];
    double[] targets = { @@TARGETS@@ };
    File csv = new File(System.getProperty("user.dir"), "beta_results.csv");
    File ready = new File(System.getProperty("user.dir"), "baseline_ready");
    int current = -1;
    if (ready.exists()) {
      if (Math.abs(outer.getQuantity().getValue()-alpha)>1e-7)
        throw new RuntimeException("Checkpoint outer parameter mismatch");
      for (int k=0;k<targets.length;k++)
        if (Math.abs(beta.getQuantity().getValue()-targets[k])<1e-7) current=k;
      if (current<0) throw new RuntimeException("Checkpoint inner parameter mismatch");
    }
    outer.getQuantity().setValue(alpha);
    for (int i=current+1; i<targets.length; i++) {
      double target=targets[i];
      beta.getQuantity().setValue(target);
      sim.println("Nested sweep: outer="+alpha+", inner="+target);
'''.replace("@@OUTER@@",java_str(name)).replace("@@VALUES@@",rows).replace("@@TARGETS@@", ",".join(map(str,bb))) + out[end:]
        out = out.replace('writeRow(csv, names, target, status, used, values(mons));','writeRow(csv, names, alpha, target, status, used, values(mons));')
        out = out.replace('double beta, String status','double alpha, double beta, String status')
        out = out.replace('"beta,status,iterations"','"outer,beta,status,iterations"').replace('r.append(beta)', 'r.append(alpha).append(",").append(beta)')
        out = out.replace('"beta_%.2f", target','"outer_%.8f_beta_%.8f", alpha, target')
        out = out.replace('sim.getSimulationIterator().step(CHUNK);\n        used += CHUNK;', 'int batch = Math.min(CHUNK, MAX_ITERS-used);\n        sim.getSimulationIterator().step(batch);\n        used += batch;')
        out = out.replace('          checkpoint(sim);','          checkpoint(sim);\n          try { ready.createNewFile(); } catch (IOException ex) { throw new RuntimeException(ex); }')
        out = out.replace('sim.println("BetaContinuation: WARNING checkpoint rename failed; temp file kept at " + tmp.getAbsolutePath());','throw new RuntimeException("Checkpoint rename failed: " + tmp.getAbsolutePath());')
    if outer is None and start is not None:
        if d_beta <= 0 or beta_end < start or not math.isclose(start+round((beta_end-start)/d_beta)*d_beta,beta_end,abs_tol=1e-7):
            raise ValueError("Start/end must align with a positive increment.")
        out = out.replace('    int nSteps =', '    if (beta0 > BETA_END + 1e-7 || beta0 < '+repr(float(start))+' - 1e-7) throw new RuntimeException("Checkpoint outside requested range");\n    int nSteps =',1)
        a = out.index("    // value in the parameter display units")
        b = out.index("      List<double[]> hist",a)
        targets = [round(start+i*d_beta,8) for i in range(round((beta_end-start)/d_beta)+1)]
        if len(targets)>1001: raise ValueError("Maximum 1001 points.")
        out = out[:a] + r'''    double[] targets = { @@TARGETS@@ };
    File csv = new File(System.getProperty("user.dir"), "beta_results.csv");
    File ready = new File(System.getProperty("user.dir"), "baseline_ready");
    int current = -1;
    if (ready.exists()) {
      for (int k=0;k<targets.length;k++) if (Math.abs(beta.getQuantity().getValue()-targets[k])<1e-7) current=k;
      if (current<0) throw new RuntimeException("Checkpoint beta not on requested grid");
    } else if (csv.exists()) { throw new RuntimeException("Legacy single sweep: resume with Specify starting beta disabled"); }
    for (int i=current+1;i<targets.length;i++) {
      double target=targets[i];
      beta.getQuantity().setValue(target);
'''.replace("@@TARGETS@@", ",".join(map(str,targets))) + out[b:]
        out = out.replace('          checkpoint(sim);','          checkpoint(sim);\n          try { ready.createNewFile(); } catch (IOException ex) { throw new RuntimeException(ex); }')
        out = out.replace('sim.println("BetaContinuation: WARNING checkpoint rename failed; temp file kept at " + tmp.getAbsolutePath());','throw new RuntimeException("Checkpoint rename failed");')
    if cfl_mode != "Simulation settings":
        code = r'''      star.coupledflow.CoupledImplicitSolver solver = (star.coupledflow.CoupledImplicitSolver) sim.getSolverManager().getSolver(star.coupledflow.CoupledImplicitSolver.class);
      star.coupledflow.CourantNumberController controller = solver.getCourantNumberController();
'''
        if cfl_mode == "Fixed CFL":
            code += r'''      controller.getCourantNumberControlOption().setSelected(star.coupledflow.CourantNumberControlOption.Type.CONSTANT_CFL);
      star.coupledflow.ConstantCourantNumberControl fixedControl = (star.coupledflow.ConstantCourantNumberControl)controller.getCourantNumberControl();
      fixedControl.getCFLQuantity().setValue(@@LIMIT@@);
      double actualCfl = fixedControl.getCFLQuantity().getValue();
      if (Math.abs(actualCfl-@@LIMIT@@)>1e-8 || !Double.isFinite(actualCfl)) throw new RuntimeException("Fixed CFL readback mismatch: " + actualCfl);
      sim.println("Verified fixed CFL: " + actualCfl);
'''
        else:
            code += r'''      try {
        Object control = controller.getCourantNumberControl();
        sim.println("CFL control class: " + control.getClass().getName());
        if (!control.getClass().getSimpleName().toLowerCase(Locale.US).contains("automatic")) throw new RuntimeException("Checkpoint must use Automatic CFL");
        boolean applied = false;
        for (java.lang.reflect.Method getter : control.getClass().getMethods()) {
          String n = getter.getName().toLowerCase(Locale.US);
          if (getter.getParameterCount()!=0 || !n.startsWith("get") || !(n.contains("max") && (n.contains("cfl") || n.contains("courant")))) continue;
          sim.println("CFL candidate: " + getter.toGenericString());
          try {
            Object q = getter.invoke(control);
            if (q instanceof Number) {
              java.lang.reflect.Method setter = control.getClass().getMethod("set"+getter.getName().substring(3), double.class);
              setter.invoke(control, @@LIMIT@@);
              q = getter.invoke(control);
            } else {
              q.getClass().getMethod("setValue", double.class).invoke(q, @@LIMIT@@);
              q = q.getClass().getMethod("getValue").invoke(q);
            }
            if (!(q instanceof Number) || !Double.isFinite(((Number)q).doubleValue()) || Math.abs(((Number)q).doubleValue()-@@LIMIT@@)>1e-8) throw new RuntimeException("CFL readback mismatch: " + q);
            sim.println("Verified automatic maximum CFL: " + q);
            applied=true; break;
          } catch (Exception candidateError) { sim.println("CFL candidate failed: " + candidateError); }
        }
        if (!applied) {
          for (java.lang.reflect.Method m : control.getClass().getMethods()) {
            String n=m.getName().toLowerCase(Locale.US);
            if (n.contains("cfl") || n.contains("courant") || n.contains("max")) sim.println("CFL API: " + m.toGenericString());
          }
          throw new RuntimeException("Automatic maximum CFL not verified; use Fixed CFL or recorded STAR macro");
        }
      } catch (Exception ex) {
        sim.println("CFL override failed: " + ex);
        for (Throwable cause=ex.getCause(); cause!=null; cause=cause.getCause()) sim.println("CFL cause: " + cause);
        throw new RuntimeException("CFL override failed", ex);
      }
'''
        out = out.replace('      List<double[]> hist',code.replace('@@LIMIT@@',repr(float(cfl_limit)))+'      sim.println("Continuation CFL override: '+str(float(cfl_limit))+'");\n      List<double[]> hist',1)
    out = out.replace('sim.println("BetaContinuation: WARNING checkpoint rename failed; temp file kept at " + tmp.getAbsolutePath());', 'throw new RuntimeException("Checkpoint rename failed");')
    return out


def build_sbatch(cfg, template=None):
    out = template or SBATCH_TEMPLATE
    for k, v in cfg.items():
        out = out.replace(f"@@{k}@@", str(v))
    return out


def parse_reports(text):
    out = {}
    for line in text.splitlines():
        parts = [p.strip() for p in line.rsplit(",", 2)]
        if len(parts) == 3:
            try:
                value = float(parts[1])
                # JSON cannot represent NaN or infinity. The results screen already
                # displays None as "Not available" without hiding the other reports.
                out[parts[0]] = value if math.isfinite(value) else None
            except ValueError:
                out[parts[0]] = None
    return out


RESIDUAL_PARSER_VERSION = 4


def residual_header_columns(header, row):
    """Infer arbitrary names from STAR's right-aligned numeric field ends."""
    h = header.expandtabs(8)
    r = row.expandtabs(8)
    fields = list(re.finditer(r"\S+", r))
    words = list(re.finditer(r"\S+", h))
    if not fields or not words or words[0].group() != "Iteration":
        return None
    ends = [m.end() for m in fields]
    word_ends = {m.end() for m in words}
    if ends[0] == words[0].end() and ends[-1] == words[-1].end() and all(e in word_ends for e in ends):
        names = [h[x:y].strip() for x, y in zip(ends, ends[1:])]
    else:
        # Some log exporters collapse padding but retain explicit field gaps.
        names = re.split(r"\s{2,}", h.strip())[1:]
        if len(names) != len(fields) - 1:
            return None
    if len(names) != len(fields)-1 or any(not n for n in names) or len(set(names)) != len(names):
        return None
    return names


def parse_residual_log(text):
    """Infer schema from each table and reject unresolved column layouts."""
    header = None
    cols = None
    rows = {}
    unresolved = set()
    for line in text.splitlines():
        toks = line.split()
        if not toks:
            continue
        if toks[0] == "Iteration":
            if len(toks) > 1:
                try:
                    float(toks[1])
                except ValueError:
                    header, cols = line, None
            continue
        if not header or not toks[0].isdigit():
            continue
        try:
            nums = [float(v) for v in toks[1:]]
        except ValueError:
            continue
        if cols is None:
            cols = residual_header_columns(header, line)
        if not cols or len(nums) != len(cols):
            unresolved.add(header.strip())
            continue
        rows.setdefault(int(toks[0]), {}).update(zip(cols, nums))
    df = pd.DataFrame.from_dict(rows, orient="index").sort_index()
    df.index.name = "Iteration"
    df.attrs["unresolved_headers"] = sorted(unresolved)
    return df


def update_residual_cache(sftp, path, attr, previous):
    """Read only appended complete lines; reset on replacement/truncation."""
    size, mtime = attr.st_size, attr.st_mtime
    same = (previous and previous.get("path") == path
            and previous.get("parser_version") == RESIDUAL_PARSER_VERSION)
    if same and size == previous["size"] and mtime == previous["mtime"]:
        return previous
    append = same and size > previous["size"] and mtime >= previous["mtime"]
    with sftp.open(path, "rb") as f:
        if append:
            anchor = previous["anchor"]
            f.seek(previous["size"] - len(anchor))
            append = f.read(len(anchor)) == anchor
        start = previous["size"] if append else 0
        chunks = []
        for offset in range(start, size, 1024 * 1024):
            count = min(1024 * 1024, size - offset)
            chunk = b"".join(f.readv([(offset, count)], max_concurrent_prefetch_requests=32))
            if len(chunk) != count:
                raise IOError("Log changed while reading; refresh again")
            chunks.append(chunk)
        raw = b"".join(chunks)
        f.seek(max(0, size - 128))
        anchor = f.read(min(size, 128))
    if append:
        data = previous["partial"] + raw
        header = previous["header"]
        old_df = previous["df"]
        tail = previous["tail"]
    else:
        data = raw
        header, old_df, tail = "", None, ""
    complete, sep, partial = data.rpartition(b"\n")
    if not sep:
        partial, complete = data, b""
    text = complete.decode("utf-8", errors="replace")
    parsed = parse_residual_log(header + "\n" + text)
    for line in text.splitlines():
        tokens = line.split()
        if tokens and tokens[0] == "Iteration" and len(tokens) > 1:
            try:
                float(tokens[1])
            except ValueError:
                header = line
    unresolved = set(parsed.attrs.get("unresolved_headers", []))
    if append:
        unresolved.update(previous.get("unresolved_headers", []))
    if old_df is not None:
        if parsed.empty:
            parsed = old_df
        else:
            if old_df.empty or parsed.index[0] > old_df.index[-1]:
                parsed = pd.concat([old_df, parsed])
            else:
                parsed = pd.concat([old_df, parsed])
                parsed = parsed.groupby(level=0, sort=True).last()
    return dict(path=path, size=size, mtime=mtime, anchor=anchor, partial=partial,
                parser_version=RESIDUAL_PARSER_VERSION,
                header=header, df=parsed, unresolved_headers=sorted(unresolved), tail="\n".join((tail + "\n" + text).splitlines()[-25:]))


def update_case_history(sftp, cpath, logs, previous):
    """Merge attempts in job/restart order, dropping the discarded tail on rollback."""
    def order(a):
        m = re.fullmatch(r"starccm_(\d+)(?:_r(\d+)(?:_try(\d+))?)?\.log", a.filename)
        return (int(m[1]), int(m[2] or 0), int(m[3] or 0), a.filename) if m else (int(a.st_mtime), 0, 0, a.filename)
    logs = sorted(logs, key=order)
    old = (previous or {}).get("files", {})
    files = {a.filename: update_residual_cache(sftp, f"{cpath}/{a.filename}", a, old.get(a.filename)) for a in logs}
    if previous and list(files) == list(old) and all(files[k] is old[k] for k in files):
        return previous
    # A restarted solver can rewind to its last saved iteration. Everything
    # from the first row of the new attempt onward belongs ONLY to that attempt,
    # including rows with missing monitor columns. Never splice old values into
    # the new trajectory or retain the abandoned future beyond its last row.
    frames = []
    for item in files.values():
        current = item["df"]
        if current.empty:
            continue
        start = current.index[0]
        frames = [f.loc[f.index < start] for f in frames if f.index[0] < start]
        frames.append(current)
    df = pd.concat(frames) if frames else pd.DataFrame()
    df.index.name = "Iteration"
    latest = files[logs[-1].filename]
    return dict(files=files, df=df, unresolved_headers=sorted({h for v in files.values() for h in v.get("unresolved_headers", [])}), name=logs[-1].filename, tail=latest["tail"],
                waiting_for_rows=latest["df"].empty and not df.empty,
                size=sum(v["size"] for v in files.values()), mtime=max(v["mtime"] for v in files.values()))


@lru_cache(maxsize=512)
def is_solver_residual(name):
    """Recognize equation residuals, not arbitrary report/monitor names."""
    key = re.sub(r"[^a-z0-9]", "", str(name).casefold())
    if key.endswith("residual"):
        key = key[:-8]
    return key in {
        "continuity", "xmomentum", "ymomentum", "zmomentum", "energy",
        "tke", "sdr", "tdr", "omega", "epsilon", "nutilda",
        "modifiedturbulentviscosity", "turbulentkineticenergy",
        "specificdissipationrate", "turbulentdissipationrate",
        "solidenergy", "fluidenergy", "transitionintermittency",
        "transitionretheta", "intermittency", "retheta", "sa", "spalartallmaras",
    }


@lru_cache(maxsize=512)
def monitor_label(name):
    label = str(name).strip()
    return label if label.lower().endswith(" monitor") else label + " Monitor"
