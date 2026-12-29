// Simcenter STAR-CCM+ macro: run.java
// Staged scalar-parameter run (steady; optional SST K-Omega constitutive switching):
//
//   stage 1: alpha = 10 deg, 1000 iterations, Constitutive Option = Linear
//   stage 2: alpha = 15 deg,  500 iterations, Constitutive Option = Linear
//   stage 3: alpha = 20 deg, 1500 iterations, Constitutive Option = QCR
//
// Each case is a fresh copy of the template (iteration 0), so the stages run
// back to back in one continuous solution (3000 iterations total). The
// solution is NOT reset between stages: each stage starts from the previous
// stage's field, which is the point of the AOA ramp.
//
// To change the schedule, edit the three STAGE_* arrays below (keep them the
// same length). The "alpha" global parameter must exist in the sim (it is the
// same one UpdateParamsaoasweep.java fills from userParams.csv; the CSV value
// is overwritten here once the run starts).
//
// PREFLIGHT: mainScript.java plays this macro once BEFORE meshing with a flag
// file present. In that mode it only checks that everything it needs can be
// found and that the Constitutive Option can be switched Linear <-> QCR, then
// returns without iterating. It is played again after meshing for the real run.
//
// RESUMING (for preemptible queues such as embers): this macro saves nothing itself. It
// relies on STAR-CCM+'s own Auto Save (enabled inside the sim: every 50 iterations, keep the
// last 2 files), which writes <simname>_1@<iteration>.sim next to the sim. After a kill,
// slurmSubmitJob_aoasweep.sh loads the autosave with the highest iteration number and creates
// resume.flag (which also holds that iteration number); this macro then continues from the
// right stage and iteration: just resubmit the job.
// To start a case from scratch again, delete resume.flag and the *@*.sim autosave files in
// its Results/case_N folder (initCases_aoasweep.sh makes fresh folders).
//
// The SST (Menter) K-Omega model is found by name at run time (no star.kwturb
// imports), either as a model of its own (as in the GUI tree) or as a sub-model
// of K-Omega Turbulence, so this macro compiles on any STAR-CCM+ release.
package macro;

import java.io.File;
import java.lang.reflect.Array;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.util.ArrayList;
import java.util.List;
import java.util.Vector;

import star.common.*;
import star.base.report.*;
import java.nio.file.*;
import java.nio.charset.StandardCharsets;
import java.io.BufferedWriter;

public class run extends StarMacro {

  // ---------------- Stage schedule (edit here) ----------------
  private static final String    ALPHA_PARAM = "alpha";
  private static final boolean SWITCH_MODEL = true;
  private static final double[]  STAGE_ALPHA = {10.0, 15.0, 20.0};   // degrees (parameter's own units)
  private static final int[]     STAGE_ITERS = {1000, 500, 1500};    // iterations in each stage
  private static final boolean[] STAGE_QCR   = {false, false, true}; // true = QCR, false = Linear
  // ------------------------------------------------------------

  // Must match PREFLIGHT_FLAG in mainScript.java
  private static final String PREFLIGHT_FLAG = "run_preflight_only.flag";
  // Proof-of-completion files that mainScript.java checks (STAR reports a macro that
  // cannot even be compiled, e.g. an empty run.java, as a plain error and carries on)
  private static final String PREFLIGHT_OK_FLAG = "run_preflight_ok.flag";
  private static final String FINISHED_FLAG     = "run_finished.flag";

  // Resuming (see the header comment). Must match mainScript.java / the SLURM script.
  private static final int    PROGRESS_EVERY = 50;               // iterations per solver call; one [progress] line each
  private static final String RESUME_FLAG    = "resume.flag";    // created by the SLURM script; holds "iterations=N"

  public void execute() {
    Simulation sim = getActiveSimulation();

    if (STAGE_ALPHA.length != STAGE_ITERS.length || STAGE_ALPHA.length != STAGE_QCR.length) {
      throw new Error("run.java: STAGE_ALPHA, STAGE_ITERS and STAGE_QCR must be the same length");
    }

    boolean preflightOnly = new File(sim.getSessionDir(), PREFLIGHT_FLAG).exists();

    // Look everything up front so a problem shows up now, not 1500 iterations in
    ScalarGlobalParameter alpha = findParameter(sim, ALPHA_PARAM);
    Object sst = SWITCH_MODEL ? findSstModel(sim) : null;
    StepStoppingCriterion maxSteps = findMaxStepsCriterion(sim);   // null if the sim has none

    // Only test the requested options before meshing, not on a resumed solution.
    if (preflightOnly) {
      if (currentIteration(sim) > 0) throw new Error("run.java: use a fresh iteration-0 template");
      if (SWITCH_MODEL) {
        sim.println("\nPREFLIGHT: testing requested SST Constitutive Options");
        for (boolean qcr : STAGE_QCR) setConstitutiveOption(sim, sst, qcr);
        setConstitutiveOption(sim, sst, STAGE_QCR[0]);
      }
      sim.println("PREFLIGHT OK: parameter '" + ALPHA_PARAM + "' and requested model settings are usable. No iterations run.");
      writeFlag(sim, PREFLIGHT_OK_FLAG);
      return;
    }

    File dir = new File(sim.getSessionDir());
    int total = 0;
    for (int n : STAGE_ITERS) total += n;

    // Resuming from an autosave (the SLURM script created resume.flag and loaded the autosave
    // file), or a fresh start from the meshed template?
    boolean resuming = new File(dir, RESUME_FLAG).exists();
    int done = 0;
    if (resuming) {
      int actual = currentIteration(sim);          // the loaded sim's own iteration count
      int named = readResumeFlagIterations(dir);   // the number in the autosave's file name
      if (actual >= 0) {
        if (named >= 0 && named != actual) {
          sim.println("WARNING: the autosave file name says iteration " + named + " but the loaded sim is at iteration " + actual + "; using " + actual);
        }
        done = actual;
      } else if (named >= 0) {
        sim.println("NOTE: this release does not report the solver's iteration number; using " + named + " from the autosave file name");
        done = named;
      } else {
        throw new Error("run.java: resume.flag is present but the iteration to continue from is unknown "
            + "(the solver does not report it and resume.flag holds no iterations=N line)");
      }
      sim.println("\nRESUMING from the autosave at iteration " + done + " of " + total);
    }

    if (!resuming && currentIteration(sim) > 0)
      throw new Error("run.java: staged runs require a fresh iteration-0 template (or a checkpoint chosen by Pace)");
    if (done < 0 || done > total)
      throw new Error("run.java: checkpoint iteration is outside the stage schedule: " + done);
    // Discard stage reports from any later iteration if the solver rolled back.
    int end = 0;
    for (int i = 0; i < STAGE_ITERS.length; i++) {
      end += STAGE_ITERS[i];
      if (!resuming || end > done) {
        try { Files.deleteIfExists(stageReport(dir, i).toPath()); }
        catch (java.io.IOException ex) { throw new Error("Could not remove stale stage report", ex); }
      }
    }

    long solveNanos = 0;
    int solveIters = 0;
    int cumulative = 0;
    for (int i = 0; i < STAGE_ALPHA.length; i++) {
      int stageStart = cumulative;
      cumulative += STAGE_ITERS[i];

      if (done >= cumulative) {
        sim.println(String.format("\n=== STAGE %d of %d (%s = %.4g): already complete, skipped ===", i + 1, STAGE_ALPHA.length, ALPHA_PARAM, STAGE_ALPHA[i]));
        // A preemption can occur after a stage-end autosave but before its report.
        // If the loaded checkpoint is exactly at this boundary, capture it now.
        if (done == cumulative && !stageReport(dir, i).isFile()) exportStageReports(sim, dir, i);
        continue;
      }

      sim.println(String.format("\n=== STAGE %d of %d: %s = %.4g, %d iterations (ends at iteration %d), constitutive = %s%s ===",
          i + 1, STAGE_ALPHA.length, ALPHA_PARAM, STAGE_ALPHA[i], STAGE_ITERS[i], cumulative, SWITCH_MODEL ? (STAGE_QCR[i] ? "QCR" : "Linear") : "as in file",
          done > stageStart ? ", resuming at iteration " + done : ""));

      alpha.getQuantity().setValue(STAGE_ALPHA[i]);
      sim.println(String.format("    %s = %.8g %s", ALPHA_PARAM,
          alpha.getQuantity().getRawValue(), alpha.getQuantity().getUnits().getPresentationName()));

      if (SWITCH_MODEL) setConstitutiveOption(sim, sst, STAGE_QCR[i]);

      // Keep the Maximum Steps criterion in step with the schedule so it can
      // never cut a stage short (and the saved sim reads the schedule total, not the old value)
      if (maxSteps != null) {
        maxSteps.setMaximumNumberSteps(cumulative);
      }

      // Step in chunks so the log shows progress (STAR's Auto Save does the saving)
      while (done < cumulative) {
        int n = Math.min(PROGRESS_EVERY, cumulative - done);
        long t0 = System.nanoTime();
        sim.getSimulationIterator().step(n);
        long dt = System.nanoTime() - t0;

        int actual = currentIteration(sim);
        int advanced = (actual >= 0) ? actual - done : n;   // trust the solver's own count when it is available
        if (advanced <= 0) {
          throw new Error("run.java: the solver did not advance (asked for " + n + " iterations at iteration " + done
              + "); a stopping criterion in the sim may already be satisfied");
        }
        if (advanced > n) throw new Error("run.java: solver stepped past the requested stage boundary");
        done += advanced;
        solveNanos += dt;
        solveIters += advanced;

        double secPerIter = solveNanos / 1e9 / solveIters;
        double remainingH = (total - done) * secPerIter / 3600.0;
        sim.println(String.format("    [progress] iteration %d / %d   (%.1f s/iteration over the last chunk, %.1f s/iteration average; about %.1f h left at this pace)",
            done, total, dt / 1e9 / advanced, secPerIter, remainingH));
      }
      exportStageReports(sim, dir, i);
    }

    sim.println("\nStaged run finished after " + cumulative + " iterations.");
    writeFlag(sim, FINISHED_FLAG);
  }

  // Save actual report values at each stage boundary, before changing the parameter.
  // Keep a separate atomic snapshot per stage so recovery never appends duplicates.
  private File stageReport(File dir, int index) {
    return new File(dir, String.format(java.util.Locale.ROOT, "stage_%03d_reports.out", index + 1));
  }

  private void exportStageReports(Simulation sim, File dir, int index) {
    File target = stageReport(dir, index);
    File tmp = new File(dir, target.getName() + ".tmp");
    try {
      try (BufferedWriter writer = Files.newBufferedWriter(tmp.toPath(), StandardCharsets.UTF_8)) {
        for (Report report : sim.getReportManager().getObjectsOf(Report.class)) {
          try {
            report.printReport();
            double value = report.getReportMonitorValue();
            String units = report.getUnits().getPresentationName();
            writer.write(report.getPresentationName() + ", " + (Double.isFinite(value) ? Double.toString(value) : "ERROR") + ", " + units);
            writer.newLine();
          } catch (Exception ex) {
            sim.println("WARNING: stage report '" + report.getPresentationName() + "' unavailable: " + ex);
          }
        }
      }
      Files.move(tmp.toPath(), target.toPath(), StandardCopyOption.REPLACE_EXISTING);
      sim.println("Saved stage reports: " + target.getPath());
    } catch (Exception ex) {
      sim.println("WARNING: could not export stage " + (index + 1) + " reports: " + ex);
    }
  }

  /** Creates an empty marker file next to the sim. */
  private void writeFlag(Simulation sim, String name) {
    try {
      new File(sim.getSessionDir(), name).createNewFile();
    } catch (java.io.IOException ex) {
      throw new Error("run.java: could not write marker file " + name, ex);
    }
  }

  // ------------------------------------------------------------------
  // Resuming
  // ------------------------------------------------------------------

  /** The solver's current iteration number, or -1 if this release doesn't offer it. */
  private int currentIteration(Simulation sim) {
    try {
      Object it = sim.getSimulationIterator();
      Object v = it.getClass().getMethod("getCurrentIteration").invoke(it);
      if (v instanceof Number) return ((Number) v).intValue();
    } catch (Exception ex) {
      // not available: the caller counts iterations itself
    }
    return -1;
  }

  /** The "iterations=N" line the SLURM script put into resume.flag, or -1 if there is none. */
  private int readResumeFlagIterations(File dir) {
    File f = new File(dir, RESUME_FLAG);
    try {
      java.io.BufferedReader r = new java.io.BufferedReader(new java.io.FileReader(f));
      try {
        String line;
        while ((line = r.readLine()) != null) {
          if (line.startsWith("iterations=")) return Integer.parseInt(line.substring(11).trim());
        }
      } finally {
        r.close();
      }
    } catch (java.io.IOException ex) {
      // treated as missing
    } catch (NumberFormatException ex) {
      // treated as missing
    }
    return -1;
  }

  // ------------------------------------------------------------------
  // Lookups
  // ------------------------------------------------------------------

  private ScalarGlobalParameter findParameter(Simulation sim, String name) {
    Vector<ScalarGlobalParameter> params =
      sim.get(GlobalParameterManager.class).getObjectsOf(ScalarGlobalParameter.class);
    StringBuilder available = new StringBuilder();
    for (ScalarGlobalParameter p : params) {
      if (p.getPresentationName().equals(name)) {
        return p;
      }
      available.append("'").append(p.getPresentationName()).append("' ");
    }
    throw new Error("run.java: global parameter '" + name + "' not found in the sim. "
        + "Scalar global parameters that exist: " + available
        + "-- if one of these is the angle of attack, set ALPHA_PARAM at the top of run.java to its exact name");
  }

  private StepStoppingCriterion findMaxStepsCriterion(Simulation sim) {
    try {
      return ((StepStoppingCriterion) sim.getSolverStoppingCriterionManager().getSolverStoppingCriterion("Maximum Steps"));
    } catch (Exception ex) {
      sim.println("NOTE: no 'Maximum Steps' stopping criterion found; stepping by iteration count only");
      return null;
    }
  }

  /**
   * Finds the SST (Menter) K-Omega model object in whichever physics continuum
   * uses it. Everything is done by name through reflection, so no K-Omega
   * classes need to be imported.
   */
  private Object findSstModel(Simulation sim) {
    StringBuilder seen = new StringBuilder();
    try {
      for (Object continuum : asList(invoke(sim.getContinuumManager(), "getObjects"))) {
        Object modelManager;
        try {
          modelManager = invoke(continuum, "getModelManager");
        } catch (NoSuchMethodException ex) {
          continue;   // not a physics continuum (e.g. a mesh continuum)
        }
        List<Object> models = listModels(modelManager, seen);

        // A) As in the GUI tree, "SST (Menter) K-Omega" is a model of its own
        Object sstOnly = null;
        for (Object m : models) {
          if (!isSstModel(m)) continue;
          if (hasConstitutiveOption(m)) {
            sim.println("Found SST (Menter) K-Omega in continuum '" + continuum + "'");
            return m;
          }
          if (sstOnly == null) sstOnly = m;
        }
        if (sstOnly != null) {   // SST found but without a visible option: let setConstitutiveOption report the details
          sim.println("Found SST (Menter) K-Omega in continuum '" + continuum + "'");
          return sstOnly;
        }

        // B) Some releases keep it as a sub-model of the K-Omega Turbulence model
        for (Object m : models) {
          if (m.getClass().getSimpleName().toLowerCase().contains("komega")) {
            Object sst = getSubModelByName(m, "SstKwTurbModel");
            if (sst != null && hasConstitutiveOption(sst)) {
              sim.println("Found SST (Menter) K-Omega (sub-model) in continuum '" + continuum + "'");
              return sst;
            }
          }
        }

        // C) Ask the model manager for it by class name
        try {
          Method getModel = findMethod(modelManager.getClass(), "getModel", 1);
          Object sst = getModel.invoke(modelManager, Class.forName("star.kwturb.SstKwTurbModel"));
          if (sst != null && hasConstitutiveOption(sst)) {
            sim.println("Found SST (Menter) K-Omega via getModel in continuum '" + continuum + "'");
            return sst;
          }
        } catch (Exception ex) {
          // not available in this continuum
        }
      }
    } catch (Exception ex) {
      throw new Error("run.java: failed while searching the continua for the SST K-Omega model", ex);
    }
    throw new Error("run.java: no physics continuum with the SST (Menter) K-Omega model was found. Models seen: " + seen);
  }

  /** All models of a continuum's model manager (a flat list, as in the GUI tree). */
  private List<Object> listModels(Object modelManager, StringBuilder seen) {
    List<Object> out = new ArrayList<Object>();
    try {
      for (Object m : asList(invoke(modelManager, "getObjects"))) {
        seen.append(m.getClass().getSimpleName()).append(' ');
        out.add(m);
      }
    } catch (Exception ex) {
      // no listing available; route C may still work
    }
    return out;
  }

  /** True if the model's class (or a parent class) or its display name says "SST". */
  private boolean isSstModel(Object m) {
    StringBuilder id = new StringBuilder();
    for (Class<?> c = m.getClass(); c != null; c = c.getSuperclass()) {
      id.append(c.getSimpleName()).append(' ');
    }
    try {
      id.append(invoke(m, "getPresentationName"));
    } catch (Exception ex) {
      // class names alone will do
    }
    return id.toString().toLowerCase().contains("sst");
  }

  private boolean hasConstitutiveOption(Object m) {
    for (Method x : m.getClass().getMethods()) {
      if (x.getName().toLowerCase().contains("constitutive")) return true;
    }
    return false;
  }

  /** getSubModel(Class) on the parent, with the class looked up by name next to the parent's own class. */
  private Object getSubModelByName(Object parent, String simpleName) {
    Method getSubModel = findMethod(parent.getClass(), "getSubModel", 1);
    if (getSubModel == null) return null;

    List<String> candidates = new ArrayList<String>();
    Package pkg = parent.getClass().getPackage();
    if (pkg != null) candidates.add(pkg.getName() + "." + simpleName);
    candidates.add("star.kwturb." + simpleName);

    for (String name : candidates) {
      try {
        Class<?> k = Class.forName(name, true, parent.getClass().getClassLoader());
        return getSubModel.invoke(parent, k);
      } catch (ClassNotFoundException ex) {
        // try the next candidate package
      } catch (Exception ex) {
        return null;   // this K-Omega model has no such sub-model (e.g. Wilcox instead of SST)
      }
    }
    return null;
  }

  // ------------------------------------------------------------------
  // Constitutive Option (Linear <-> QCR) on the SST K-Omega model
  //
  // Recorded macros on 2502 look like
  //   sstKwTurbModel_0.getKwTurbConstitutiveOption().setSelected(KwTurbConstitutiveOption.Type.QCR)
  // but the exact class layout differs between releases, so the allowed values are
  // collected from every place they can live (nested "Type" classes, the class of the
  // currently selected value, the setter's own argument type) and every one-argument
  // setter is tried. Each attempt is read back and checked, so a wrong guess can never
  // silently run the 20 deg stage with the wrong relation. If everything fails, a full
  // dump of the option object is printed so the real API can be seen in one log.
  // ------------------------------------------------------------------

  private void setConstitutiveOption(Simulation sim, Object sst, boolean qcr) {
    String label = qcr ? "QCR" : "Linear";
    List<String> trace = new ArrayList<String>();
    try {
      // Holders: objects that might carry the option. Any no-arg getter on the model
      // whose name contains "constitutive" (getKwTurbConstitutiveOption, getConstitutive, ...).
      List<Object> holders = new ArrayList<Object>();
      List<Method> holderGetters = new ArrayList<Method>();
      for (Method m : sst.getClass().getMethods()) {
        String n = m.getName().toLowerCase();
        if (n.startsWith("get") && n.contains("constitutive") && m.getParameterTypes().length == 0) {
          try {
            m.setAccessible(true);
            Object h = m.invoke(sst);
            if (h != null) { holders.add(h); holderGetters.add(m); }
          } catch (Exception ex) {
            trace.add("getter " + m.getName() + "() threw " + ex);
          }
        }
      }
      // the model itself as a last resort (a setConstitutive...(value) directly on it)
      holders.add(sst);
      holderGetters.add(null);

      boolean done = false;
      String lastRead = null;
      for (int i = 0; i < holders.size() && !done; i++) {
        Object holder = holders.get(i);
        Method getter = holderGetters.get(i);
        List<Object> values = candidateValues(holder, getter, sst, label);
        trace.add("holder " + (getter == null ? "<model>" : getter.getName() + "()") + " : "
            + holder.getClass().getName() + " : " + values.size() + " candidate value(s) for " + label);

        for (Method m : holder.getClass().getMethods()) {
          if (!m.getName().startsWith("set") || m.getParameterTypes().length != 1) continue;
          if (holder == sst && !m.getName().toLowerCase().contains("constitutive")) continue;
          Class<?> pt = m.getParameterTypes()[0];
          // 1) typed constants
          for (Object v : values) {
            if (pt.isPrimitive() || !pt.isInstance(v)) continue;
            if (tryAssign(holder, m, v, label, trace)) { done = true; break; }
          }
          // 2) a String-typed setter, e.g. setSelected(String) / setSelectedElement(String)
          if (!done && pt == String.class && !m.getName().equals("setPresentationName")
              && !m.getName().equals("setBeanDisplayName") && !m.getName().equals("setPresentationNameOnly")) {
            if (tryAssign(holder, m, label, label, trace)) { done = true; }
          }
          if (done) break;
        }
        if (!done) { String r = readBack(holder); if (r != null) lastRead = r; }
      }

      if (!done) {
        throw new IllegalStateException("no setter accepted a '" + label + "' value (last read-back: " + lastRead + ")");
      }
      String now = null;
      for (Object h : holders) { now = readBack(h); if (now != null) break; }
      sim.println("    Constitutive Option -> " + label + (now != null ? "   (read back: " + now + ")" : "   (no read-back available)"));

    } catch (Exception ex) {
      sim.println("ERROR setting Constitutive Option to " + label + ": " + ex);
      sim.println("---- what was tried ----");
      for (String t : trace) sim.println("    " + t);
      dumpOptionApi(sim, sst);
      throw new Error("run.java: could not set the SST K-Omega Constitutive Option to " + label, ex);
    }
  }

  /** Calls setter m(value) on target and checks the read-back; true only if the option really changed to 'label'. */
  private boolean tryAssign(Object target, Method m, Object value, String label, List<String> trace) {
    try {
      m.setAccessible(true);
      m.invoke(target, value);
    } catch (Exception ex) {
      Throwable c = ex.getCause() != null ? ex.getCause() : ex;
      trace.add(m.getName() + "(" + value + ") threw " + c);
      return false;
    }
    String now = readBack(target);
    if (now == null) {
      trace.add(m.getName() + "(" + value + ") accepted; no read-back possible, assuming it took");
      return true;
    }
    if (matches(now, label)) {
      trace.add(m.getName() + "(" + value + ") accepted and reads '" + now + "'");
      return true;
    }
    trace.add(m.getName() + "(" + value + ") accepted but reads '" + now + "' - not " + label);
    return false;
  }

  /** Every value matching 'label' that can be found for this option, best match first. */
  private List<Object> candidateValues(Object holder, Method getter, Object sst, String label) {
    List<Class<?>> classes = new ArrayList<Class<?>>();
    // the option object's class, its declared return type, and their supertypes / interfaces
    addTypeTree(classes, holder.getClass());
    if (getter != null) addTypeTree(classes, getter.getReturnType());
    // the class of the value currently selected
    Object cur = readBackObject(holder);
    if (cur != null) {
      addTypeTree(classes, cur.getClass());
      if (cur instanceof Enum) addTypeTree(classes, ((Enum<?>) cur).getDeclaringClass());
    }
    // the argument types of the setters
    for (Method m : holder.getClass().getMethods()) {
      if (m.getName().startsWith("set") && m.getParameterTypes().length == 1) {
        Class<?> pt = m.getParameterTypes()[0];
        if (!pt.isPrimitive() && pt != String.class && pt != Object.class) addTypeTree(classes, pt);
      }
    }
    List<Object> all = new ArrayList<Object>();
    for (Class<?> c : new ArrayList<Class<?>>(classes)) {
      // Types of the form Foo$Type that the Class object doesn't list
      try { addTypeTree(classes, Class.forName(c.getName() + "$Type", false, c.getClassLoader())); } catch (Throwable t) { /* none */ }
    }
    for (Class<?> c : classes) {
      Object[] ec = c.getEnumConstants();
      if (ec != null) {
        for (Object o : ec) if (!all.contains(o)) all.add(o);
      }
      try {
        for (Field f : c.getFields()) {
          if (!Modifier.isStatic(f.getModifiers())) continue;
          Class<?> ft = f.getType();
          if (ft.isPrimitive() || ft == String.class) continue;
          Object o = f.get(null);
          if (o != null && ft.isAssignableFrom(o.getClass()) && !all.contains(o)
              && (o instanceof Enum || ft == c || c.isAssignableFrom(ft) || ft.getName().endsWith("$Type"))) all.add(o);
        }
      } catch (Throwable t) { /* inaccessible: skip */ }
    }
    // keep only matches; prefer plain QCR, then QCR2000, then anything else matching
    List<Object> out = new ArrayList<Object>();
    String[] pref = label.equals("QCR") ? new String[] {"QCR", "QCR2000"} : new String[] {"LINEAR"};
    for (String p : pref) for (Object o : all) if (normalize(o).equals(p) && !out.contains(o)) out.add(o);
    for (Object o : all) if (matches(o, label) && !out.contains(o)) out.add(o);
    return out;
  }

  /** Adds c, its nested classes, superclasses and interfaces to 'into' (no duplicates). */
  private void addTypeTree(List<Class<?>> into, Class<?> c) {
    if (c == null || c == Object.class || c.isPrimitive() || into.contains(c)) return;
    into.add(c);
    try { for (Class<?> n : c.getDeclaredClasses()) addTypeTree(into, n); } catch (Throwable t) { /* skip */ }
    addTypeTree(into, c.getSuperclass());
    for (Class<?> i : c.getInterfaces()) addTypeTree(into, i);
  }

  /** Prints everything needed to write the right call by hand if all else failed. */
  private void dumpOptionApi(Simulation sim, Object sst) {
    sim.println("---- API dump (send this part of the log back) ----");
    sim.println("SST model class: " + sst.getClass().getName());
    for (Method m : sst.getClass().getMethods()) {
      String n = m.getName().toLowerCase();
      if (n.contains("constitutive") || n.contains("option")) sim.println("    model: " + m);
    }
    for (Method g : sst.getClass().getMethods()) {
      String n = g.getName().toLowerCase();
      if (!(n.startsWith("get") && n.contains("constitutive") && g.getParameterTypes().length == 0)) continue;
      try {
        Object h = g.invoke(sst);
        sim.println("  " + g.getName() + "() -> " + (h == null ? "null" : h.getClass().getName())
            + "   (declared " + g.getReturnType().getName() + ")");
        if (h == null) continue;
        sim.println("    current value: " + readBackObject(h));
        for (Method m : h.getClass().getMethods()) {
          if (m.getDeclaringClass() == Object.class) continue;
          sim.println("    method: " + m);
        }
        List<Class<?>> cl = new ArrayList<Class<?>>();
        addTypeTree(cl, h.getClass());
        addTypeTree(cl, g.getReturnType());
        Object cur = readBackObject(h);
        if (cur != null) addTypeTree(cl, cur.getClass());
        for (Class<?> c : cl) {
          Object[] ec = c.getEnumConstants();
          if (ec != null) {
            StringBuilder sb = new StringBuilder();
            for (Object o : ec) sb.append(o).append(' ');
            sim.println("    enum " + c.getName() + " : " + sb);
          }
          for (Field f : c.getFields()) {
            if (Modifier.isStatic(f.getModifiers()) && !f.getType().isPrimitive() && f.getType() != String.class)
              sim.println("    static field " + c.getName() + "." + f.getName() + " : " + f.getType().getName());
          }
        }
      } catch (Throwable t) {
        sim.println("    (could not inspect " + g.getName() + ": " + t + ")");
      }
    }
  }

  /** Reads the currently selected value of an option object, or null if it can't be read. */
  private Object readBackObject(Object option) {
    for (String getter : new String[] {"getSelectedElement", "getSelected", "getSelectedValue", "getValue"}) {
      try {
        Method m = option.getClass().getMethod(getter);
        m.setAccessible(true);
        Object v = m.invoke(option);
        if (v != null) return v;
      } catch (Exception ex) {
        // try the next getter name
      }
    }
    return null;
  }

  private String readBack(Object option) {
    Object v = readBackObject(option);
    return v == null ? null : v.toString();
  }

  /** "QCR" matches QCR / Quadratic; "Linear" matches Linear. Ignores case, spaces and underscores. */
  private static String normalize(Object candidate) {
    return (candidate instanceof Enum ? ((Enum<?>) candidate).name() : String.valueOf(candidate))
        .toUpperCase().replaceAll("[^A-Z0-9]", "");
  }

  private boolean matches(Object candidate, String label) {
    String s = normalize(candidate);
    if (label.equals("QCR")) {
      return s.contains("QCR") || s.contains("QUADRATIC");
    }
    return s.contains("LINEAR");
  }

  // ------------------------------------------------------------------
  // Small reflection helpers
  // ------------------------------------------------------------------

  /** Calls a public no-argument method by name; throws NoSuchMethodException if there is none. */
  private static Object invoke(Object target, String name) throws Exception {
    Method m = findMethod(target.getClass(), name, 0);
    if (m == null) throw new NoSuchMethodException(target.getClass().getName() + "." + name + "()");
    return m.invoke(target);
  }

  private static Method findMethod(Class<?> c, String name, int nParams) {
    for (Method m : c.getMethods()) {
      if (m.getName().equals(name) && m.getParameterTypes().length == nParams) {
        m.setAccessible(true);
        return m;
      }
    }
    return null;
  }

  /** Turns a collection / array result into a plain list. */
  private static List<Object> asList(Object o) {
    List<Object> out = new ArrayList<Object>();
    if (o instanceof Iterable) {
      for (Object x : (Iterable<?>) o) out.add(x);
    } else if (o != null && o.getClass().isArray()) {
      for (int i = 0; i < Array.getLength(o); i++) out.add(Array.get(o, i));
    }
    return out;
  }
}
