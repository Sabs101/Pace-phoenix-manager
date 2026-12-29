// Simcenter STAR-CCM+ macro: PaceScripts.java
// Runs a team's own script package exactly as written. The package is copied into each case
// folder, so its macros find each other, and their files, the same way they do by hand.
//
// This wrapper only does the bookkeeping around it: it plays any extra macros first, starts the
// package's main macro, checks that the solver really ran, and saves whatever the package didn't.
package macro;

import java.io.*;
import java.util.*;

import star.common.*;

public class PaceScripts extends StarMacro {

  private Simulation sim;
  private File dir;

  public void execute() {
    sim = getActiveSimulation();
    dir = new File(sim.getSessionDir());
    Properties cfg = new Properties();
    try (FileReader r = new FileReader(new File(dir, "pace_case.properties"))) {
      cfg.load(r);
    } catch (IOException ex) {
      throw new RuntimeException("[pace] could not read pace_case.properties", ex);
    }
    boolean resuming = new File(dir, "resume.flag").exists();
    long started = System.currentTimeMillis();
    int before = sim.getSimulationIterator().getCurrentIteration();

    write("pace_stage.txt", "scripts\n");
    if (!resuming) {
      for (String macro : cfg.getProperty("custom_macros", "").split(",")) {
        if (!macro.trim().isEmpty()) play(new File(dir, macro.trim()));
      }
    }
    play(new File(dir, cfg.getProperty("entry").trim()));

    // STAR can print a macro's error and carry on, so don't take its word for it.
    int after = sim.getSimulationIterator().getCurrentIteration();
    if ("true".equals(cfg.getProperty("solves")) && (after <= 0 || (after <= before && !resuming))) {
      throw new RuntimeException("[pace] the team scripts ended without running the solver; see the first error above");
    }
    sim.println("[pace] team scripts returned at iteration " + after);

    write("pace_stage.txt", "saving\n");
    File solved = new File(dir, dir.getName().replace("_", "") + "_solved.sim");
    if (solved.length() == 0 || solved.lastModified() < started - 2000) {
      File tmp = new File(dir, "saving_" + solved.getName());
      sim.saveState(tmp.getAbsolutePath());
      if (tmp.length() == 0 || (solved.exists() && !solved.delete()) || !tmp.renameTo(solved)) {
        throw new RuntimeException("[pace] could not save " + solved.getName() + " (is the disk quota full?)");
      }
    }
    if (!newer(started, "reports.out")) playSafely("PaceReports.java");
    if (!newer(started, ".png")) playSafely("PacePlots.java");
    write("pace_stage.txt", "finished\n");
    write("case_finished.flag", "finished\n");
    sim.println("[pace] case finished");
  }

  /** Did the package itself write a file with this ending? */
  private boolean newer(long started, String ending) {
    File[] files = dir.listFiles();
    if (files != null) for (File f : files) {
      if (f.getName().endsWith(ending) && f.length() > 0 && f.lastModified() >= started - 2000) return true;
    }
    return false;
  }

  private void play(File macro) {
    if (!macro.isFile()) throw new RuntimeException("[pace] macro is missing: " + macro);
    sim.println("[pace] running " + macro.getName());
    new StarScript(getActiveRootObject(), macro).play();
  }

  private void playSafely(String macro) {
    try {
      play(new File(resolvePath(macro)));
    } catch (Throwable t) {
      sim.println("[pace] " + macro + " failed and was skipped: " + t);
    }
  }

  private void write(String file, String text) {
    try (FileWriter w = new FileWriter(new File(dir, file))) {
      w.write(text);
    } catch (IOException ex) {
      throw new RuntimeException("[pace] could not write " + file, ex);
    }
  }
}
