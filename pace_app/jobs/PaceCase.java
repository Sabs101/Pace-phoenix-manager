// Simcenter STAR-CCM+ macro: PaceCase.java
// Runs one case from start to finish: parameters, mesh, solve, save, export.
//
// The app writes pace_case.properties next to the case's .sim; nothing in this
// file is edited per run. Every file it reads or writes is in the case folder.
//
// Interruptions: the free queue can stop a job at any time, so the case is saved
// to <case>_checkpoint.sim after meshing and at well chosen moments while
// solving (see saveDue). The job script reopens that file and creates pace_resume.flag, and
// this macro then carries on from the iteration the checkpoint holds.
package macro;

import java.io.*;
import java.util.*;

import star.base.neo.*;
import star.common.*;
import star.meshing.*;

public class PaceCase extends StarMacro {

  private Simulation sim;
  private File dir;
  private String name;
  private long lastSave = 0;             // when the last checkpoint finished
  private long saveMillis = 60000L;      // how long it took; a guess until the first one

  public void execute() {
    sim = getActiveSimulation();
    dir = new File(sim.getSessionDir());
    name = dir.getName().replace("_", "");          // case_0 -> case0
    Properties cfg = load("pace_case.properties");
    boolean resumed = new File(dir, "pace_resume.flag").exists();
    boolean fileStopping = yes(cfg, "use_file_stopping");

    if (resumed) {
      sim.println("[pace] resuming from the last checkpoint");
    } else {
      if (yes(cfg, "update_parameters")) {
        stage("parameters");
        File parameterOK = new File(dir, "parameter_update_ok.flag");
        parameterOK.delete();
        checkColumns();
        play("UpdateParamsaoasweep.java");
        if (!parameterOK.isFile()) throw new RuntimeException("Parameter update did not complete");
        parameterOK.delete();
      }
      if (yes(cfg, "mesh")) {
        stage("meshing");
        if (fileStopping) {
          // The team's mesh macro does exactly this; call it directly so failures propagate.
          sim.get(MeshPipelineController.class).generateVolumeMesh();
        } else {
          play("mesh.java");
        }
      }
    }

    if (!fileStopping && number(cfg, "iterations") == 0) {             // mesh only: save it and stop
      stage("saving");
      saveAs(new File(dir, name + "_meshed.sim"));
      finish();
      return;
    }
    if (yes(cfg, "solver_controls") && (!fileStopping || !resumed)) play("SolverControls.java");
    if (!resumed) playCustomMacros(cfg);
    // Save after custom setup so a resumed job keeps the solver settings it applied.
    if (!resumed && (fileStopping || yes(cfg, "mesh") || yes(cfg, "solver_controls")
        || !cfg.getProperty("custom_macros", "").trim().isEmpty())) checkpoint();

    if (fileStopping) {
      // Same solver call as the team cruise script: no artificial iteration
      // count or changes to the saved stopping criteria, alpha or turbulence model.
      // STAR Auto Save, if enabled in the .sim, supplies later solver checkpoints.
      stage("solving");
      sim.println("[pace] using simulation stopping criteria");
      sim.getSimulationIterator().run();
      if (currentIteration() == 0) {
        throw new RuntimeException("[pace] the solver did not advance; check the simulation stopping criteria and solver log");
      }
      sim.println("[pace] native solver run returned at iteration " + currentIteration());
    } else {
      solve(number(cfg, "iterations"), number(cfg, "chunk"), number(cfg, "interruption_minutes"), resumed);
    }

    // The solved sim is the one expensive thing that must not be lost: save it first.
    stage("saving");
    saveAs(new File(dir, name + "_solved.sim"));

    if (yes(cfg, "save_plots")) playSafely("SavePlots.java");
    playSafely("ExportReportsParams.java");
    if (yes(cfg, "hardcopy_plots")) playSafely("hardcopyPlots.java");

    finish();
  }

  private void finish() {
    stage("finished");
    write("case_finished.flag", "finished\n");
    // Only once the marker exists: a job killed between the two must still be able to resume.
    new File(dir, name + "_checkpoint.sim").delete();   // the saved result replaces it
    sim.println("[pace] case finished");
  }

  /** A misspelled column is otherwise ignored, and every case would solve at the file's own value. */
  private void checkColumns() {
    Set<String> known = new HashSet<String>();
    for (ScalarGlobalParameter p : sim.get(GlobalParameterManager.class).getObjectsOf(ScalarGlobalParameter.class)) {
      known.add(p.getPresentationName());
    }
    try (BufferedReader r = new BufferedReader(new FileReader(new File(dir, "userParams.csv")))) {
      for (String column : r.readLine().split(",")) {
        String c = column.trim();
        if (c.isEmpty() || c.equalsIgnoreCase("ID") || known.contains(c)) continue;
        throw new RuntimeException("[pace] CSV column '" + c + "' matches no global parameter in the sim. It has: " + known);
      }
    } catch (IOException ex) {
      throw new RuntimeException("[pace] could not read userParams.csv", ex);
    }
  }

  private void solve(int wanted, int chunk, int interruptionMinutes, boolean resumed) {
    int done = currentIteration();
    int first = done;
    // A job stopped right after the pre-solve checkpoint has no start file yet: it starts counting here.
    if (resumed && new File(dir, "pace_start.properties").isFile()) {
      Properties p = load("pace_start.properties");
      first = Integer.parseInt(p.getProperty("first", "0").trim());
    } else {
      write("pace_start.properties", "first=" + done + "\n");
    }
    int last = first + wanted;

    // Keep STAR's own step limit in line with the plan, so it can't cut the run short.
    try {
      StepStoppingCriterion limit = (StepStoppingCriterion) sim.getSolverStoppingCriterionManager()
          .getSolverStoppingCriterion("Maximum Steps");
      limit.setMaximumNumberSteps(last);
    } catch (Exception ex) {
      sim.println("[pace] note: no 'Maximum Steps' criterion in this sim; counting iterations instead");
    }

    stage("solving\nfrom=" + (done - first));         // the app times the run from here
    report(done - first, wanted);
    lastSave = System.currentTimeMillis();
    while (done < last) {
      long before = System.currentTimeMillis();
      sim.getSimulationIterator().step(Math.min(chunk, last - done));
      long chunkMillis = System.currentTimeMillis() - before;
      int now = currentIteration();
      if (now <= done) {
        throw new RuntimeException("[pace] the solver did not advance at iteration " + done
            + "; a stopping criterion in the sim may already be met");
      }
      done = now;
      report(done - first, wanted);
      if (done < last && saveDue(chunkMillis, interruptionMinutes)) checkpoint();
    }
  }

  /**
   * Saving costs solver time; not saving costs lost work. Save:
   *  - just before the first hour is up, because PACE never interrupts a free job before then;
   *  - just before the job's time limit;
   *  - otherwise every sqrt(2 x time to save x typical time between interruptions), the interval
   *    that loses the least on average (Young's formula), kept between 5 and 30 minutes.
   */
  private boolean saveDue(long chunkMillis, int interruptionMinutes) {
    long now = System.currentTimeMillis(), started = seconds("PACE_STARTED"), ends = seconds("PACE_ENDS");
    long margin = 2 * saveMillis + 2 * chunkMillis + 60000L;      // room to finish the save in time
    long hour = started + 3600000L;
    if (started > 0 && now < hour && now >= hour - margin && lastSave < hour - margin) return true;
    if (ends > 0 && now >= ends - margin && lastSave < ends - margin) return true;
    double best = Math.sqrt(2.0 * saveMillis * interruptionMinutes * 60000.0);
    return now - lastSave >= Math.max(300000.0, Math.min(1800000.0, best));
  }

  /** A clock time from the job script in milliseconds, or 0 if it isn't known. */
  private static long seconds(String name) {
    try {
      return Long.parseLong(System.getenv(name).trim()) * 1000L;
    } catch (RuntimeException ex) {
      return 0;
    }
  }

  private void report(int done, int wanted) {
    sim.println("[pace] iteration " + done + " of " + wanted);
  }

  private int currentIteration() {
    return sim.getSimulationIterator().getCurrentIteration();
  }

  private void checkpoint() {
    long before = System.currentTimeMillis();
    saveAs(new File(dir, name + "_checkpoint.sim"));
    lastSave = System.currentTimeMillis();
    saveMillis = Math.max(1000L, lastSave - before);
    sim.println("[pace] checkpoint saved in " + saveMillis / 1000 + " s");
  }

  /** Saves under a temporary name, then renames, so a killed job never leaves half a file. */
  private void saveAs(File target) {
    File tmp = new File(dir, "saving_" + target.getName());
    sim.saveState(tmp.getAbsolutePath());
    if (tmp.length() == 0 || !tmp.renameTo(target)) {
      throw new RuntimeException("[pace] could not save " + target.getName() + " (is the disk quota full?)");
    }
  }

  private void stage(String s) {
    write("pace_stage.txt", s + "\n");
    sim.println("[pace] stage " + s);
  }

  private void play(String macro) {
    new StarScript(getActiveRootObject(), new File(resolvePath(macro))).play();
  }

  private void playCustomMacros(Properties cfg) {
    String selected = cfg.getProperty("custom_macros", "").trim();
    if (selected.isEmpty()) return;
    for (String macro : selected.split(",")) {
      macro = macro.trim();
      if (!macro.matches("team_scripts/[A-Za-z0-9_./-]+\\.java"))
        throw new RuntimeException("[pace] invalid custom macro path: " + macro);
      sim.println("[pace] running custom macro " + macro);
      play(macro);
    }
  }

  /** Steps after the save: log a failure and carry on, the result is already safe. */
  private void playSafely(String macro) {
    try {
      play(macro);
    } catch (Throwable t) {
      sim.println("[pace] " + macro + " failed and was skipped: " + t);
    }
  }

  private static boolean yes(Properties p, String key) {
    return "true".equals(p.getProperty(key, "false").trim());
  }

  private static int number(Properties p, String key) {
    return Integer.parseInt(p.getProperty(key).trim());
  }

  private Properties load(String file) {
    Properties p = new Properties();
    try (FileReader r = new FileReader(new File(dir, file))) {
      p.load(r);
    } catch (IOException ex) {
      throw new RuntimeException("[pace] could not read " + file, ex);
    }
    return p;
  }

  private void write(String file, String text) {
    try (FileWriter w = new FileWriter(new File(dir, file))) {
      w.write(text);
    } catch (IOException ex) {
      throw new RuntimeException("[pace] could not write " + file, ex);
    }
  }
}
