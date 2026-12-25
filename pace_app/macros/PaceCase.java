// Simcenter STAR-CCM+ macro: PaceCase.java
// Runs one case from start to finish: parameters, mesh, solve, save, export.
//
// The app writes pace_case.properties next to the case's .sim; nothing in this
// file is edited per run. Every file it reads or writes is in the case folder.
//
// Interruptions: the free queue can stop a job at any time, so the case is saved
// to <case>_checkpoint.sim after meshing and every checkpoint_minutes while
// solving. The job script reopens that file and creates pace_resume.flag, and
// this macro then carries on from the iteration the checkpoint holds.
package macro;

import java.io.*;
import java.util.*;

import star.base.neo.*;
import star.common.*;

public class PaceCase extends StarMacro {

  private Simulation sim;
  private File dir;
  private String name;

  public void execute() {
    sim = getActiveSimulation();
    dir = new File(sim.getSessionDir());
    name = dir.getName().replace("_", "");          // case_0 -> case0
    Properties cfg = load("pace_case.properties");
    boolean resumed = new File(dir, "pace_resume.flag").exists();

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
        play("mesh.java");
        checkpoint();
      }
    }

    if (number(cfg, "iterations") == 0) {             // mesh only: save it and stop
      stage("saving");
      saveAs(new File(dir, name + "_meshed.sim"));
      finish();
      return;
    }
    if (yes(cfg, "solver_controls")) play("SolverControls.java");

    solve(number(cfg, "iterations"), number(cfg, "chunk"), number(cfg, "checkpoint_minutes"), resumed);

    // The solved sim is the one expensive thing that must not be lost: save it first.
    stage("saving");
    saveAs(new File(dir, name + "_solved.sim"));

    if (yes(cfg, "save_plots")) playSafely("SavePlots.java");
    playSafely("ExportReportsParams.java");
    if (yes(cfg, "hardcopy_plots")) playSafely("hardcopyPlots.java");

    finish();
  }

  private void finish() {
    new File(dir, name + "_checkpoint.sim").delete();   // the saved result replaces it
    stage("finished");
    write("case_finished.flag", "finished\n");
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

  private void solve(int wanted, int chunk, int minutes, boolean resumed) {
    int done = currentIteration();
    int first = done;
    if (resumed) {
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
    long lastSave = System.currentTimeMillis();
    while (done < last) {
      sim.getSimulationIterator().step(Math.min(chunk, last - done));
      int now = currentIteration();
      if (now <= done) {
        throw new RuntimeException("[pace] the solver did not advance at iteration " + done
            + "; a stopping criterion in the sim may already be met");
      }
      done = now;
      report(done - first, wanted);
      if (done < last && System.currentTimeMillis() - lastSave >= minutes * 60000L) {
        checkpoint();
        lastSave = System.currentTimeMillis();
      }
    }
  }

  private void report(int done, int wanted) {
    sim.println("[pace] iteration " + done + " of " + wanted);
  }

  private int currentIteration() {
    return sim.getSimulationIterator().getCurrentIteration();
  }

  private void checkpoint() {
    saveAs(new File(dir, name + "_checkpoint.sim"));
    sim.println("[pace] checkpoint saved");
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
