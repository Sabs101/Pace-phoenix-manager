// Simcenter STAR-CCM+ macro: mainScript.java
// Runs the whole pipeline for one case. Sub-macros are found next to this file;
// all per-case inputs/outputs live next to the case's .sim (getSessionDir()).
//
// Order of work (fresh start):
//   1. set parameters from userParams.csv
//   2. preflight of run.java (no iterations) - catches a broken staged-run setup
//      in seconds, BEFORE the mesh is built
//   3. mesh
//   4. staged run (run.java); STAR's own Auto Save (set up in the sim) writes the restart files
//   5. save the solved sim            <- right after the run, before any post-processing
//   6. export reports/params, save plots (a failure here is logged, never fatal)
//
// Resuming after the job was preempted: slurmSubmitJob_aoasweep.sh loads the latest
// autosave (the one with the highest iteration number) instead of the template and creates
// resume.flag. Steps 1-3 are then skipped (the parameters and the mesh are already inside
// the autosave) and run.java carries on from the iteration the autosave holds.
package macro;

import java.util.*;
import java.io.*;
import java.nio.file.*;
import java.nio.charset.StandardCharsets;

import star.common.*;
import star.base.neo.*;

public class mainScript extends StarMacro {

  // Set false if disk quota gets tight (meshed+solved sims are large)
  private static final boolean SAVE_SOLVED_SIM = true;

  // Must match the same-named constants in run.java / the SLURM script
  private static final String PREFLIGHT_FLAG    = "run_preflight_only.flag";
  private static final String PREFLIGHT_OK_FLAG = "run_preflight_ok.flag";
  private static final String FINISHED_FLAG     = "run_finished.flag";
  private static final String RESUME_FLAG       = "resume.flag";
  private static final String CASE_DONE_FLAG    = "case_finished.flag";   // the SLURM script won't rerun a finished case

  public void execute() {
    Simulation sim = getActiveSimulation();
    File dir = new File(sim.getSessionDir());

    File flag = new File(dir, PREFLIGHT_FLAG);
    File okFlag = new File(dir, PREFLIGHT_OK_FLAG);
    File doneFlag = new File(dir, FINISHED_FLAG);
    File caseDone = new File(dir, CASE_DONE_FLAG);
    okFlag.delete();
    doneFlag.delete();
    caseDone.delete();

    boolean resuming = new File(dir, RESUME_FLAG).exists();

    if (resuming) {
      sim.println("\nRESUME: continuing from an autosave; parameter update, preflight and meshing are skipped.");
    } else {
      stage(dir, "parameters");
      File paramOK = new File(dir, "parameter_update_ok.flag");
      paramOK.delete();
      play("UpdateParamsaoasweep.java");
      if (!paramOK.isFile()) throw new Error("Parameter update did not complete; stopping before meshing.");
      paramOK.delete();

      // Dry run of run.java: with the flag file present it only checks that the
      // alpha parameter and the QCR switch work, then returns. The flag is always
      // removed again, so the real run below can never be mistaken for a dry run.
      try {
        flag.createNewFile();
        play("run.java");
      } catch (IOException ex) {
        throw new Error("mainScript: could not create " + flag.getPath(), ex);
      } finally {
        flag.delete();
      }

      // STAR prints "ClassNotFoundException" and carries on if a macro can't be compiled
      // (empty or damaged file), so check that run.java really got through the preflight
      // BEFORE spending time on the mesh.
      if (!okFlag.exists()) {
        sim.println("\nERROR: the run.java preflight did not complete (see the error above it).");
        sim.println("       If it says ClassNotFoundException, run.java is empty or damaged: check 'ls -l run.java'.");
        throw new Error("mainScript: run.java preflight failed; stopping before the mesh");
      }
      okFlag.delete();

      stage(dir, "meshing");
      play("mesh.java");
    }

    stage(dir, "solving");
    play("run.java");
    boolean runFinished = doneFlag.exists();
    doneFlag.delete();

    if (!runFinished)
      throw new Error("mainScript: staged run did not finish; retain the last checkpoint, not a mislabeled solved file");
    stage(dir, "saving");
    // Save first: the solved sim is the one expensive thing that must not be lost.
    // Named after the case folder (case_0 -> case0_solved.sim): a resumed
    // sim carries its autosave's name, so the open sim's own name can't be used.
    if (SAVE_SOLVED_SIM) {
      String folder = dir.getName();
      String base = folder.matches("case_\\d+") ? folder.replace("_", "") : sim.getPresentationName();
      String out = new File(dir, base + "_solved.sim").getPath();
      sim.println("\nSaving solved sim to " + out);
      File temp = new File(dir, "saving_" + new File(out).getName());
      sim.saveState(temp.getPath());
      try {
        if (temp.length() <= 0) throw new IOException("Saved simulation is empty");
        Files.move(temp.toPath(), new File(out).toPath(), StandardCopyOption.REPLACE_EXISTING);
      } catch (IOException ex) {
        throw new Error("Could not finalize solved simulation", ex);
      }
    }

    playSafely("ExportReportsParams.java");
    playSafely("hardcopyPlots.java");

    try {
      stage(dir, "finished");
      caseDone.createNewFile();
    } catch (IOException ex) {
      throw new Error("Could not write " + CASE_DONE_FLAG, ex);
    }
  }

  private void stage(File dir, String name) {
    try { Files.write(new File(dir, "pace_stage.txt").toPath(), (name + "\n").getBytes(StandardCharsets.UTF_8)); }
    catch (IOException ex) { throw new Error("Could not record simulation stage", ex); }
  }

  private void play(String macroName) {
    new StarScript(getActiveRootObject(), new File(resolvePath(macroName))).play();
  }

  /** Post-processing steps: log a failure and carry on instead of ending the job. */
  private void playSafely(String macroName) {
    try {
      play(macroName);
    } catch (Throwable t) {
      getActiveSimulation().println("\nWARNING: " + macroName + " failed and was skipped: " + t);
    }
  }
}
