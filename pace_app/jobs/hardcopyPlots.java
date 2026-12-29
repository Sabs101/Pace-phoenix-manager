// Simcenter STAR-CCM+ macro: hardcopyPlots.java
// Saves every plot in the sim (residuals, coefficient plots, ...) as a PNG next
// to the case's .sim, named after the plot, so plots can be called anything:
//
//   "Coefficient of Lift"  ->  Coefficient_of_Lift.png
//   "Cx Monitor Plot"      ->  Cx.png
//   "Residuals"            ->  Residuals.png
//
// A plot that can't be exported is logged and skipped, never fatal.
package macro;

import java.io.File;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

import star.common.*;
import star.base.neo.*;

public class hardcopyPlots extends StarMacro {

  private static final int WIDTH  = 1600;
  private static final int HEIGHT = 900;

  public void execute() {
    Simulation sim = getActiveSimulation();
    String dir = sim.getSessionDir();

    List<StarPlot> plots = listPlots(sim);
    sim.println("\nSaving " + plots.size() + " plot(s) to " + dir);

    Set<String> usedFiles = new HashSet<String>();
    for (StarPlot plot : plots) {
      String name = plot.getPresentationName();
      try {
        String png = new File(dir, uniqueFileName(name, usedFiles)).getPath();
        encode(plot, png);
        sim.println("Saved plot: " + png);
      } catch (Exception ex) {
        sim.println("Skipped plot '" + name + "': " + ex);
      }
    }
  }

  /** Every plot in the sim's Plots folder. */
  private List<StarPlot> listPlots(Simulation sim) {
    List<StarPlot> out = new ArrayList<StarPlot>();
    Object manager = sim.getPlotManager();
    for (String getter : new String[] {"getObjects", "getPlots"}) {
      try {
        Method m = manager.getClass().getMethod(getter);
        m.setAccessible(true);
        Object result = m.invoke(manager);
        if (result instanceof Iterable) {
          for (Object o : (Iterable<?>) result) {
            if (o instanceof StarPlot) out.add((StarPlot) o);   // skips non-plot entries such as "Plot Colors"
          }
          return out;
        }
      } catch (Exception ex) {
        // try the next getter name
      }
    }
    sim.println("WARNING: could not list the plots in this sim; no plots were saved");
    return out;
  }

  /** Writes one plot to a PNG. Coefficient/monitor plots use the typed call; any other plot type is found by name. */
  private void encode(StarPlot plot, String png) throws Exception {
    if (plot instanceof Cartesian2DPlot) {
      ((Cartesian2DPlot) plot).encode(png, "png", WIDTH, HEIGHT, true, false);
    } else if (plot instanceof MonitorPlot) {
      ((MonitorPlot) plot).encode(png, "png", WIDTH, HEIGHT, true, false);
    } else {
      for (Method m : plot.getClass().getMethods()) {
        Class<?>[] p = m.getParameterTypes();
        if (m.getName().equals("encode") && p.length == 6 && p[0] == String.class && p[1] == String.class) {
          m.setAccessible(true);
          m.invoke(plot, png, "png", WIDTH, HEIGHT, true, false);
          return;
        }
      }
      throw new UnsupportedOperationException("this plot type (" + plot.getClass().getSimpleName() + ") has no image export");
    }
  }

  /** Plot name -> safe, unique file name ("Coefficient of Lift" -> "Coefficient_of_Lift.png"). */
  private String uniqueFileName(String plotName, Set<String> used) {
    String base = plotName.replace(" Monitor Plot", "").trim()
        .replaceAll("[^A-Za-z0-9_\\-]+", "_")
        .replaceAll("^_+|_+$", "");
    if (base.isEmpty()) base = "plot";
    String file = base + ".png";
    for (int n = 2; !used.add(file); n++) {
      file = base + "_" + n + ".png";   // two plots with the same cleaned-up name
    }
    return file;
  }
}
